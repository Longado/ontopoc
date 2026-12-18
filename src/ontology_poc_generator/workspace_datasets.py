"""The workspace's datasets as pages read them: a list, one dataset with its columns, key checks, versions and a preview, and
the upload of table files that either makes a new dataset or updates an existing one on the person's explicit say.

Nothing here knows about runs: a dataset is a name with versions in the workspace file.
"""
from __future__ import annotations

from ontology_poc_generator.sql_names import table_row
from ontology_poc_generator.lang import tr
from ontology_poc_generator.name_text import AmbiguousName, difference_text, keeping, quote, resolve_name, stored_form, twin
import base64
import binascii
import contextlib
import csv
import errno
from datetime import datetime
import io
import json
import re
import secrets
import shutil
import sqlite3
import threading
import time
import unicodedata
from pathlib import Path, PurePath
from urllib.parse import quote as url_quote
import zipfile

from ontology_poc_generator import company_sources, import_limits, import_staging, log_chain, rights
from ontology_poc_generator.actor import actor_id_for
from ontology_poc_generator.company_sources import TABLE_SUFFIXES, SourceFileError, _cell, load_table_file
from ontology_poc_generator.object_actions import overwritten_by_upload
from ontology_poc_generator.object_types import control_refusal, dataset_readers_of, element_row, has_control, one_telling, recheck_after_write
from ontology_poc_generator.type_access import dataset_hidden, held_columns
from ontology_poc_generator.workspace_store import (
    _DECIMAL, _INTEGER, DELETED, MODEL_TEXT_OWN_ASKED, MODEL_TEXT_OWNED, fan_note, NO_CHANGE, UPLOAD_MODES, apply_upload, carry_model_marks, current_dataset, dataset_records, drafted_by_model,
    fan_marks, log_line, model_changed, model_edited_by, model_ownable, model_written_columns, now_text as _now_text, own_request, plan_upload, set_own_request)

PREVIEW_ROWS = 50   # rows on one page of the preview
MAX_NAME = 100
NEAR_KEY_SHARE = 0.95   # a text or integer column with this share of its filled cells distinct reads as meant to be a key
NEAR_KEY_TYPES = ('text', 'integer')
_NUMBER = re.compile(r'[+-]?\d+(\.\d+)?', re.ASCII)
XLSX_TYPE = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
EXACT_DIGITS = 15   # the digits Excel keeps of a number: a longer one is written as text, so no digit is lost
_SHEET_NAME = re.compile(r'[\[\]:*?/\\]')   # characters a sheet name may not have
_NOT_IN_XLSX = re.compile(r'[\x00-\x08\x0b\x0c\x0e-\x1f]')   # control characters an .xlsx cannot hold (openpyxl's ILLEGAL_CHARACTERS_RE)
_NOT_IN_XLSX_GLOB = '*[' + ''.join(map(chr, (*range(1, 9), 11, 12, *range(14, 32)))) + ']*'   # the same in SQLite's GLOB, but for NUL (instr below)
CHANGED_LIST_LIMIT = 5   # cells the export changed that are named one by one; the count says how many in all


def _csv_cell(value):
    """A cell as the CSV file holds it. Excel runs a cell that starts with = + - @ (or a tab or CR) as a formula, and cells come from customers' files, so
    one is written with a ' in front; a plain number such as -5 or +3 is left alone."""
    if value is None:
        return ''
    if isinstance(value, str) and value[:1] in ('=', '+', '-', '@', '\t', '\r') and not _NUMBER.fullmatch(value):
        return "'" + value
    return value


def _quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _rows(conn, sql: str, args: tuple = ()) -> list[dict]:
    cursor = conn.execute(sql, args)
    names = [c[0] for c in cursor.description]
    return [dict(zip(names, row)) for row in cursor]


def _updated_at(conn, name: str, fallback: str) -> str:
    """When the dataset last changed: the latest thing written about it (an import, or an older version made current again)."""
    row = conn.execute('SELECT MAX(time) FROM log WHERE element_id = ? AND change <> ?', (f'dataset:{name}', NO_CHANGE)).fetchone()
    return max(row[0] or '', fallback)


def list_datasets(conn, user: dict | None = None) -> list[dict]:
    """Every dataset with its current version: name, origin, rows, column count, version, updated time, who, and how many things use it. A dataset that a
    type this person may not see reads is left out (dataset_hidden)."""
    rows = _rows(conn, 'SELECT d.*, (SELECT COUNT(*) FROM "column" c WHERE c.dataset_id = d.id) AS column_count, '
                       '(SELECT COUNT(*) FROM dataset v WHERE v.name = d.name) AS version_count '
                       'FROM dataset d JOIN current_dataset c ON c.dataset_id = d.id ORDER BY d.name')
    rows = [r for r in rows if not dataset_hidden(conn, r['name'], user)]
    return [{'name': r['name'], 'origin': _origin(conn, r['origin'], user), 'rows': r['rows_stored'], 'columns': r['column_count'], 'version': r['version'],
             'versions': r['version_count'], 'updated_at': _updated_at(conn, r['name'], r['imported_at']), 'who': r['who'],
             'used_by': len(dataset_readers_of(conn, r['name'], user, everyone=False))} for r in rows]   # used_by: the object types that read it; pipelines will too


def _pipeline_shown(conn, name: str, user: dict | None) -> bool:
    """Whether this person may see the pipeline that wrote a version: it is a builder's, and not shown to one who may not see what it reads (the names of those
    datasets are in the version's record)."""
    from ontology_poc_generator.workspace_pipelines import pipeline_visible   # workspace_pipelines reads this module
    row = element_row(conn, f'pipeline:{name}')
    return row is not None and pipeline_visible(conn, row, user)


def _origin(conn, origin: str | None, user: dict | None) -> str | None:
    """pipeline:<name>@run<n> names the pipeline: a person who may not see it reads just "pipeline"."""
    if not origin or not origin.startswith('pipeline:'):
        return origin
    return origin if _pipeline_shown(conn, origin[len('pipeline:'):].rsplit('@run', 1)[0], user) else 'pipeline'


def _version_row(conn, row: dict, current_id: int, user: dict | None) -> dict:
    changes = json.loads(row['changes_json']) if row['changes_json'] else {}
    lineage = changes.get('pipeline')
    shown = lineage if lineage and _pipeline_shown(conn, str(lineage.get('id')), user) else None
    return {'version': row['version'], 'who': row['who'], 'at': row['imported_at'], 'mode': row['mode'] or 'upload', 'origin': _origin(conn, row['origin'], user), 'rows': row['rows_stored'],
            'changed': changes.get('changed'), 'added': changes.get('added'), 'unchanged': changes.get('unchanged'),
            'blank_kept': changes.get('blank_kept'), 'same_as': changes.get('same_as'), 'changed_keys': changes.get('changed_keys') or [], 'added_keys': changes.get('added_keys') or [], 'replaced_rows': changes.get('replaced_rows'), 'file_rows': changes.get('file_rows'), 'key_columns': changes.get('key_columns'), 'action': changes.get('action'),
            'pipeline': shown,   # a version a pipeline run wrote: the pipeline, the run, the definition version and the input versions it read
            'source': changes.get('source'),   # a version a pull from a data source wrote: {name, table, left_out (columns of bytes that were not read)}
            'current': row['id'] == current_id,
            **({'diff': changes['diff']} if changes.get('diff') else {}),   # an upload's new version against the one before it (workspace_store.version_diff)
            **({'formulas': changes['formulas']} if changes.get('formulas') else {})}   # formula cells read as their text, and those read as their saved value


def _key_columns(element_id: str, name: str, known: set[str]) -> list[str]:
    """The columns a key check names, read out of its element id (key:<dataset>(<column>,<column>)) by the dataset's own name and
    columns, so a name or a column with a bracket or a comma in it still comes out whole."""
    parts = element_id[len(f'key:{name}('):-1].split(',')
    out, i = [], 0
    while i < len(parts):
        j = next((j for j in range(len(parts), i, -1) if ','.join(parts[i:j]) in known), i + 1)
        out.append(','.join(parts[i:j]))
        i = j
    return out


def _key_checks(conn, dataset_id: int, name: str) -> list[dict]:
    """The latest recorded key check of each column set on this version."""
    known = {r[0] for r in conn.execute('SELECT name FROM "column" WHERE dataset_id = ?', (dataset_id,))}
    rows = _rows(conn, 'SELECT * FROM check_result WHERE dataset_id = ? AND check_type IN (\'key_unique\', \'key_distinct\') '
                       'AND id IN (SELECT MAX(id) FROM check_result WHERE dataset_id = ? GROUP BY element_id) ORDER BY id', (dataset_id, dataset_id))
    return [{'id': r['id'], 'columns': _key_columns(r['element_id'], name, known), 'type': r['check_type'], 'status': r['status'],
             'rows_checked': r['rows_checked'], 'violations': r['violations'], 'null_key_rows': r['null_key_rows'],
             'samples': json.loads(r['samples_json'] or '[]'), 'at': r['checked_at']} for r in rows]


