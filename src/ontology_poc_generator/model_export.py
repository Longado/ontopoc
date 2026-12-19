"""The record of model calls as a download (GET /api/workspace/model/calls?from=&to=&format=csv|json), an admin's and never a token's.

Each row is a `model_call` row with the set it sent (the dataset ids and column names, from `model_sent`) and the answer it was tied to (`model_call_answer`):
no prompt, no reply and no value, which the record never holds. The range is two ISO dates (UTC), both ends included, either may be left out. The rows are read in
one transaction that is rolled back (downloads.read_once), in a heavy-work slot, at most downloads.MAX_ROWS of them (413 past it, before a row is read); the one
chained line `model_calls_exported` (who, the range, the format, how many rows) is written after the read, in a write of its own.

A CSV cell goes through the dataset CSV's formula guard (workspace_datasets._csv_cell), and every text cell, the actor's label and the surface included, first loses
format characters (a right-to-left override would turn a row around) and a leading newline; a column name in the `sent` cell is guarded one by one. JSON is data, not
a sheet: its text is cleaned the same way and not quoted."""
from __future__ import annotations

import csv
import io
import json
import re
import unicodedata
from datetime import date, datetime, timedelta, timezone

from ontology_poc_generator import downloads, heavy_work
from ontology_poc_generator.accounts import transaction
from ontology_poc_generator.lang import tr
from ontology_poc_generator.workspace_datasets import _csv_cell
from ontology_poc_generator.workspace_store import log_line

FORMATS = ('csv', 'json')
COLUMNS = ('id', 'at', 'month', 'actor_kind', 'user_id', 'token_id', 'actor_label', 'surface', 'job_kind', 'job_id', 'model', 'prompt_version', 'sent', 'kinds',
           'tokens_in', 'tokens_out', 'tokens_est', 'cost', 'price_in', 'price_out', 'outcome', 'error_code', 'ms', 'answer_id')
_DATE = re.compile(r'\d{4}-\d{2}-\d{2}')
_DROPPED = frozenset({'Cf', 'Zl', 'Zp'})   # format characters (U+202E, U+2066, U+200B ...) and the line and paragraph separators
_SELECT = ('SELECT c.id, c.at, c.month, c.actor_kind, c.user_id, c.token_id, c.actor_label, c.surface, c.job_kind, c.job_id, c.model, c.prompt_version, s.json, c.kinds_json, '
           'c.tokens_in, c.tokens_out, c.tokens_est, c.cost, c.price_in, c.price_out, c.outcome, c.error_code, c.ms, a.answer_id '
           'FROM model_call c LEFT JOIN model_sent s ON s.id = c.sent_id LEFT JOIN model_call_answer a ON a.job_id = c.job_id '
           'WHERE c.at >= ? AND c.at < ? ORDER BY c.id')
_COUNT = 'SELECT COUNT(*) FROM model_call WHERE at >= ? AND at < ?'


def _bad_range():
    return downloads.DownloadRefused(tr('日期要写成 年-月-日（例如 2026-12-19），开始日期不能晚于结束日期', 'A date is written year-month-day (for example 2026-12-19), and the first date cannot be after the last'), 400)


def _one(query: dict, name: str) -> str | None:
    found = query.get(name)
    value = (found[0] if isinstance(found, (list, tuple)) and found else found)
    return None if value in (None, '') else str(value)


def _day(text: str | None) -> date | None:
    if text is None:
        return None
    if not _DATE.fullmatch(text):
        raise _bad_range()
    try:
        return date.fromisoformat(text)
    except ValueError:
        raise _bad_range() from None


def read_query(query: dict) -> tuple[date | None, date | None, str]:
    first, last = _day(_one(query, 'from')), _day(_one(query, 'to'))
    if first and last and first > last:
        raise _bad_range()
    kind = _one(query, 'format') or 'csv'
    if kind not in FORMATS:
        raise downloads.DownloadRefused(tr('format 要是 csv 或 json', 'format is csv or json'), 400)
    return first, last, kind


def clean(value):
    """A text cell as it may leave: no format character, no leading newline. Anything but text is left as it is."""
    if not isinstance(value, str):
        return value
    return ''.join(c for c in value if unicodedata.category(c) not in _DROPPED).lstrip('\r\n')


def _sent(raw: str | None, guard: bool):
    """The set a call sent: [{dataset, columns}], read from the stored text, its names cleaned and, for a sheet, guarded one by one. None when the call sent no set."""
    if raw is None:
        return None
    try:
        sets = json.loads(raw)
    except ValueError:
        return None
    named = (lambda n: _csv_cell(clean(n))) if guard else clean
    return [{'dataset': g.get('dataset'), 'columns': [named(n) for n in g.get('columns') or [] if isinstance(n, str)]} for g in sets if isinstance(g, dict)]


def _row(record: tuple, sheet: bool) -> list:
    cells = list(record)
    sent = _sent(cells[12], sheet)
    cells[12] = json.dumps(sent, ensure_ascii=False) if sheet and sent is not None else sent
    cells[13] = clean(cells[13])
    cells = [clean(c) for c in cells]
    return [_csv_cell(c) for c in cells] if sheet else cells


def export(conn, user: dict, query: dict) -> tuple[bytes, str, str]:
    """(the file's bytes, its name, its content type): every call in the range, in the order written, read in one transaction, and one chained line saying who took it."""
    first, last, kind = read_query(query)
    low = f'{first.isoformat()}T00:00:00Z' if first else '0000-00-00T00:00:00Z'
    high = f'{(last + timedelta(days=1)).isoformat()}T00:00:00Z' if last else '9999-99-99T99:99:99Z'
    heavy_work.need()   # up to downloads.MAX_ROWS rows: in a slot, taken before the read transaction

    def read():
        downloads._bounded(conn.execute(_COUNT, (low, high)).fetchone()[0])   # past the limit: 413 before one row is read
        return [_row(r, kind == 'csv') for r in conn.execute(_SELECT, (low, high))]
    rows = downloads.read_once(conn, read)
    if kind == 'csv':
        out = io.StringIO()
        writer = csv.writer(out)
        writer.writerow(COLUMNS)
        writer.writerows(rows)
        data, content_type = out.getvalue().encode('utf-8-sig'), 'text/csv; charset=utf-8'
    else:
        data = json.dumps({'from': first and first.isoformat(), 'to': last and last.isoformat(), 'rows': len(rows), 'calls': [dict(zip(COLUMNS, r)) for r in rows]},
                          ensure_ascii=False).encode('utf-8')
        content_type = 'application/json; charset=utf-8'
    with transaction(conn):
        log_line(conn, user['username'], 'model:calls', 'model_calls_exported', None,
                 {'from': first and first.isoformat(), 'to': last and last.isoformat(), 'rows': len(rows), 'format': kind}, user.get('id'))
    stamp = datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')
    return data, f'model-calls-{stamp}.{kind}', content_type