def _near_key(conn, table: str, column: dict, total: int) -> dict | None:
    """For a column that reads as meant to be a key but is not one: the values that repeat (how many, the rows they cover, the worst three)
    and the rows left blank. None for a column that is not key-like, or is one."""
    filled = total - column['missing_count']
    if (column['inferred_type'] not in NEAR_KEY_TYPES or filled < 2 or column['distinct_count'] < NEAR_KEY_SHARE * filled
            or (column['missing_count'] == 0 and column['distinct_count'] == total)):
        return None
    col = _quote(column['name'])
    repeated = conn.execute(f'SELECT {col}, COUNT(*) FROM {table} WHERE {col} IS NOT NULL GROUP BY {col} HAVING COUNT(*) > 1 ORDER BY 2 DESC, 1').fetchall()
    return {'repeated_values': len(repeated), 'repeated_rows': sum(n for _, n in repeated), 'missing': column['missing_count'],
            'samples': [{'value': v, 'rows': n} for v, n in repeated[:3]]}


def dataset_detail(conn, name: str, version: int | None = None, page: int = 1, user: dict | None = None) -> dict | None:
    """One dataset as its page shows it, for the current version or the one asked for; None when there is no such dataset or version.
    columns: name, inferred type, fill rate, whether the stored counts show it unique and filled on every row (a possible key), and for a
    column that is almost one, where it repeats or is blank (near_key); key_checks: the checks recorded on this version; versions: every
    version with who, when, mode and the counts; preview: one page (PREVIEW_ROWS rows) of the rows. None also for a dataset this person may not see
    (dataset_hidden): to them it is not there."""
    current = current_dataset(conn, name)
    if current is None or dataset_hidden(conn, name, user):
        return None
    shown = current if version is None else (_rows(conn, 'SELECT * FROM dataset WHERE name = ? AND version = ?', (name, version)) or [None])[0]
    if shown is None:
        return None
    total = shown['rows_stored']
    checks = _key_checks(conn, shown['id'], name)
    single = {c['columns'][0]: c for c in checks if len(c['columns']) == 1}
    fanned = fan_marks(conn, shown['id'])
    columns = [{'name': c['name'], 'type': c['inferred_type'], 'distinct': c['distinct_count'], 'missing': c['missing_count'], 'fan': fan_note() if c['name'] in fanned else None,
                'fill_rate': (total - c['missing_count']) / total if total else None,
                'possible_key': bool(total) and c['missing_count'] == 0 and c['distinct_count'] == total,
                'key_check': single.get(c['name']), 'near_key': _near_key(conn, _quote(shown['table_name']), c, total),
                'values': json.loads(c['value_counts_json']) if c['value_counts_json'] else None}   # the values and their rows, for a column with few of them
               for c in _rows(conn, 'SELECT * FROM "column" WHERE dataset_id = ? ORDER BY position', (shown['id'],))]
    cols = ', '.join(_quote(c['name']) for c in columns)
    pages = max(1, -(-total // PREVIEW_ROWS))
    page = min(max(page, 1), pages)
    cursor = conn.execute(f'SELECT {cols} FROM {_quote(shown["table_name"])} ORDER BY {table_row(conn, _quote(shown["table_name"]))} LIMIT {PREVIEW_ROWS} OFFSET {(page - 1) * PREVIEW_ROWS}')
    versions = _rows(conn, 'SELECT * FROM dataset WHERE name = ? ORDER BY version DESC', (name,))
    skipped = _rows(conn, 'SELECT time, who, after_json FROM log WHERE element_id = ? AND change = ? ORDER BY time DESC, rowid DESC', (f'dataset:{name}', NO_CHANGE))   # one second: the later first
    detail = {'name': name, 'origin': _origin(conn, shown['origin'], user), 'version': shown['version'], 'version_at': shown['imported_at'], 'current_version': current['version'],
            'rows': total, 'updated_at': _updated_at(conn, name, current['imported_at']), 'who': shown['who'], 'readers': dataset_readers_of(conn, name, user, everyone=False),
            'dropped': json.loads(shown['dropped_json'] or '{}'), 'columns': columns, 'key_checks': checks,
            'versions': [_version_row(conn, v, current['id'], user) for v in versions],
            'no_change_updates': [{'at': r['time'], 'who': r['who'], 'mode': 'update_by_key', **json.loads(r['after_json'])} for r in skipped],
            'preview': {'columns': [c['name'] for c in columns], 'rows': [list(r) for r in cursor], 'limit': PREVIEW_ROWS, 'total': total,
                        'page': page, 'pages': pages}}
    if drafted_by_model(shown['origin']):
        detail['drafted_by_model'] = True   # cases the case drafter wrote: the rows are the model's words (model_text.LABELS)
    model = model_written_columns(conn, shown['id'])
    if model:   # columns that hold what a model wrote, by the mark that travels with the data: each says so, and the dataset does (model_text.LABELS)
        detail['model_written'] = True
        detail['model_edited_by'] = model_edited_by(conn, shown['id'])
        detail['model_changed'] = model_changed(conn, shown['id'])   # {column: cells unlike the column it was carried from}
        detail['model_ownable'] = model_ownable(conn, shown) if shown['origin'] == 'upload' else {}   # {column: cells not the model's}: the columns a request may name
        detail['own_request'] = own_request_of(conn, shown['id'], user)   # a request to own named columns, waiting for another person to confirm it
        detail['columns'] = [{**c, 'model_written': True} if c['name'] in model else c for c in columns]
        detail['preview']['model_written'] = model
    changed = _xlsx_changes_of(conn, shown)
    if changed['cells']:
        detail['xlsx_changes'] = changed   # what the Excel download of this version changes (dataset_xlsx), said before anyone downloads it
    return without_rows(detail) if user is not None and user['role'] == 'viewer' else detail


def without_rows(detail: dict) -> dict:
    """What a viewer reads of a dataset: its name, versions (who, when, how many rows) and its columns by name, type and fill rate. No row, and nothing
    that quotes a value either (the values of a code column, the keys that repeat or changed): a viewer reads data through the object types they may see."""
    return {**detail, 'rows_hidden': True, 'key_checks': [], 'no_change_updates': [], **({'xlsx_changes': {'cells': detail['xlsx_changes']['cells'], 'first': []}} if detail.get('xlsx_changes') else {}),
            'columns': [{**c, 'key_check': None, 'near_key': None, 'values': None} for c in detail['columns']],
            'versions': [{**v, 'changed_keys': [], 'added_keys': [], **({'diff': diff_counts(v['diff'])} if v.get('diff') else {}),
                          **({'formulas': {k: n for k, n in v['formulas'].items() if k != 'formula_text'}} if v.get('formulas') else {})} for v in detail['versions']],
            'preview': {'columns': [], 'rows': [], 'limit': detail['preview']['limit'], 'total': detail['preview']['total'], 'page': 1, 'pages': 1}}


def diff_counts(diff: dict) -> dict:
    """A version's diff without the keys and row numbers it names: the counts, how it compared, and by which key columns."""
    return {k: v for k, v in diff.items() if k not in ('added_keys', 'removed_keys', 'changed_rows', 'added_rows', 'removed_rows')}


def _export_version(conn, name: str, version: int | None, user: dict | None) -> dict | None:
    """The version a download is of: the current one or the one asked for; None when there is none, or the dataset is one this person may not see."""
    current = None if dataset_hidden(conn, name, user) else current_dataset(conn, name)
    return None if current is None else current if version is None else (_rows(conn, 'SELECT * FROM dataset WHERE name = ? AND version = ?', (name, version)) or [None])[0]


def _xlsx_value(value, kind: str):
    """A stored cell as the .xlsx holds it. A number column's value is a number when reading it back gives the same text (12.5, 13, -5; not 1.50, 007 or a
    number of more than EXACT_DIGITS digits, nor 1.0 or -0.0, which come back as 1 and 0); everything else is text, and text that Excel would run (starting
    with = + - @) is marked as text."""
    if value is None:
        return None
    text = str(value)
    if kind in ('integer', 'decimal'):
        digits = len(text.replace('-', '').replace('.', ''))
        if _INTEGER.fullmatch(text) and digits <= EXACT_DIGITS and _cell(int(text)) == text:
            return int(text)
        if _DECIMAL.fullmatch(text) and digits <= EXACT_DIGITS and _cell(float(text)) == text:   # what reading it back gives (company_sources._cell)
            return float(text)
    return text


def plain_name(text: str) -> str:
    """A name as a download's file name or sheet title shows it: without control characters (Unicode Cc), which break a workbook, nor format characters
    (Cf) such as U+202E, which turn how a file name reads around. Every download's file name (drafted_file_name, and the server's reply_file) and sheet
    title (_sheet_name) goes through it."""
    return ''.join(c for c in str(text) if unicodedata.category(c) not in ('Cc', 'Cf'))


def _sheet_name(name: str) -> str:
    return _SHEET_NAME.sub('_', plain_name(name))[:31] or 'Sheet1'


def _xlsx_changes_of(conn, shown: dict) -> dict:
    """{'cells': how many cells of this version the .xlsx export changes, 'first': the first CHANGED_LIST_LIMIT of them, each {'sheet', 'row' (the row in the
    exported sheet, the header being 1), 'column'}}. A cell is changed when it holds a control character an .xlsx cannot hold (see _NOT_IN_XLSX): the export
    leaves those characters out. Found by one query over the version's text."""
    table = _quote(shown['table_name'])
    columns = [c[0] for c in conn.execute(f'SELECT * FROM {table} LIMIT 0').description]
    if not columns:
        return {'cells': 0, 'first': []}
    hits = ' OR '.join(f'{_quote(c)} GLOB ? OR instr({_quote(c)}, char(0)) > 0' for c in columns)
    globs = tuple(_NOT_IN_XLSX_GLOB for _ in columns)
    # one pass each: the places of the rows hit (the inner query names only its own two columns, so no column of the data can clash), then those rows' values
    row = table_row(conn, table)   # rowid, or its other name when a column is called rowid (sql_names)
    numbers = [n for (n,) in conn.execute(f'SELECT n FROM (SELECT ROW_NUMBER() OVER (ORDER BY {row}) AS n, ({hits}) AS hit FROM {table}) WHERE hit ORDER BY n', globs)]
    cells, first = 0, []
    found = conn.execute(f'SELECT {", ".join(_quote(c) for c in columns)} FROM {table} WHERE {hits} ORDER BY {row}', globs)
    for number, values in zip(numbers, found):
        for column, value in zip(columns, values):
            if isinstance(value, str) and _NOT_IN_XLSX.search(value):
                cells += 1
                if len(first) < CHANGED_LIST_LIMIT:
                    first.append({'sheet': _sheet_name(shown['name']), 'row': number + 1, 'column': column})
    return {'cells': cells, 'first': first}


def xlsx_changes(conn, name: str, version: int | None = None, user: dict | None = None) -> dict | None:
    """What the .xlsx export of this version changes (_xlsx_changes_of); None as dataset_xlsx."""
    shown = _export_version(conn, name, version, user)
    return None if shown is None else _xlsx_changes_of(conn, shown)


def dataset_xlsx(conn, name: str, version: int | None = None, user: dict | None = None) -> tuple[str, bytes] | None:
    """(file name, bytes) of one version as an Excel workbook: one sheet named after the dataset, the columns' names (as the file that made it wrote them) as
    its header, every row in stored order. Text stays text: a value that begins with "=" is a text cell (with Excel's text mark), not a formula, so reading the
    file back gives the same rows (company_sources). The same version gives the same bytes: the file's times are the version's. Characters XML cannot hold
    (control characters other than tab and line breaks) are left out, and never silently: xlsx_changes counts and names the cells, for the download's headers
    and the dataset page. (Excel's own escape, _x000B_, is not used: openpyxl, which reads uploads here, does not undo it, so the text would not come back.)
    None as dataset_csv."""
    shown = _export_version(conn, name, version, user)
    if shown is None:
        return None
    from openpyxl import Workbook
    from openpyxl.cell import WriteOnlyCell
    from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
    kinds = dict(conn.execute('SELECT name, inferred_type FROM "column" WHERE dataset_id = ?', (shown['id'],)).fetchall())
    cursor = conn.execute(f'SELECT * FROM {_quote(shown["table_name"])} ORDER BY {table_row(conn, _quote(shown["table_name"]))}')
    columns = [c[0] for c in cursor.description]
    book = Workbook(write_only=True)
    sheet = book.create_sheet(_sheet_name(name))

    def cell(value):
        if isinstance(value, str):
            value = ILLEGAL_CHARACTERS_RE.sub('', value)   # counted by xlsx_changes
            out = WriteOnlyCell(sheet, value)
            out.data_type = 's'   # never a formula, whatever it starts with
            if value[:1] in ('=', '+', '-', '@'):
                out.quotePrefix = True
            return out
        return value

    sheet.append([cell(c) for c in columns])
    for row in cursor:
        sheet.append([cell(_xlsx_value(v, kinds.get(c, 'text'))) for c, v in zip(columns, row)])
    stamp = workbook_stamp(shown['imported_at'])
    book.properties.created = stamp
    buffer = io.BytesIO()
    book.save(buffer)
    return _file_name(conn, name, shown, 'xlsx'), fixed_times(buffer.getvalue(), stamp)   # the same bytes every time: the version's times


def workbook_stamp(text) -> datetime:
    """The time a workbook is stamped with, from a stored time (an import's, an answer's): the same data gives the same file."""
    try:
        return datetime.fromisoformat(str(text).replace('Z', '+00:00')).replace(tzinfo=None, microsecond=0)
    except ValueError:
        return datetime(2000, 1, 1)


def fixed_times(data: bytes, stamp: datetime) -> bytes:
    """A saved workbook with each member's time and the "modified" time (which saving sets to now) put to `stamp`, so the same content gives the same bytes
    (dataset_xlsx; a download with provenance restamps its file: downloads)."""
    out = io.BytesIO()
    restamp(io.BytesIO(data), out, stamp)
    return out.getvalue()


def restamp(source, out, stamp: datetime, edits: dict | None = None) -> None:
    """fixed_times from one open file to another, a member at a time and a big member (a sheet) in pieces, so a big workbook is never held in memory whole;
    `edits` {member: bytes -> bytes} changes a small member as it is copied."""
    when = stamp.strftime('%Y-%m-%dT%H:%M:%SZ')
    edits = {'docProps/core.xml': lambda part: re.sub(rb'(<dcterms:modified[^>]*>)[^<]*', lambda m: m.group(1) + when.encode(), part), **(edits or {})}
    with zipfile.ZipFile(source) as made, zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED) as kept:
        for item in made.infolist():
            info = zipfile.ZipInfo(item.filename, date_time=max(stamp, datetime(1980, 1, 1)).timetuple()[:6])
            info.compress_type = zipfile.ZIP_DEFLATED
            if item.filename in edits:
                kept.writestr(info, edits[item.filename](made.read(item)))
            else:
                with made.open(item) as part, kept.open(info, 'w') as copy:
                    shutil.copyfileobj(part, copy, 1 << 20)


DRAFTED_HEADER = 'X-OntoPoc-Drafted-By-Model'   # the header a download of a version the case drafter wrote carries: its origin (model_text.DRAFTED_HEADER)


MODEL_WRITTEN_HEADER = 'X-OntoPoc-Model-Written-Columns'   # the columns of a download that hold what a model wrote, as URL-quoted JSON (model_text.MODEL_WRITTEN_HEADER)


def drafted_file_name(stem: str, origin, model_written: bool, suffix: str) -> str:
    """A download's file name from its stem (already in the reader's language): for a file whose origin says the case drafter wrote it, marked that the AI drafted it (its cells
    are the model's), and for any other with model-written columns, that it holds AI-written text. One helper for every download that carries the model's
    words: a dataset version's (_file_name) and a drafted set in a lab's template (case_template)."""
    mark = tr('-AI起草', '-AI-drafted') if drafted_by_model(origin) else tr('-含AI生成', '-AI-written') if model_written else ''
    return f'{plain_name(stem)}{mark}.{suffix}'


def drafted_headers(origin, model_columns: list[str]) -> dict:
    """The headers a download carries besides the file: MODEL_WRITTEN_HEADER naming the columns that hold what a model wrote, and for one the case drafter
    wrote, DRAFTED_HEADER with its origin (the model and the prompt version), so an agent or a script reading the file is told which cells are the model's
    words; none for a file without them. One helper, as drafted_file_name."""
    return {**({MODEL_WRITTEN_HEADER: url_quote(json.dumps(model_columns, ensure_ascii=False))} if model_columns else {}),
            **({DRAFTED_HEADER: origin} if drafted_by_model(origin) else {})}


def _file_name(conn, name: str, shown: dict, suffix: str) -> str:
    """A download's file name: the dataset and the version (drafted_file_name), by the version's origin and its model-written columns (model_written_columns)."""
    return drafted_file_name(tr(f'{name}-第{shown["version"]}版', f'{name}-v{shown["version"]}'), shown['origin'], bool(model_written_columns(conn, shown['id'])), suffix)


def download_headers(conn, name: str, version: int | None = None, user: dict | None = None) -> dict:
    """The headers a download of this version carries besides the file (drafted_headers)."""
    shown = _export_version(conn, name, version, user)
    return {} if shown is None else drafted_headers(shown['origin'], model_written_columns(conn, shown['id']))


class OwnRefused(ValueError):
    """Why the words of a version cannot be owned: status 403 (not the person who uploaded it), 404 (no such version, or hidden), 409 (nothing to own, or the
    model's own version)."""

    def __init__(self, message: str, status: int):
        super().__init__(message)
        self.status = status


def _own_version(conn, name, version, user: dict | None) -> dict:
    """The version a request to own words is about, refused as OwnRefused when it cannot be owned: none or hidden (404), the case drafter's or a pipeline's own (409)."""
    if not isinstance(name, str) or not isinstance(version, int) or isinstance(version, bool):
        raise ValueError(tr('要写数据集（name）和版本（version，整数）', 'Give the dataset (name) and the version (version, a whole number)'))
    shown = None if dataset_hidden(conn, name, user) else (_rows(conn, 'SELECT * FROM dataset WHERE name = ? AND version = ?', (name, version)) or [None])[0]
    if shown is None:
        raise OwnRefused(tr('没有这个数据集或这个版本', 'There is no such dataset or version'), 404)
    if drafted_by_model(shown['origin']) or str(shown['origin'] or '').startswith('pipeline:'):
        raise OwnRefused(tr('这一版是模型或管道直接写出的，不能认作自己写的：改好后上传你自己的版本，再在那一版上申请',
                            'This version was written by the model or a pipeline itself and cannot be owned: edit it, upload your version, then ask on that one'), 409)
    return shown


def _is(user: dict | None, user_id, who: str | None, signer: str) -> bool:
    return user_id == user['id'] if user is not None else who == signer


def own_words(conn, name, version, columns, who: str | None, user: dict | None) -> dict:
    """The first half of the named act that takes the model-written mark off (check D-1): the person who uploaded a version asks to own the words of named columns.
    Only a column whose content is not what a model wrote can be asked for: at least half its filled cells hold no model content (model_ownable, read against
    the versions the model produced, not names, places or history). A column holding the model's content, under any name (a person's own column of R1.1 too),
    stays marked. The request waits on the version (a new one replaces it); another person confirms it (confirm_own); the log keeps both. One transaction."""
    if not isinstance(columns, list) or not columns or not all(isinstance(c, str) for c in columns):
        raise ValueError(tr('要写要认领的列（columns，列名的列表）', 'Give the columns to own (columns, a list of column names)'))
    signer = str(who or '').strip() or tr('未署名', 'unsigned')
    conn.execute('BEGIN IMMEDIATE')
    try:
        shown = _own_version(conn, name, version, user)
        if not _is(user, shown['who_user_id'], shown['who'], signer):
            raise OwnRefused(tr(f'只有上传这一版的人（{shown["who"]}）能申请把这些内容认作自己写的', f'Only the person who uploaded this version ({shown["who"]}) can ask to own its contents'), 403)
        marked, ownable = model_written_columns(conn, shown['id']), model_ownable(conn, shown)
        not_marked = [c for c in columns if c not in marked]
        untouched = [c for c in columns if c in marked and c not in ownable]   # its content is still what the model wrote, whatever its name or history
        if not_marked or untouched:
            raise OwnRefused(tr(f'这些列不能认领：{"、".join(not_marked)}{"没有 AI 写的标记" if not_marked else ""}{"；" if not_marked and untouched else ""}{"、".join(untouched)}{"的内容还是模型写的（至少一半的格子和模型写的对得上）" if untouched else ""}',
                                f'These columns cannot be owned: {", ".join(not_marked)}{" carry no AI-written mark" if not_marked else ""}{"; " if not_marked and untouched else ""}{", ".join(untouched)}{" still hold what the model wrote (at least half their cells match its output)" if untouched else ""}'), 409)
        columns = list(dict.fromkeys(columns))
        counts = {c: ownable[c] for c in columns}   # the cells that are not the model's
        set_own_request(conn, shown['id'], {'columns': columns, 'changed': counts, 'who': signer, 'who_user_id': user['id'] if user else None, 'at': _now_text()})   # replaces one waiting
        log_line(conn, signer, f'dataset:{name}', MODEL_TEXT_OWN_ASKED, after={'version': version, 'columns': columns, 'changed': counts})
        conn.execute('COMMIT')
    except BaseException:
        conn.execute('ROLLBACK')
        raise
    return {'name': name, 'version': version, 'request': own_request_of(conn, shown['id'], user)}


def confirm_own(conn, name, version, who: str | None, user: dict | None) -> dict:
    """The second half: another builder or an admin confirms the pending request (never the person who asked; a token is refused before this, access.PERSON_ONLY_POSTS).
    The mark comes off the columns asked for, the request is closed and the log keeps who asked, when, and who confirmed (MODEL_TEXT_OWNED). One transaction.
    Returns {'name', 'version', 'columns', 'cells'}: cells are the texts that were marked, for the check's own record (model_text.owned)."""
    signer = str(who or '').strip() or tr('未署名', 'unsigned')
    conn.execute('BEGIN IMMEDIATE')
    try:
        shown = _own_version(conn, name, version, user)
        asked = own_request(conn, shown['id'])
        if asked is None:
            raise OwnRefused(tr('这一版没有等确认的认领申请', 'This version has no request to own its words waiting'), 409)
        if _is(user, asked['who_user_id'], asked['who'], signer):
            raise OwnRefused(tr('申请人不能自己确认：要另一位建设者或管理员来确认', 'The person who asked cannot confirm it: another builder or an admin does'), 403)
        columns = [c for c in asked['columns'] if c in model_written_columns(conn, shown['id'])]
        still = [c for c in columns if c not in model_ownable(conn, shown)]   # checked again: the content decides, at the confirmation too
        if still:
            raise OwnRefused(tr(f'{"、".join(still)}的内容还是模型写的，不能认领', f'{", ".join(still)} still hold what the model wrote and cannot be owned'), 409)
        cells = [v for c in columns for (v,) in conn.execute(f'SELECT {_quote(c)} FROM {_quote(shown["table_name"])} WHERE {_quote(c)} IS NOT NULL')]
        conn.executemany("DELETE FROM column_mark WHERE dataset_id = ? AND column_name = ? AND mark = 'ai'", [(shown['id'], c) for c in columns])
        set_own_request(conn, shown['id'], None)
        log_line(conn, signer, f'dataset:{name}', MODEL_TEXT_OWNED, before={'columns': columns, 'edited_by': model_edited_by(conn, shown['id'])},
                 after={'version': version, 'columns': columns, 'requested_by': asked['who'], 'requested_at': asked['at'], 'changed': asked['changed']})
        conn.execute('COMMIT')
    except BaseException:
        conn.execute('ROLLBACK')
        raise
    return {'name': name, 'version': version, 'columns': columns, 'requested_by': asked['who'], 'cells': cells}


def own_request_of(conn, dataset_id: int, user: dict | None = None) -> dict | None:
    """The pending request as a page shows it: no account id, and `mine` when the reader is the one who asked (who cannot confirm it)."""
    asked = own_request(conn, dataset_id)
    return None if asked is None else {**{k: v for k, v in asked.items() if k != 'who_user_id'}, 'mine': user is not None and asked['who_user_id'] == user['id']}


def dataset_csv(conn, name: str, version: int | None = None, user: dict | None = None) -> tuple[str, bytes] | None:
    """(file name, bytes) of one version as a CSV Excel opens correctly (UTF-8 with a byte-order mark); None when there is no such version, or the dataset is
    one this person may not see (dataset_hidden)."""
    shown = _export_version(conn, name, version, user)
    if shown is None:
        return None
    cursor = conn.execute(f'SELECT * FROM {_quote(shown["table_name"])} ORDER BY {table_row(conn, _quote(shown["table_name"]))}')
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(_csv_cell(c[0]) for c in cursor.description)
    writer.writerows(map(_csv_cell, row) for row in cursor)
    return _file_name(conn, name, shown, 'csv'), out.getvalue().encode('utf-8-sig')


def _decode(part: dict) -> tuple[str, bytes]:
    filename = str(part.get('filename') or '')
    if not isinstance(part.get('content_base64'), str):
        raise SourceFileError(tr(f'{PurePath(filename).name or "文件"}：请求缺少 content_base64（文件内容）', f'{PurePath(filename).name or "file"}: the request is missing content_base64 (the file content)'))
    try:
        data = base64.b64decode(part['content_base64'], validate=True)
    except (binascii.Error, ValueError):
        raise SourceFileError(tr(f'{PurePath(filename).name}：文件内容不是有效的 base64', f'{PurePath(filename).name}: the file content is not valid base64')) from None
    if PurePath(filename).suffix.lower() not in TABLE_SUFFIXES:
        raise SourceFileError(tr(f'{PurePath(filename).name or "文件"}：数据集只支持 {" / ".join(TABLE_SUFFIXES)} 文件', f'{PurePath(filename).name or "file"}: a dataset takes only {" / ".join(TABLE_SUFFIXES)} files'))
    return filename, data


def _name(value) -> str:
    text = str(value or '').strip()
    if not text or len(text) > MAX_NAME:
        raise ValueError(tr(f'数据集名字要写 1 到 {MAX_NAME} 个字', f'The dataset name must be 1 to {MAX_NAME} characters'))
    if has_control(text):
        raise ValueError(control_refusal(tr('数据集名字', 'The dataset name'), text))
    return stored_form(text)


def _stored_name(conn, name: str, typed: str, target: bool, label: str, user: dict | None) -> str:
    """The name an upload writes under: the stored name of the dataset `name` means (name_text.resolve_name: the text itself, its NFC form, or the one dataset with
    its key), so a file named as a Mac writes it finds the dataset a Windows machine named. A new dataset (no target) takes no name that reads like one that exists
    (name_text.twin): it is refused as one that exists is, whoever the existing one is kept from. Two stored names with one key: asked which, naming only those this
    person may see. `typed` is the name as the person or the file wrote it: a new dataset whose typed name is not the stored one it means (a file a Mac named) is a
    conflict, one typed exactly as it is stored is refused as it always was."""
    names = [r[0] for r in conn.execute('SELECT name FROM current_dataset')]
    try:
        found = resolve_name(name, names)
    except AmbiguousName as exc:
        seen = [n for n in exc.names if not dataset_hidden(conn, n, user)]   # a match the asker may not see is neither listed nor counted
        if len(seen) < 2:
            raise NameConflict(tr(f'{label}：{quote(name)}对得上不止一个数据集，请写出它的原名', f'{label}: {quote(name)} matches more than one dataset; write its exact name')) from None
        raise NameConflict(tr(f'{label}：{quote(name)}对得上不止一个数据集：{tr("、", ", ").join(quote(n) for n in seen)}，请写明是哪一个',
                              f'{label}: {quote(name)} matches more than one dataset: {", ".join(quote(n) for n in seen)}; say which one')) from None
    if target:   # an update: the dataset the text means, or the text as it is (plan_upload says there is none)
        return found if found is not None else name
    same = twin(name, names) if found is None else found if found != typed else None   # a new dataset: a name that is taken exactly is plan_upload's to refuse, as before
    if same is None:
        return name
    if dataset_hidden(conn, same, user):   # said as the hidden exact name is said in _part_jobs: a plain 400 that names only what the person wrote
        raise ValueError(tr(f'{label}：没有叫{quote(name)}的数据集可以写入，也不能用这个名字新建', f'{label}: there is no dataset named {quote(name)} to write to, and it cannot be created with this name'))
    raise NameConflict(tr(f'{label}：已经有叫{quote(same)}的数据集，和{quote(typed)}只差{difference_text(typed, same)}。要更新它，请指定数据集和方式：按主键更新或覆盖；要新建，请换一个名字',
                          f'{label}: there is already a dataset named {quote(same)}, which differs from {quote(typed)} only in {difference_text(typed, same)}. To update it, name the dataset and the mode (update by key or overwrite); to create a new one, pick another name'))


# --- a table file staged on disk (POST /api/workspace/datasets/stage), then named by an upload ---------------------------------------------------------------

STAGED_ID = re.compile(r'[0-9a-f]{32}')
STAGE_CHUNK = 64 * 1024


class PreviewTooLarge(ValueError):
    """A preview refused because a file is above the old caps: the upload itself may still be made (the page says so and asks before writing)."""


class StageRefused(ValueError):
    """A file not staged: str() in the asker's language, `status` the HTTP status (400, 413, 507)."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def _owner(user: dict | None):
    return None if not user else user.get('id')


def stage_file(conn, stream, length: int, filename: str, user: dict | None) -> dict:
    """Write `length` bytes read from `stream` to the staging directory beside the workspace, a chunk at a time: {'staged': its id, 'filename', 'bytes'}. The
    file is the asker's (an upload by anyone else is told it is not there) until their upload names it or import_staging.KEEP_SECONDS pass. Refused before a
    byte is written when it is larger than ONTOPOC_UPLOAD_MAX_BYTES (413), is not a .csv or .xlsx, or the disk has no room for about twice its size (507)."""
    name = PurePath(str(filename or '')).name.strip()
    if not name or len(name) > 200 or has_control(name, scripts=False):
        raise StageRefused(tr('要在 X-Filename 里写文件名（至多 200 个字）', 'Give the file name in X-Filename (at most 200 characters)'))
    if PurePath(name).suffix.lower() not in TABLE_SUFFIXES:
        raise StageRefused(tr(f'{name}：数据集只支持 {" / ".join(TABLE_SUFFIXES)} 文件', f'{name}: a dataset takes only {" / ".join(TABLE_SUFFIXES)} files'))
    cap = min(import_limits.upload_max_bytes(), import_limits.staged_bytes())
    if length > cap:
        raise StageRefused(tr(f'文件太大，上限 {cap / 1024 / 1024:,.0f} MB。', f'The file is too large; the limit is {cap / 1024 / 1024:,.0f} MB.'), 413)
    folder = import_staging.directory_of(conn)
    staged = secrets.token_hex(16)
    path, meta = folder / f'{staged}.upload', folder / f'{staged}.json'
    with _STAGING:   # the sweep, this person's quota and this file's place in it, together (its meta counts it from now)
        import_staging._sweep(folder)
        _within_quota(folder, _owner(user), length)
        try:
            import_staging.ensure_room(folder, length, reserve=length > company_sources.MAX_BYTES)   # past the old byte cap: the reserve holds too
        except import_staging.NoRoom as exc:
            raise StageRefused(str(exc), 507) from None
        meta.write_text(json.dumps({'user': _owner(user), 'filename': name, 'bytes': length, 'at': time.time()}), encoding='utf-8')   # counted from now
    try:
        with open(path, 'xb') as out:
            path.chmod(0o600)
            left = length
            while left > 0:
                got = stream.read(min(STAGE_CHUNK, left))
                if not got:
                    raise StageRefused(tr('文件没有收全，请重新上传', 'The file did not arrive whole; upload it again'))
                out.write(got)
                left -= len(got)
    except BaseException:
        path.unlink(missing_ok=True)
        meta.unlink(missing_ok=True)
        raise
    log_line(conn, _stager(user), f'staged:{staged}', 'file_staged', after={'filename': name, 'bytes': length})   # the audit page: an admin's (a prefix it does not name)
    return {'staged': staged, 'filename': name, 'bytes': length}


def _stager(user: dict | None) -> str:
    return (user or {}).get('display_name') or tr('本机', 'This machine')


_STAGING = threading.Lock()


def _within_quota(folder: Path, owner, length: int) -> None:
    """StageRefused (429), in words, when one more file of `length` bytes would take this person past ONTOPOC_STAGED_FILES files or ONTOPOC_STAGED_BYTES
    bytes staged and not yet used. Nothing staged is removed to make room: the page may be staging the rest of the same upload."""
    count, total = 0, 0
    for meta_path in folder.glob('*.json'):
        try:
            meta = json.loads(meta_path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            continue
        if isinstance(meta, dict) and meta.get('user') == owner:
            count, total = count + 1, total + int(meta.get('bytes') or 0)
    files, most = import_limits.staged_files(), import_limits.staged_bytes()
    if count + 1 > files or total + length > most:
        raise StageRefused(tr(f'你已经暂存了 {count:,} 个文件（{total / 1024 / 1024:,.1f} MB）还没上传，每人最多 {files:,} 个、{most / 1024 / 1024:,.0f} MB。'
                              f'它们上传后或一小时后会清掉，那时再试',
                              f'You have {count:,} staged files ({total / 1024 / 1024:,.1f} MB) not yet uploaded; one person may have {files:,} files and '
                              f'{most / 1024 / 1024:,.0f} MB. They clear once they are uploaded or after an hour; try again then'), 429)


def discard_staged(conn, ids, user: dict | None) -> int:
    """This person's staged files among `ids` removed (the page let an upload go: back, cancel, an error): how many. Anyone else's, and anything that is not an
    id, are left alone and not counted."""
    folder, owner, gone = import_staging.directory_of(conn), _owner(user), 0
    for staged in ids if isinstance(ids, list) else []:
        if not (isinstance(staged, str) and STAGED_ID.fullmatch(staged)):
            continue
        meta_path = folder / f'{staged}.json'
        try:
            meta = json.loads(meta_path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            continue
        if isinstance(meta, dict) and meta.get('user') == owner:
            (folder / f'{staged}.upload').unlink(missing_ok=True)
            meta_path.unlink(missing_ok=True)
            gone += 1
            log_line(conn, _stager(user), f'staged:{staged}', 'file_discarded', after={'filename': meta.get('filename'), 'bytes': meta.get('bytes')})
    return gone


def _gone_text() -> str:
    return tr('找不到这份暂存的文件：它已经用过、超过一小时，或不是你上传的。请重新上传', 'This staged file is not there: it was used already, an hour passed, or it is not yours. Upload the file again')


def _staged_meta(folder: Path, staged: str, user: dict | None) -> dict:
    if not isinstance(staged, str) or not STAGED_ID.fullmatch(staged):
        raise ValueError(_gone_text())
    try:
        meta = json.loads((folder / f'{staged}.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        raise ValueError(_gone_text()) from None
    if not isinstance(meta, dict) or meta.get('user') != _owner(user) or not (folder / f'{staged}.upload').exists():
        raise ValueError(_gone_text())
    if not isinstance(meta.get('at'), (int, float)) or time.time() - meta['at'] > import_staging.KEEP_SECONDS:
        for suffix in ('.upload', '.json'):
            (folder / f'{staged}{suffix}').unlink(missing_ok=True)
        raise ValueError(_gone_text())
    return meta


def _big(size: int, cells: int) -> bool:
    """Above the old caps (company_sources.MAX_BYTES, MAX_CELLS): written from the staging file; no preview, no update by key, no row-by-row diff."""
    return size > company_sources.MAX_BYTES or cells > company_sources.MAX_CELLS


def _preview_text() -> str:
    return tr(f'这么大的文件不能预览（超过 {company_sources.MAX_CELLS:,} 个单元格或 {company_sources.MAX_BYTES // 1024 // 1024} MB）：请直接上传',
              f'Preview is not available at this size (more than {company_sources.MAX_CELLS:,} cells or {company_sources.MAX_BYTES // 1024 // 1024} MB): upload it without a preview')


def _by_key_text() -> str:
    return tr(f'超过 {company_sources.MAX_CELLS:,} 个单元格的文件不能按主键更新：请改用覆盖，或拆成几个文件',
              f'A file of more than {company_sources.MAX_CELLS:,} cells cannot update by key: overwrite instead, or split the file')


def _data_cells_fit(data: bytes, cap: int) -> bool:
    """Whether a CSV the whole read refused on its count holds at most `cap` cells below its header. A file that cannot be read to its end (a quote never
    closed, a cell past the field limit, text in no encoding read) is not counted: False, so it is refused as too many cells, as before."""
    try:
        return company_sources.data_cells_in(data) <= cap
    except (csv.Error, SourceFileError):
        return False


class _Parsed:
    """One staged file, read: `sources` as load_table_file(…, places=True)['sources'] gives them (or the SourceFileError it raises), `big` above the old caps."""

    def __init__(self, folder: Path, staged: str | None, meta: dict, data: bytes | None = None):
        """A staged file (its id and meta), or a CSV sent as base64 (`data`, no id): the second is written to the staging directory only when it is read a row
        at a time, and that copy is its own, removed at close."""
        self.folder, self.id, self.meta, self.data = folder, staged, meta, data
        self.filename, self.size = meta['filename'], int(meta['bytes'])
        self.path = folder / f'{staged}.upload' if staged else None
        self.staged, self.info, self.error, self.read, self.cells = None, {}, None, None, 0

    def parse(self, conn, preview: bool) -> None:
        """Below the old caps the file is read whole, as before (load_table_file, the cells at the setting when it is lower). A CSV past the old size or the old
        cell cap, which the setting allows, is read a row at a time into a staging file (import_staging.stage_csv). A file that cannot be read keeps its refusal
        for sources(); a staged one is removed then, as it never will be read."""
        if preview and self.id and self.size > company_sources.MAX_BYTES and PurePath(self.filename).suffix.lower() == '.csv':   # an Excel file that size is refused as it is read
            raise PreviewTooLarge(tr(f'{self.filename}：{_preview_text()}', f'{self.filename}: {_preview_text()}'))
        csv_file = PurePath(self.filename).suffix.lower() == '.csv'
        cap = import_limits.upload_max_cells()
        try:
            try:
                if not self.size:
                    raise SourceFileError(tr('文件是空的', 'The file is empty'))
                if self.size <= company_sources.MAX_BYTES or not csv_file or not self.id:   # Excel and base64 are read whole, as before, up to the old size
                    if self.size > company_sources.MAX_BYTES and self.id:   # base64: load_table_file says it, as before
                        raise SourceFileError(tr(f'文件太大（{self.size // 1024 // 1024} MB），上限 {company_sources.MAX_BYTES // 1024 // 1024} MB',
                                                 f'The file is too large ({self.size // 1024 // 1024} MB); the limit is {company_sources.MAX_BYTES // 1024 // 1024} MB'))
                    try:   # every line's cells up to the old cap, as main counts them (what is read whole); the setting holds the cells below the header
                        self.read = load_table_file(self.filename, self.data if self.data is not None else self.path.read_bytes(), places=True,
                                                    data_cap=cap if csv_file else None)['sources']
                        return
                    except company_sources.TooManyCells as exc:
                        if not csv_file or cap <= company_sources.MAX_CELLS:
                            if csv_file and cap < company_sources.MAX_CELLS and _data_cells_fit(self.data if self.data is not None else self.path.read_bytes(), cap):   # a lowered setting, past the whole read's count only because of its header: said so
                                raise company_sources.TooManyCells(company_sources.whole_read_cap_text(company_sources.MAX_CELLS)) from exc
                            raise company_sources.TooManyCells(company_sources.too_many_cells_text(cap)) from exc
                folder = import_staging.directory_of(conn)
                if self.path is None:   # sent as base64, past the old cell cap: written out to be read a row at a time
                    import_staging.ensure_room(folder, self.size, reserve=True)
                    self.path = folder / f'{secrets.token_hex(16)}.upload'
                    with open(self.path, 'xb') as out:
                        self.path.chmod(0o600)
                        out.write(self.data)
                    self.data = None
                self.staged, self.info = import_staging.stage_csv(folder, self.path, cap, big_file=self.size > company_sources.MAX_BYTES)
                self.cells = self.staged.cells if self.staged is not None else 0
            except import_staging.NoRoom as exc:   # the disk, not the file: the staged file stays, to be read again once there is room
                self.error = str(exc)
            except SourceFileError as exc:
                self.error = str(exc)
                self.used()
            except FileNotFoundError:   # discarded (or swept) between the owner check and the read
                if not self.id:
                    raise
                raise ValueError(_gone_text()) from None
        except BaseException as exc:
            if not (isinstance(exc, sqlite3.OperationalError) or (isinstance(exc, OSError) and exc.errno == errno.ENOSPC)):   # the disk filled, not the file: it stays, to be read again
                self.used()
            raise
        if preview and self.big:
            raise PreviewTooLarge(tr(f'{self.filename}：{_preview_text()}', f'{self.filename}: {_preview_text()}'))

    @property
    def big(self) -> bool:
        return self.staged is not None and _big(self.size, self.cells)

    def sources(self) -> dict:
        if self.error is not None:
            raise SourceFileError(self.error)
        if self.read is not None:
            return self.read
        if self.staged is None:
            raise SourceFileError(company_sources.no_rows_text())
        records = self.staged if self.big else list(self.staged)
        return {PurePath(self.filename).stem: {'records': records, 'requests': [], **self.info, **({} if self.big else {'row_numbers': self.staged.file_rows()})}}

    def used(self, *, claim: bool = False) -> None:
        """Only the upload that removes the original file may write its parsed rows."""
        if self.id:
            try:
                self.path.unlink(missing_ok=not claim)
            except FileNotFoundError:
                raise ValueError(_gone_text()) from None
            (self.folder / f'{self.id}.json').unlink(missing_ok=True)

    def close(self) -> None:
        if self.staged is not None:
            self.staged.close()
        if self.id is None and self.path is not None:   # a base64 file's own copy
            self.path.unlink(missing_ok=True)


def prepare(conn, parts: list, user: dict | None, preview: bool = False) -> list:
    """The parts of an upload with each staged one ({'staged': id, …}) looked up and read, outside the upload lock: {'filename', '_parsed', …} in its place;
    the others as they are. ValueError (nothing read) when an id is not one of this person's staged files; with preview, when a file is above the old caps.
    release() what it returns."""
    most, named = import_limits.staged_files(), sum(1 for p in parts if isinstance(p, dict) and 'staged' in p)
    if named > most:   # each staged file counts against its person's quota: more than that are never all there at once (base64 files are not counted, as before)
        raise ValueError(tr(f'一次上传最多 {most:,} 个暂存的文件，这次有 {named:,} 个：请分几次上传', f'One upload may name at most {most:,} files staged first; this one names {named:,}: upload them in several goes'))
    out = []
    try:
        for part in parts:
            if isinstance(part, dict):
                part = {k: v for k, v in part.items() if k != '_parsed'}   # what the server reads a file into, never what a client sends
            if not (isinstance(part, dict) and 'staged' in part):
                out.append(_base64_csv(conn, part, preview, user))
                continue
            staged = part.get('staged')
            folder = import_staging.directory_of(conn)
            parsed = _Parsed(folder, staged, _staged_meta(folder, staged, user))
            out.append({**{k: v for k, v in part.items() if k not in ('staged', 'filename', 'content_base64')}, 'filename': parsed.filename, '_parsed': parsed})
            _parse(conn, parsed, part, preview, user)
        return out
    except BaseException:
        release(out)
        raise


def _base64_csv(conn, part, preview: bool, user: dict | None = None):
    """A CSV sent as base64, read now as a staged one is (_Parsed): the cell setting holds for it too. Any other part, or one whose content does not decode, as
    it came: _part_jobs reads it and says what is wrong in the same words as before."""
    if not (isinstance(part, dict) and PurePath(str(part.get('filename') or '')).suffix.lower() == '.csv'):
        return part
    try:
        filename, data = _decode(part)
    except SourceFileError:
        return part
    parsed = _Parsed(import_staging.directory_of(conn), None, {'filename': filename, 'bytes': len(data)}, data)
    rest = {k: v for k, v in part.items() if k != 'content_base64'}
    out = {**rest, 'filename': filename, '_parsed': parsed}
    try:
        _parse(conn, parsed, part, preview, user)
    except BaseException:
        parsed.close()
        raise
    return out


def _held(conn, part, user: dict | None = None) -> list[str]:
    """The columns the dataset an upload updates holds now: a header already there is not refused again by a newer rule (name_text.keeping)."""
    target = part.get('target') if isinstance(part, dict) else None
    if isinstance(target, str):   # the dataset the target means (as _stored_name finds it), not the text as typed: the held names and the rights are that dataset's
        try:
            target = resolve_name(target, [r[0] for r in conn.execute('SELECT name FROM current_dataset')]) or target
        except AmbiguousName:
            return []
    if not isinstance(target, str) or dataset_hidden(conn, target, user) or not rights.may_write_dataset(conn, user, target).ok:   # only the dataset they may write, and no other
        return []
    held = current_dataset(conn, target)
    return [r[0] for r in conn.execute('SELECT name FROM "column" WHERE dataset_id = ?', (held['id'],))] if held else []


def _held_guard(conn, name: str, source: dict, mode: str | None, label: str, user: dict | None) -> None:
    """A new version that overwrites a dataset must keep every column a rule is on (type_access.held_columns), under the same exact name: the rules are keyed by it, so
    a column that is gone or renamed would leave its rule on nothing and its values in a column no rule covers. An update by key keeps the columns it does not name."""
    if mode != 'overwrite':
        return
    records = source['records']
    written = set(records.columns) if getattr(records, 'staged', False) else set(records[0]) if records else set()
    every = held_columns(conn, name, None)[0]
    lost = [c for c in every if c not in written]
    if lost:
        told = [c for c in lost if c in held_columns(conn, name, user)[0]]   # a column kept from this person is not named to them
        said = tr('、', ', ').join(quote(c) for c in told) + (tr(f'（另有 {len(lost) - len(told)} 列对你不可见）', f' (and {len(lost) - len(told)} kept from you)') if len(told) < len(lost) else '')
        raise ValueError(tr(f'{label}：新的一版里没有设了限制的列 {said}，或者改了名；这些列上有查看限制或行规则，规则按列的原名认。请保留这些列，或先去掉规则',
                            f'{label}: the new version has no column {said} that a rule is on, or has it under another name; a rule (a hidden column or a row rule) is on it by its exact name. Keep the column, or take the rule off first'))


def _parse(conn, parsed, part: dict, preview: bool, user: dict | None = None) -> None:
    with keeping(column=_held(conn, part, user)):
        _parse_body(conn, parsed, part, preview)


def _parse_body(conn, parsed, part: dict, preview: bool) -> None:
    """parsed.parse, with a preview of an update by key above the old caps refused as the upload would refuse it, not as a preview that is unavailable."""
    try:
        parsed.parse(conn, preview)
    except PreviewTooLarge:
        if part.get('mode') == 'update_by_key':
            label = PurePath(parsed.filename).name
            raise ValueError(tr(f'{label}：{_by_key_text()}', f'{label}: {_by_key_text()}')) from None
        raise


def release(prepared: list) -> None:
    for part in prepared or ():
        if isinstance(part, dict) and part.get('_parsed') is not None:
            part['_parsed'].close()


def heavy(prepared: list) -> bool:
    """Whether any staged file is above the old caps: its write waits for a heavy-work slot (what reads the dataset afterwards may read it whole)."""
    return any(isinstance(p, dict) and p.get('_parsed') is not None and p['_parsed'].big for p in prepared or ())


class NameConflict(ValueError):
    """A file refused because the name it writes under reads like a dataset that exists, or like more than one (name_text): a conflict (409), not a bad request."""


class UploadRefused(ValueError):
    """An upload nothing of which was written. str() is the whole message; `files` has the problem of each file that has one, by its position
    in the request, without the file's name (the page shows it on that file's row). `status`: 409 when every problem is a NameConflict, else 400."""

    def __init__(self, message: str, files: dict[int, str], status: int = 400):
        super().__init__(message)
        self.files = files
        self.status = status


def _part_jobs(conn, part, taken: dict, user: dict | None = None) -> list[dict]:
    """One uploaded file as the writes it asks for: [{'file', 'plan'}], one per sheet. A part is {'filename', 'content_base64'} and, to update
    a dataset that exists, 'target' (its name), 'mode' and for update_by_key 'key_columns'; 'name' picks the name of a new dataset (the file's
    name otherwise). A name that is taken is never decided by guessing: without a target and a mode it is refused, naming the dataset.
    Every message starts with the file's name."""
    if not isinstance(part, dict):
        raise ValueError(tr('每个文件要写成 {"filename": …, "content_base64": …}', 'Each file must be written as {"filename": …, "content_base64": …}'))
    parsed = part.get('_parsed')   # a staged file, read already (prepare)
    filename, data = (parsed.filename, None) if parsed is not None else _decode(part)
    label = PurePath(filename).name
    mode, target = part.get('mode') or None, part.get('target') or None
    if mode and mode not in UPLOAD_MODES:
        raise ValueError(tr(f'{label}：导入方式只有按主键更新（update_by_key）和覆盖（overwrite）两种', f'{label}: the import mode can only be update by key (update_by_key) or overwrite (overwrite)'))
    for field in ('target', 'name', 'mode'):
        if part.get(field) is not None and not isinstance(part[field], str):
            raise ValueError(tr(f'{label}：{field} 要写成文字', f'{label}: {field} must be text'))
    keys = part.get('key_columns')
    if keys is not None and not (isinstance(keys, list) and keys and all(isinstance(c, str) and c for c in keys)):
        raise ValueError(tr(f'{label}：主键列（key_columns）要写成列名的列表，例如 ["订单号"]', f'{label}: the key columns (key_columns) must be a list of column names, for example ["Order ID"]'))
    if keys is not None and len(set(keys)) != len(keys):
        raise ValueError(tr(f'{label}：主键列里有重复的列：{tr("、", ", ").join(c for c in dict.fromkeys(keys) if keys.count(c) > 1)}', f'{label}: the key columns repeat a column: {", ".join(c for c in dict.fromkeys(keys) if keys.count(c) > 1)}'))
    if bool(mode) != bool(target):
        raise ValueError(tr(f'{label}：要更新已有的数据集，数据集（target）和方式（mode）要一起写；不要靠文件名猜', f'{label}: to update an existing dataset, write the dataset (target) and the mode together; do not rely on guessing from the file name'))
    if mode == 'update_by_key' and not part.get('key_columns'):
        raise ValueError(tr(f'{label}：按主键更新要先选出主键列（key_columns）', f'{label}: updating by key needs the key columns (key_columns) chosen first'))
    try:
        with keeping(column=_held(conn, part, user)):
            sources = parsed.sources() if parsed is not None else load_table_file(filename, data, places=True)['sources']
    except SourceFileError as exc:
        raise ValueError(tr(f'{label}：{exc}', f'{label}: {exc}')) from None
    big = parsed is not None and parsed.big
    if big and mode == 'update_by_key':
        raise ValueError(tr(f'{label}：{_by_key_text()}', f'{label}: {_by_key_text()}'))
    if not sources:
        raise ValueError(tr(f'{label}：文件里没有数据行：第一行应是表头，下面是数据', f'{label}: the file has no data rows: the first row should be the header, with data below it'))
    if len(sources) > 1 and (target or part.get('name')):
        raise ValueError(tr(f'{label}：文件里有 {len(sources)} 个工作表（{tr("、", ", ").join(sources)}），更新或改名只能用于只有一个工作表的文件', f'{label}: the file has {len(sources)} sheets ({", ".join(sources)}); updating or renaming works only for a file with one sheet'))
    jobs = []
    for sheet, source in sources.items():
        typed = target or (part.get('name') if len(sources) == 1 and part.get('name') else None) or (PurePath(filename).stem if len(sources) == 1 else sheet)
        name = _stored_name(conn, _name(typed), str(typed).strip(), bool(target), label, user)
        if name in taken:
            raise ValueError(tr(f'{label}：和“{taken[name]}”都要写入数据集“{name}”，一次上传里一个数据集只能写一次', f'{label}: it and "{taken[name]}" both write to the dataset "{name}", and one upload may write a dataset only once'))
        if dataset_hidden(conn, name, user):   # not theirs to see, so not theirs to write to; the name is not said to be taken either
            raise ValueError(tr(f'{label}：没有叫“{name}”的数据集可以写入，也不能用这个名字新建', f'{label}: there is no dataset named "{name}" to write to, and it cannot be created with this name'))
        rights.refuse_dataset(conn, user, [name])   # the rows of a type follow its edit list: 403 with the code, before the file is read into a plan
        _held_guard(conn, name, source, mode, label, user)
        try:
            plan = plan_upload(conn, name, source['records'], mode=mode, key_columns=part.get('key_columns'),
                               rows_in=source.get('rows_read'), dropped=source.get('dropped_rows'), diff=not big, places=source.get('row_numbers'), sheet=sheet)
        except ValueError as exc:
            raise (NameConflict if isinstance(exc, AmbiguousName) else ValueError)(tr(f'{label}：{exc}', f'{label}: {exc}')) from None
        formulas = {k: v for k, v in (source.get('read_changes') or {}).items() if k.startswith('formula_')}
        if formulas:
            plan['changes']['formulas'] = formulas   # kept with the version, for its page to say what reading the formulas did
        taken[name] = label   # only a write that will happen takes the name
        jobs.append({'file': label, 'plan': plan, **({'read_changes': source['read_changes']} if source.get('read_changes') else {})})
    return jobs


def _jobs(conn, parts: list, user: dict | None = None) -> list[dict]:
    """Every uploaded file as the writes it asks for, all checked before anything is written. UploadRefused names what is wrong with each
    file that has a problem, not only the first."""
    jobs, taken, problems, conflicts = [], {}, {}, set()
    for i, part in enumerate(parts):
        try:
            jobs += _part_jobs(conn, part, taken, user)
        except rights.RightsRefused:   # not a problem of the file: the whole upload is refused, with the code (rights.may_write_dataset)
            raise
        except ValueError as exc:
            label = PurePath(str(part.get('filename') or '')).name if isinstance(part, dict) else ''
            problems[i] = str(exc).removeprefix(tr(f'{label}：', f'{label}: '))
            if isinstance(exc, (NameConflict, AmbiguousName)):
                conflicts.add(i)
    if problems:
        names = [PurePath(str(p.get('filename') or '')).name if isinstance(p, dict) else '' for p in parts]
        raise UploadRefused(tr('；', '; ').join(tr(f'{names[i]}：{m}' if names[i] else m, f'{names[i]}: {m}' if names[i] else m) for i, m in problems.items()), problems,
                            409 if conflicts == set(problems) else 400)
    return jobs


def _outcome(job: dict, done: dict) -> dict:
    dataset = done['dataset']
    changes = {k: v for k, v in done['changes'].items() if k not in ('diff', 'formulas')}   # both said on their own: diff here, formulas in read_changes
    return {'file': job['file'], 'name': job['plan']['name'], 'mode': done['mode'], 'version': dataset['version'], 'rows': dataset['rows_stored'],
            'created_version': done['created'], 'reused': done['reused'], 'same_as': changes.get('same_as'), 'changes': changes,
            **({'diff': done['changes']['diff']} if done['changes'].get('diff') else {}),   # what the new version adds, changes and removes (workspace_store.version_diff)
            'key_check': done.get('key_check') and {k: done['key_check'][k] for k in ('status', 'columns', 'rows_checked', 'violations', 'null_key_rows', 'samples')},
            **({'read_changes': job['read_changes']} if job.get('read_changes') else {})}


def upload(conn, parts: list, who: str | None, user: dict | None = None, prepared: list | None = None, preview: bool = False) -> list[dict]:
    """Save the uploaded table files: a new dataset for each name not taken, a new version for each explicit update. Everything is
    checked first (ValueError in plain Chinese, nothing written); then each is written as one version. A dataset a type this person may not see reads
    cannot be written to by them (dataset_hidden); one that backs a type they may not edit is refused whole, 403 with the code (rights.may_write_dataset). Each outcome says `recheck_error` when the checks behind what reads the dataset could not run. What the
    files send back to needs another look is told once for the whole upload (one_telling). A part may name a staged file ({'staged': id}, stage_file) in
    place of its content: `prepared` is what prepare made of the parts (the service reads staged files outside the upload lock); without it they are read
    here. A staged file is gone once an upload (not a preview) that named it is made."""
    if not parts:
        raise ValueError(tr('没有选择文件', 'No file was chosen'))
    own = prepared is None
    if own:
        prepared = prepare(conn, parts, user, preview)
    try:
        jobs = _jobs(conn, prepared, user)
        signer = str(who or '').strip() or tr('未署名', 'unsigned')
        with one_telling(conn):   # one upload, one notice per person
            outcomes = []
            if not preview:
                _claim_staged(prepared, user)
            for job in jobs:
                plan = job['plan']
                current = current_dataset(conn, plan['name'])
                incoming = plan['records']
                overwrites = (overwritten_by_upload(conn, plan['name'], current, lambda: iter(incoming), user=user)   # a warning, not a block
                              if current and not plan['unchanged'] else [])
                staged = incoming if getattr(incoming, 'staged', False) else None   # above the old caps: copied from the staging file
                with (staged.attached(conn) if staged is not None else contextlib.nullcontext()):
                    try:
                        if staged is not None and not plan['unchanged']:
                            staged.precopy(conn)
                        conn.execute('BEGIN IMMEDIATE')   # the version and the marks it keeps from the one it was uploaded over, together
                        try:
                            done = apply_upload(conn, plan, signer)
                            if done['created'] and current:   # over a version with model-written columns: they stay marked, edited by this person (carry_model_marks)
                                twin = done['changes'].get('same_as')
                                carry_model_marks(conn, done['dataset'], [current, *_rows(conn, 'SELECT * FROM dataset WHERE name = ? AND version = ?', (plan['name'], twin))], signer)
                            conn.execute('COMMIT')
                        except BaseException:
                            conn.execute('ROLLBACK')
                            raise
                        if staged is not None and done['created']:
                            staged.copied = None
                    finally:
                        if staged is not None:   # a copy in pieces no version took (a failed write, or content a version holds already)
                            staged.drop_copied(conn)
                error = recheck_after_write(conn, plan['name'], signer) if done['created'] else None
                outcomes.append({**_outcome(job, done), 'recheck_error': error, 'overwrites_action_rows': overwrites if done['created'] else []})
        return outcomes
    finally:
        if own:
            release(prepared)


def _claim_staged(prepared: list, user: dict | None) -> None:
    """Preparation precedes the upload lock. Recheck the whole plan before consuming anything, including for direct callers.
    The rows are now in memory or in a private staging database, so a write failure also leaves no upload to reuse."""
    files = [part['_parsed'] for part in prepared if part.get('_parsed') is not None and part['_parsed'].id]
    if not files:
        return
    with _STAGING:
        seen = set()
        for parsed in files:
            if parsed.id in seen or _staged_meta(parsed.folder, parsed.id, user) != parsed.meta:
                raise ValueError(_gone_text())
            seen.add(parsed.id)
        for parsed in files:
            parsed.used(claim=True)


def has_ai_values(conn) -> bool:
    """Whether the table of AI-generated values was ever made (ai_properties.AI_VALUE: only when one is first computed)."""
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'ai_value'").fetchone() is not None


def delete_dataset(conn, name: str, who: str | None, readers: list[dict]) -> dict:
    """Remove a dataset with all of its versions and their rows. Refused (ValueError naming each reader) while anything reads it: `readers`
    is what dataset_readers found. The log keeps what was removed, under a name of its own, so a dataset made later under the same name
    starts with a clean history; its key checks are deleted, and its id is never given out again. Returns {'name', 'versions', 'rows'}."""
    versions = _rows(conn, 'SELECT * FROM dataset WHERE name = ?', (name,))
    if not versions:
        raise KeyError(name)
    if readers:
        raise ValueError(tr(f'有 {len(readers)} 处在读“{name}”，先处理它们：' + tr('、', ', ').join(f'{r["kind"]}「{r["name"]}」' for r in readers), f'{len(readers)} things read "{name}"; deal with them first: ' + ', '.join(f'{ {"对象类型": "object type", "管道": "pipeline"}.get(r["kind"], r["kind"]) } "{r["name"]}"' for r in readers)))
    signer = str(who or '').strip() or tr('未署名', 'unsigned')
    stamp = _now_text()
    conn.execute('BEGIN IMMEDIATE')
    try:
        for v in versions:
            conn.execute(f'DROP TABLE IF EXISTS {_quote(v["table_name"])}')
            conn.execute('DELETE FROM "column" WHERE dataset_id = ?', (v['id'],))
            conn.execute('DELETE FROM dataset WHERE id = ?', (v['id'],))
            conn.execute('DELETE FROM check_result WHERE dataset_id = ?', (v['id'],))   # the key checks recorded on it go with it
            if has_ai_values(conn):
                conn.execute('DELETE FROM ai_value WHERE dataset_id = ?', (v['id'],))   # and the AI-generated values worked out on it
        conn.execute('DELETE FROM current_dataset WHERE name = ?', (name,))
        conn.execute('DELETE FROM source_table WHERE dataset = ?', (name,))   # it no longer comes from a source: the source can be deleted now
        renamed = conn.execute('SELECT COUNT(*), MIN(rowid), MAX(rowid) FROM log WHERE element_id = ?', (f'dataset:{name}',)).fetchone()
        conn.execute('UPDATE log SET element_id = ? WHERE element_id = ?', (f'deleted:{name}@{stamp}', f'dataset:{name}'))
        log_chain.append(conn, stamp, signer, f'deleted:{name}@{stamp}', DELETED,
                         json.dumps({'versions': len(versions), 'rows': max(v['rows_stored'] for v in versions)}, ensure_ascii=False),
                         json.dumps({'renamed_from': f'dataset:{name}', 'lines': renamed[0], 'first': renamed[1], 'last': renamed[2]}, ensure_ascii=False),
                         actor_id_for(signer))   # the chain check reads the renamed lines under their old id, and holds them to this count and range (audit_log.verify)
        conn.execute('COMMIT')
    except BaseException:
        conn.execute('ROLLBACK')
        raise
    return {'name': name, 'versions': len(versions), 'rows': max(v['rows_stored'] for v in versions)}
