"""The object explorer: for one object type, its instances with filters, a chart (group × measure × aggregation × chart type), one object on a page with the
objects related to it, and "转到关联的 X" (the linked set of another type).

Nothing here computes a statistic of its own. Aggregations are the pipelines' (pipeline_ops.AGGREGATIONS and _aggregate_sql, run in SQLite on the dataset's own
table, or on the rows in a throwaway in-memory table when a derived property is read), derived properties are the stage-4 ones (derived_properties.confirmed_columns), views are object_views, relations are object_relations. What this
module adds is the selection (which rows), and the standing of a result:

  - Only confirmed things draw in colour. A result says which definitions it stands on (caliber.lines_of); when any of them is not confirmed it carries
    `confirmed: False` and the reasons, and the page draws it grey with them. That covers the type, a view, a derived property used as a group, measure or filter,
    the meanings of a code column shown by label, and a relation a pivot goes through.
  - Visibility is the rest of the app's: a type this person may not see is not there (404), a viewer reads confirmed things only, and every table, view and pivot reads
    the rows a row rule lets this person read. A person a row rule limits gets counts of their rows and never a count of the whole data.
  - Nothing is dropped quietly: empty values form a group of their own (空), values a measure cannot read are counted, groups past the cap are counted.
"""
from __future__ import annotations

from contextlib import contextmanager, nullcontext

from ontology_poc_generator import derived_properties, heavy_work
from ontology_poc_generator.lang import TrMap, tr
import contextlib
from contextvars import ContextVar
import functools
import hashlib
import json
import math
import sqlite3

from ontology_poc_generator.caliber import grey_reasons, lines_of, root_reason
from ontology_poc_generator.ai_properties import text_only_refusal
from ontology_poc_generator.derived_properties import DOUBLED_FNS, column_sql, confirmed_columns, derived_columns, doubled_over
from ontology_poc_generator.entity_names import matches_name
from ontology_poc_generator.named_views import ORDERED_TEXT
from ontology_poc_generator.object_relations import _relation_visible, as_list, name_from, relation_id
from ontology_poc_generator.object_types import OBJECT_PAGE, RELATION_PREFIX, TypeRefused, _confirmers, _content, _state_view, _type_row, dataset_columns, element_row, enum_id, type_id
from ontology_poc_generator.object_views import list_views, meaning_labels, view_id, view_summary, view_visible
from ontology_poc_generator.pipeline_expr import NUMBER_TYPES
from ontology_poc_generator.pipeline_funcs import register
from ontology_poc_generator.pipeline_ops import AGGREGATIONS, _aggregate_sql, aggregation_options
from ontology_poc_generator.row_rules import restriction
from ontology_poc_generator import reader_rows
from ontology_poc_generator.row_sql import NAME_IS, canonical_sql, contains, inline, number_cmp, register as register_readings, row_text
from ontology_poc_generator.type_access import hidden_columns
from ontology_poc_generator.sql_names import table_row
from ontology_poc_generator.workspace_store import REPEAT_SAFE, fan_note, _canonical, _quote, current_dataset, fan_marks, fan_pipelines, fan_refusal, model_written_columns, not_measured, not_measured_refusal, shown_pipeline

FILTER_OPS = TrMap({'eq': ('等于', 'equals'), 'ne': ('不等于', 'does not equal'), 'contains': ('包含', 'contains'), 'name_is': ('名称或别名等于', 'matches a name or alias'), 'gt': ('大于', 'is greater than'), 'ge': ('不小于', 'is at least'), 'lt': ('小于', 'is less than'), 'le': ('不大于', 'is at most'), 'empty': ('为空', 'is empty'), 'filled': ('有值', 'has a value')})
NO_VALUE = ('empty', 'filled')
ORDER_OPS = ('gt', 'ge', 'lt', 'le')
SIGNS = {'gt': '>', 'ge': '>=', 'lt': '<', 'le': '<='}
CHARTS = TrMap({'number': ('单个数字', 'Single number'), 'bar': ('柱状图', 'Bar chart'), 'pie': ('饼图', 'Pie chart'), 'histogram': ('直方图', 'Histogram'), 'table': ('统计表', 'Statistics table')})
STAT_COLUMNS = TrMap({'count': ('有值', 'Filled'), 'sum': ('求和', 'Sum'), 'avg': ('平均', 'Average'), 'min': ('最小', 'Min'), 'p25': ('P25', 'P25'), 'median': ('中位数', 'Median'), 'p75': ('P75', 'P75'), 'max': ('最大', 'Max')})
ADDITIVE = ('count', 'sum')   # what a pie may show: shares of a whole
MAX_FILTERS, MAX_GROUPS, MAX_BINS, OPTION_LIMIT, RELATED_SHOWN = 8, 30, 50, 20, 5
NAMED_LEFT_OUT = 10   # the groups a chart did not draw that a result names (their number is always given)
ORDERS = TrMap({'desc': ('从大到小', 'Largest first'), 'asc': ('从小到大', 'Smallest first')})
LINK_CHOICES = ('inner', 'kept')   # a group through a relation: the objects with no linked object are left out and counted (inner), or kept as a group of their own (kept)
VIA = 'via:'   # a group key "via:<relation>:<column>": a property of the type on the one end of a many-to-one relation, reached through it
def empty_group() -> str:
    return tr('（空）', '(empty)')


# --- the rows of a type as this person may read them ---------------------------------------------------------------------------------------------------
#
# The rows stay in SQLite. A selection is a condition on the type's dataset table (the row rule, then the view, the pivot, the row numbers, the filters and the
# search, each as row_sql writes it); a page, a count, a group or a key list is asked of it, and only the rows a page shows come into Python. Each row is read
# as the explorer always read it: 'pos' is its place among all the rows of the dataset (from 1), 'n' its place among the rows this person may read, 'rec' its
# columns but the hidden ones. What SQL cannot read as Python does (a derived property's value, worked out in Python by derived_properties) is read in
# Python on the rows SQL picked: a selection then carries 'post' tests, and its rows are all fetched before they are counted or paged.

def _one_read(fn):
    """The request reads in one read transaction, so every statement of it sees the same version of the file (a commit landing between two of them is
    not half seen); a caller already in a transaction keeps its own."""
    @functools.wraps(fn)
    def read(conn, *args, **kwargs):
        if conn.in_transaction:
            return fn(conn, *args, **kwargs)
        conn.execute('BEGIN')
        try:
            return fn(conn, *args, **kwargs)
        finally:
            if conn.in_transaction:
                conn.execute('COMMIT')
    return read


def _row_text(value) -> str | None:
    text = None if value is None else str(value).strip()
    return text or None


def _frame(conn, user: dict | None, english: str) -> dict:
    """The type as a table: {'row', 'content', 'dataset', 'limit', 'fields', 'by_key', 'derived', 'sql'}, the fields in the order a page lists them: derived
    properties first, then the type's own. 'sql' is how its rows are read: the quoted table, the name its row number is read by, the columns this person may
    read, the row rule's condition, and whether the row numbers are 1..rows (then a row's number is its place)."""
    row = _type_row(conn, english, user)
    content = _content(row)
    hidden = hidden_columns(conn, row['element_id'], user)   # kept from this person: not a field, and not in the stored rows they are given
    content = {**content, 'properties': [p for p in content['properties'] if p['column'] not in hidden]}
    dataset = current_dataset(conn, content['dataset'])
    if dataset is None:
        raise TypeRefused(tr(f'数据集“{content["dataset"]}”已经不在了', f'The dataset "{content["dataset"]}" is gone'), 409)
    cols = dataset_columns(conn, dataset['id'])
    gone = [p['column'] for p in content['properties'] if p['column'] not in cols]
    if gone:
        raise TypeRefused(tr(f'{dataset["name"]} 第 {dataset["version"]} 版里没有这些列了：{tr("、", ", ").join(gone)}', f'{dataset["name"]} version {dataset["version"]} no longer has these columns: {", ".join(gone)}'), 409)
    limit = restriction(conn, row['element_id'], user)
    register_readings(conn)   # the few values SQL reads in Python (row_sql)
    name = _quote(dataset['table_name'])
    stored = [c[1] for c in conn.execute(f'PRAGMA main.table_info({name})').fetchall()]
    rid = table_row(conn, name)   # rowid, or its other name (sql_names)
    reader = reader_rows.reader_of(conn, user)
    rule = reader_rows.where(conn, dataset, reader, stored, _quote)   # the rows this person reads, under their marker
    # whether a row's place is its row number: the row numbers of every row, no cell of any (a place is a row's address, the same for everyone)
    total, low, high = conn.execute(f'SELECT COUNT(*), MIN({rid}), MAX({rid}) FROM {name} {reader_rows.whole_marker(dataset, "integrity")}').fetchone()
    from ontology_poc_generator import query_sql   # query_sql reads the workspace's modules this one is read by
    guard = {}
    if query_sql.ON:   # a per-row formula is worked out in the statement that reads the rows (_fetch, column_sql); the others by evaluate, counted
        limited = reader.limit(conn, dataset['name']).clauses is not None
        held = lambda: guard.setdefault('sql', (inline(conn, *rule) or False) if limited else None)   # the reader's rule written in, once a formula needs it
        derived = derived_columns(conn, english, user, held, {c for c in stored if c not in hidden})
        if any('sql' in d for d in derived):
            derived_properties.register_text(conn)
    else:
        derived = confirmed_columns(conn, english, user)
    fields = [{'key': f'derived:{d["english_name"]}', 'column': None, 'name': d['name'], 'type': d['output_type'], 'code': False, 'derived': True, 'is_key': False,
               'confirmed': d['confirmed'], 'says': d['says'], 'element': d['id'], 'labels': {}, 'meaning': None, **({'ai_generated': True, 'model_written': True} if d.get('ai_generated') else {}), **({'ai_text': True} if d.get('ai_text') else {}),
               **({'doubled_rows': d['doubled_rows']} if d.get('doubled_rows') else {})} for d in derived]
    model = set(model_written_columns(conn, dataset['id']))   # columns of the dataset that hold what a model wrote: labelled wherever their values are shown (check D-1)
    for p in content['properties']:
        held = element_row(conn, enum_id(english, p['column'])) if p['enum'] else None
        fields.append({'key': p['column'], 'column': p['column'], 'name': p['name'], 'type': p['type'], 'code': p['enum'], 'derived': False, 'is_key': p['column'] in content['key'],
                       'confirmed': True, 'says': None, 'element': None, 'labels': meaning_labels(conn, english, p['column']) if p['enum'] else {},
                       'meaning': {'state': held['state'] if held else None, 'element': held['element_id']} if p['enum'] else None, **({'model_written': True} if p['column'] in model else {})})
    return {'row': row, 'content': content, 'dataset': dataset, 'limit': limit, 'fields': fields, 'by_key': {f['key']: f for f in fields}, 'derived': derived,
            'sql': {'name': name, 'rid': rid, 'columns': [c for c in stored if c not in hidden], 'rule': rule, 'in_place': not total or (low == 1 and high == total),
                    'places': reader_rows.whole_marker(dataset, 'integrity'), 'distinct': {c: d['distinct'] for c, d in cols.items()}, 'guard': guard.get('sql')}}


@_one_read
def _load(conn, user: dict | None, english: str) -> dict:
    """The type with every row this person may read: _frame with 'rows' (see _row), for a caller that reads them all."""
    frame = _frame(conn, user, english)
    return {**frame, 'rows': _fetch(conn, _picking(frame))}


def _row(frame: dict, pos: int, n: int, rec: dict, rid: int, worked: dict | None = None) -> dict:
    """A row as a page reads it: `pos` its place among every row, `n` among this person's, and its derived values: a formula's as the statement that read the
    row worked it out (`worked`: by its key), the others looked up by its row number `rid` (by which derived_properties keys them: a place is the number of
    another row once the table has a gap)."""
    derived = frame['derived']
    return {'n': n, 'pos': pos, 'rid': rid, 'rec': rec,
            'derived': {f'derived:{d["english_name"]}': (worked or {}).get(f'derived:{d["english_name"]}') if 'sql' in d else d['values'].get(rid) for d in derived}}


@contextmanager
def _every_row(conn):
    """A read of every row this person may read that works a formula out (_fetch, _options): under Query's statement deadline (query_sql.statement_deadline);
    past it the read is refused as Query refuses (409, its words: what to narrow, never how many rows), counted. Inside an outer deadline, that one holds."""
    from ontology_poc_generator import query_sql   # as above
    with query_sql.statement_deadline(conn) as outer:
        try:
            yield
        except sqlite3.OperationalError as exc:
            if outer is not None or 'interrupted' not in str(exc):
                raise
            query_sql._refused('derived_column', 'refused: statement past its time limit')
            raise TypeRefused(query_sql.time_limit_words(), 409) from None


def _picking(frame: dict) -> dict:
    """A selection of every row this person may read: {'frame', 'where': [(condition, parameters)], 'post': [a test on a row]}."""
    return {'frame': frame, 'where': [frame['sql']['rule']], 'post': []}


def _condition(sel: dict) -> tuple[str, list]:
    return ' AND '.join(f'({c})' for c, _ in sel['where']), [p for _, ps in sel['where'] for p in ps]


def _numbering(frame: dict, which: str) -> str:
    """SQL of (r: a row's number, k: its 'pos' or its 'n'), for a table whose row numbers are not its places or a person a row rule limits."""
    s = frame['sql']
    where = f' WHERE {s["rule"][0]}' if which == 'n' else ''
    whole = '' if which == 'n' else f' {s["places"]}'   # a 'pos' is a place among every row: their row numbers, no cell
    return f'SELECT {s["rid"]} AS r, ROW_NUMBER() OVER (ORDER BY {s["rid"]}) AS k FROM {s["name"]}{whole}{where}'


def _same(frame: dict, which: str) -> bool:
    """Whether a row's 'pos' (or 'n') is its row number."""
    return frame['sql']['in_place'] and (which == 'pos' or frame['limit'] is None)


def _numbers_of(conn, frame: dict, which: str, rids: list[int]) -> dict[int, int]:
    if _same(frame, which) or not rids:
        return {r: r for r in rids}
    s = frame['sql']
    params = frame['sql']['rule'][1] if which == 'n' else []
    sql = f'SELECT r, k FROM ({_numbering(frame, which)}{" AND" if which == "n" else " WHERE"} {s["rid"]} <= ?) WHERE r IN (SELECT value FROM json_each(?))'
    return dict(conn.execute(sql, [*params, max(rids), json.dumps(rids)]).fetchall())


def _rows_at(conn, frame: dict, which: str, numbers) -> list[int]:
    """The row numbers of the rows at these places (which: 'pos' or 'n')."""
    numbers = sorted(set(numbers))
    if _same(frame, which) or not numbers:
        return numbers
    params = frame['sql']['rule'][1] if which == 'n' else []
    return [r for (r,) in conn.execute(f'SELECT r FROM ({_numbering(frame, which)}) WHERE k IN (SELECT value FROM json_each(?))', [*params, json.dumps(numbers)])]


def _keep_rows(sel: dict, rids: list[int]) -> None:
    sel['where'].append((f'{sel["frame"]["sql"]["rid"]} IN (SELECT value FROM json_each(?))', [json.dumps(rids)]))


def _fetch(conn, sel: dict, offset: int | None = None, limit: int | None = None, columns: list[str] | None = None) -> list[dict]:
    """The rows a selection picks, in their order, as _row gives them; a page of them (offset, limit) when asked. `columns`: only these in 'rec' (a caller that
    reads no other, and a selection with no test in Python). Every row it picks, not a page: during a request, a slot of heavy_work first (need)."""
    frame, s = sel['frame'], sel['frame']['sql']
    formulas = [d for d in frame['derived'] if 'sql' in d] if columns is None or sel['post'] else []   # worked out on the rows read (column_sql)
    columns = s['columns'] if columns is None or sel['post'] else [c for c in s['columns'] if c in columns]
    where, params = _condition(sel)
    page = f' LIMIT {int(limit)} OFFSET {int(offset)}' if limit is not None and not sel['post'] else ''
    if not page:
        heavy_work.need()
    worked = ''.join(f', {column_sql(d, s["guard"])}' for d in formulas)
    with _every_row(conn) if formulas and not page else nullcontext():
        got = conn.execute(f'SELECT {s["rid"]}{"".join(", " + _quote(c) for c in columns)}{worked} FROM {s["name"]} WHERE {where} ORDER BY {s["rid"]}{page}', params).fetchall()
    rids = [g[0] for g in got]
    pos, num = _numbers_of(conn, frame, 'pos', rids), _numbers_of(conn, frame, 'n', rids)
    keys, cut = [f'derived:{d["english_name"]}' for d in formulas], 1 + len(columns)
    rows = [_row(frame, pos[g[0]], num[g[0]], dict(zip(columns, g[1:cut])), g[0], dict(zip(keys, g[cut:]))) for g in got]
    if sel['post']:
        rows = [r for r in rows if all(test(r) for test in sel['post'])]
        if limit is not None:
            rows = rows[offset:offset + limit]
    return rows


def _count(conn, sel: dict) -> int:
    if sel['post']:
        return len(_fetch(conn, sel))
    where, params = _condition(sel)
    return conn.execute(f'SELECT COUNT(*) FROM {sel["frame"]["sql"]["name"]} WHERE {where}', params).fetchone()[0]


def _value(row: dict, field: dict):
    if field.get('via'):
        return row['via'].get(field['key'])
    return row['derived'].get(field['key']) if field['derived'] else row['rec'].get(field['column'])


def _by_size(text: str) -> tuple:
    """Numbers in numeric order before the rest, which go in alphabetical order."""
    number = _number(text)
    return (number is None, number if number is not None else 0, text)


def _option_pass(conn, frame: dict) -> dict[str, list | None]:
    """The options of every stored field whose import profile says at most OPTION_LIMIT values, read in one statement over the rows this person may read
    ({column: the values, or None when there are more than OPTION_LIMIT}). The profile ("column".distinct_count: the distinct stored values of the whole
    table, written with the version by workspace_store.import_records, which every writer goes through) only chooses the fields: one this statement finds
    more values in gets None, as _options gives it. A field holding a value read as NaN is left out: _options reads it in the order of its rows. Counted
    (query_sql: field_list), as is each field read on its own."""
    from ontology_poc_generator import query_sql   # query_sql reads the workspace's modules this one is read by
    s = frame['sql']
    few = [f['column'] for f in frame['fields'] if not f['derived'] and not f.get('ai_text') and f['column'] in s['columns']
           and s['distinct'].get(f['column'], OPTION_LIMIT + 1) <= OPTION_LIMIT]
    if not few:
        return {}
    texts = [row_text(_quote(c)) for c in few]
    arrays = ', '.join(f'json_group_array(DISTINCT {t}) FILTER (WHERE {t} IS NOT NULL)' for t in texts)
    got = conn.execute(f'SELECT {arrays} FROM {s["name"]} WHERE ({s["rule"][0]})', s['rule'][1]).fetchone()
    out = {}
    for column, array in zip(few, got):
        seen = json.loads(array) if array else []
        if len(seen) <= OPTION_LIMIT and any(math.isnan(n) for v in seen if (n := _number(v)) is not None):
            query_sql.fell_back('field_list', 'a value read as NaN, listed in the order of the rows')
            continue
        out[column] = seen if len(seen) <= OPTION_LIMIT else None
    query_sql._ran('field_list')
    return out


def _options(conn, frame: dict, field: dict) -> list[dict] | None:
    """The values a filter on this field can be picked from, read from the rows this person may read (so a limited person is not told what the whole data holds):
    None when there are more than OPTION_LIMIT of them. They are sorted from the order they first come in, which decides where a value read as NaN goes.
    A field _option_pass read (frame['options']) is taken from it."""
    read = (frame.get('options') or {}).get(field['column'], ...) if not field['derived'] else ...
    if read is not ...:
        return None if read is None else [{'value': v, 'label': field['labels'].get(v)} for v in sorted(read, key=_by_size)]
    formula = next((d for d in frame['derived'] if field['derived'] and f'derived:{d["english_name"]}' == field['key'] and 'sql' in d), None)
    if formula is not None:   # worked out over the rows this person may read, in the order of their first row (as below)
        s = frame['sql']
        heavy_work.need()
        with _every_row(conn):
            seen = [v for v, _ in conn.execute(f'SELECT v, MIN(r) FROM (SELECT {s["rid"]} AS r, {row_text(column_sql(formula, s["guard"]))} AS v FROM {s["name"]} WHERE ({s["rule"][0]})) '
                                               f'WHERE v IS NOT NULL GROUP BY v ORDER BY 2 LIMIT {OPTION_LIMIT + 1}', s['rule'][1])]
    elif field['derived']:   # worked out in Python: read on the rows this person may read
        seen = list(dict.fromkeys(v for r in _fetch(conn, _picking(frame), columns=[]) if (v := _row_text(_value(r, field))) is not None))
    else:
        s, text = frame['sql'], row_text(_quote(field['column']))
        seen = [v for (v,) in conn.execute(f'SELECT DISTINCT {text} FROM {s["name"]} WHERE ({s["rule"][0]}) AND {text} IS NOT NULL LIMIT {OPTION_LIMIT + 1}', s['rule'][1])]
        if len(seen) <= OPTION_LIMIT and any(math.isnan(n) for v in seen if (n := _number(v)) is not None):
            seen = [v for v, _ in conn.execute(f'SELECT {text}, MIN({s["rid"]}) FROM {s["name"]} WHERE ({s["rule"][0]}) AND {text} IS NOT NULL GROUP BY 1 ORDER BY 2', s['rule'][1])]
    if len(seen) > OPTION_LIMIT:
        return None
    return [{'value': v, 'label': field['labels'].get(v)} for v in sorted(seen, key=_by_size)]


def _field_view(conn, table: dict, f: dict, with_options: bool = True) -> dict:
    out = {k: f[k] for k in ('key', 'name', 'type', 'code', 'derived', 'is_key', 'confirmed', 'says')}
    if f.get('ai_generated'):   # a value the model wrote for each row: labelled wherever it is shown
        out['ai_generated'] = True
    if f.get('model_written'):   # ...as is a column of the dataset the model wrote (model_text.LABELS: its options too)
        out['model_written'] = True
    if f.get('ai_text'):   # words the model wrote: no group, no filter, and no list of its values to pick one from (ai_properties.text_only_refusal)
        out['groupable'] = False
    out['numeric'] = f['type'] in NUMBER_TYPES and not f['code']
    out['ordered'] = f['type'] in NUMBER_TYPES or f['type'] in ORDERED_TEXT
    out['meaning_state'] = f['meaning']['state'] if f['meaning'] else None
    out['labels'] = f['labels']
    if with_options:
        out['options'] = None if f.get('ai_text') else _options(conn, table, f)
    return out


# --- what to select ----------------------------------------------------------------------------------------------------------------------------------------

def _text_of(value, what: str, limit: int = 200) -> str:
    if not isinstance(value, str) or len(value) > limit:
        raise TypeRefused(tr(f'{what}要写成文字，最多 {limit} 个字符', f'{what} must be text of at most {limit} characters'))
    return value


def whole_page(value) -> int:
    if not isinstance(value, int) or isinstance(value, bool):
        raise TypeRefused(tr('page 要是一个整数', 'page must be a whole number'))
    return value


def normalize_query(raw, depth: int = 0) -> dict:
    """{'type', 'view', 'filters': [{'field', 'op', 'value'}], 'rows': [numbers] | None, 'pivot': {'relation', 'side', 'source': query} | None} from what a page sent."""
    if not isinstance(raw, dict) or not isinstance(raw.get('type'), str) or not raw['type']:
        raise TypeRefused(tr('要写明看哪个对象类型（type）', 'Say which object type to look at (type)'))
    view = raw.get('view')
    if view not in (None, '') and not isinstance(view, str):
        raise TypeRefused(tr('视图要写它的名字', 'A view needs its name'))
    filters = raw.get('filters') or []
    if not isinstance(filters, list) or len(filters) > MAX_FILTERS or not all(isinstance(f, dict) for f in filters):
        raise TypeRefused(tr(f'条件最多 {MAX_FILTERS} 个', f'At most {MAX_FILTERS} conditions'))
    clean = []
    for f in filters:
        op = f.get('op')
        if not isinstance(op, str) or op not in FILTER_OPS:
            raise TypeRefused(tr(f'条件的比较方式要是 {tr("、", ", ").join(FILTER_OPS)} 之一', f'A condition must compare with one of: {", ".join(FILTER_OPS)}'))
        clean.append({'field': _text_of(f.get('field'), tr('条件的字段', 'A condition field')), 'op': op, 'value': '' if op in NO_VALUE else _text_of(f.get('value', ''), tr('条件的取值', 'A condition value'))})
    rows = raw.get('rows')
    if rows is not None and (not isinstance(rows, list) or len(rows) > 100 or not all(isinstance(n, int) and not isinstance(n, bool) and n > 0 for n in rows)):
        raise TypeRefused(tr('rows 要写成行号列表（最多 100 个）', 'rows must be a list of row numbers (at most 100)'))
    pivot = raw.get('pivot')
    if pivot is not None:
        if depth or not isinstance(pivot, dict) or pivot.get('side') not in ('from', 'to') or not isinstance(pivot.get('relation'), str):
            raise TypeRefused(tr('转到关联对象要写明哪个关系（relation）、起点在关系的哪一端（side）和起点的选法（source）；只能转一次', 'Going to related objects needs the relation, which end of it you start from (side) and how the start is chosen (source); you can go only once'))
        pivot = {'relation': pivot['relation'], 'side': pivot['side'], 'source': normalize_query(pivot.get('source'), depth + 1)}
    search = raw.get('search')
    if search is not None and not isinstance(search, str):
        raise TypeRefused(tr('搜索要写成文字', 'The search must be text'))
    query = {'type': raw['type'], 'view': view or None, 'filters': clean, 'rows': rows, 'pivot': pivot}
    if search is not None and len(search) > 100:
        raise TypeRefused(tr('搜索最多 100 个字符', 'The search is at most 100 characters'))
    if search and search.strip():
        query['search'] = search.strip()   # only a word that says something is kept: the queries the pages built before it carry no key
    return query


def _number(text):
    try:
        return float(str(text).strip())
    except ValueError:
        return None


def _matches(row: dict, field: dict, flt: dict) -> bool:
    v, op = _row_text(_value(row, field)), flt['op']
    if op == 'empty':
        return v is None
    if op == 'filled':
        return v is not None
    wanted = flt['value'].strip()
    if op == 'eq':
        return v is not None and _canonical(v) == _canonical(wanted)
    if op == 'ne':
        return v is None or _canonical(v) != _canonical(wanted)
    if op == 'name_is':
        return v is not None and matches_name(v, wanted)
    if op == 'contains':
        return v is not None and (wanted.casefold() in v.casefold() or wanted.casefold() in (field['labels'].get(v) or '').casefold())
    if v is None:
        return False
    if field['type'] in NUMBER_TYPES:
        a, b = _number(v), _number(wanted)
        if a is None or b is None:
            return False
        return {'gt': a > b, 'ge': a >= b, 'lt': a < b, 'le': a <= b}[op]
    return {'gt': v > wanted, 'ge': v >= wanted, 'lt': v < wanted, 'le': v <= wanted}[op]


def _holds_word(row: dict, fields: list[dict], word: str) -> bool:
    """Whether the word is in the key or any column of the row (a code is also read by its meaning), ignoring case."""
    wanted = word.casefold()
    for f in fields:
        if f.get('ai_text'):   # words the model wrote are not searched either
            continue
        v = _row_text(_value(row, f))
        if v is not None and (wanted in v.casefold() or wanted in (f['labels'].get(v) or '').casefold()):
            return True
    return False


def _check_filters(table: dict, filters: list[dict]) -> list[dict]:
    fields = []
    for flt in filters:
        field = table['by_key'].get(flt['field'])
        if field is None:
            raise TypeRefused(tr(f'这个对象类型里没有“{flt["field"]}”这个字段', f'This object type has no field "{flt["field"]}"'))
        if field.get('ai_text'):
            raise TypeRefused(text_only_refusal(field['name']))
        if flt['op'] in ORDER_OPS and not (field['type'] in NUMBER_TYPES or field['type'] in ORDERED_TEXT):
            raise TypeRefused(tr(f'“{field["name"]}”是{field["type"]}，不能比大小；数字、年月、日期才可以', f'"{field["name"]}" is {field["type"]} and cannot be compared by size; only numbers, months and dates can'))
        if flt['op'] not in NO_VALUE and not flt['value'].strip():
            raise TypeRefused(tr(f'“{field["name"]}”的条件要写取值', f'The condition on "{field["name"]}" needs a value'))
        if flt['op'] in ORDER_OPS and field['type'] in NUMBER_TYPES and _number(flt['value']) is None:
            raise TypeRefused(tr(f'“{field["name"]}”是数字，条件的取值要写成数字', f'"{field["name"]}" is a number, so the condition value must be a number'))
        fields.append(field)
    return fields


def _filter_sql(field: dict, flt: dict) -> tuple[str, list] | None:
    """_matches on a stored column, as a condition on the table (row_sql); None for a field SQL cannot read (a derived property: _matches reads it in Python)."""
    if field['derived'] or field.get('via'):
        return None
    column = _quote(field['column'])
    text, op = row_text(column), flt['op']
    if op == 'empty':
        return f'{text} IS NULL', []
    if op == 'filled':
        return f'{text} IS NOT NULL', []
    wanted = flt['value'].strip()
    if op == 'eq':   # a value spelt as a key is matched as every surface resolves a key (D-4): the canonical form of a filled value is never empty
        return f'{canonical_sql(column)} = ?', [_canonical(wanted)]
    if op == 'ne':
        return f'{canonical_sql(column)} IS NOT ?', [_canonical(wanted)]
    if op == 'name_is':
        return f'{NAME_IS}({text}, ?)', [wanted]
    if op == 'contains':
        found, params = contains(text, wanted)
        labelled = [v for v, label in field['labels'].items() if wanted.casefold() in (label or '').casefold()]
        return f'({text} IS NOT NULL AND ({found} OR {text} IN (SELECT value FROM json_each(?))))', [*params, json.dumps(labelled)]
    if field['type'] in NUMBER_TYPES:
        bound = _number(wanted)
        if bound is None:
            return '0', []
        found, params = number_cmp(text, op, bound)
        return f'({text} IS NOT NULL AND {found})', params
    return f'{text} {SIGNS[op]} ?', [wanted]


def _search_sql(fields: list[dict], word: str) -> tuple[str, list] | None:
    """_holds_word as a condition; None when a field it reads is derived."""
    wanted = word.casefold()
    parts, params = [], []
    for f in fields:
        if f.get('ai_text'):   # words the model wrote are not searched either
            continue
        if f['derived']:
            return None
        text = row_text(_quote(f['column']))
        found, more = contains(text, word)
        labelled = [v for v, label in f['labels'].items() if wanted in (label or '').casefold()]
        parts.append(f'({text} IS NOT NULL AND ({found} OR {text} IN (SELECT value FROM json_each(?))))')
        params += [*more, json.dumps(labelled)]
    return ' OR '.join(parts) or '0', params


_SEARCHING: ContextVar = ContextVar('ontopoc_explorer_searching', default=None)


@contextlib.contextmanager
def searching(confirmed_only: bool):
    """Around a read for /api/v1: a search reads only the confirmed fields (confirmed_only), or every field it reads with its derived properties counted
    among what the answer stands on. Outside it (the pages), a search reads every field as it always has."""
    reset = _SEARCHING.set('confirmed' if confirmed_only else 'all')
    try:
        yield
    finally:
        _SEARCHING.reset(reset)


def _select(conn, user: dict | None, query: dict) -> dict:
    """What a normalised query picks, over what this person may read: {'frame', 'sel' (see _picking), 'used' (the definitions it stands on: element ids), 'fields'
    (the fields its filters read), 'walk' (a pivot's, for _pivot_counts)}. A view keeps its rows, a pivot takes the rows of the other type that the source rows
    link to, a filter keeps what it says, rows names row numbers."""
    frame = _frame(conn, user, query['type'])
    sel, used = _picking(frame), [frame['row']['element_id']]
    if query['view']:
        vrow = element_row(conn, view_id(query['view']))
        if vrow is None or not view_visible(conn, vrow, user) or _content(vrow)['type'] != query['type']:
            raise TypeRefused(tr(f'这个对象类型没有叫“{query["view"]}”的视图', f'This object type has no view named "{query["view"]}"'), 404)
        summary = view_summary(conn, _content(vrow), reader_rows.reader_of(conn, user) if frame['limit'] is not None else None)   # a row rule limits the type: over this person's rows
        if summary['problems']:
            raise TypeRefused(tr(f'视图“{query["view"]}”现在读不了：{summary["problems"][0]}', f'The view "{query["view"]}" cannot be read now: {summary["problems"][0]}'), 409)
        _keep_rows(sel, summary['positions'])   # row numbers (object_views.view_summary)
        used.append(vrow['element_id'])
    walk = None
    if query['pivot']:
        more, walk = _pivot(conn, user, query, sel)
        used += more
    if query['rows'] is not None:
        _keep_rows(sel, _rows_at(conn, frame, 'n', query['rows']))
    fields = _check_filters(frame, query['filters'])
    for flt, field in zip(query['filters'], fields):
        found = _filter_sql(field, flt)
        if found is None:
            sel['post'].append(lambda r, field=field, flt=flt: _matches(r, field, flt))
        else:
            sel['where'].append(found)
    if query.get('search'):
        searched = frame['fields']
        mode = _SEARCHING.get()
        if mode == 'confirmed':
            searched = [f for f in searched if not (f['derived'] and not f['confirmed'])]
        found = _search_sql(searched, query['search'])
        if found is None:
            sel['post'].append(lambda r: _holds_word(r, searched, query['search']))
        else:
            sel['where'].append(found)
        if mode is not None:   # the derived properties a search reads are definitions the answer stands on (api_v1); the pages' own answers stay as they were
            used += [f['element'] for f in searched if f['derived'] and not f.get('ai_text')]
    used += [f['element'] for f in fields if f['derived']]
    return {'frame': frame, 'sel': sel, 'used': used, 'fields': fields, 'walk': walk}


@_one_read
def select(conn, user: dict | None, query: dict) -> dict:
    """The rows a normalised query picks, over what this person may read, all of them: {'table', 'rows', 'used', 'fields'}, and 'pivot' for a pivot."""
    got = _select(conn, user, query)
    rows = _fetch(conn, got['sel'])
    return {'table': got['frame'], 'rows': rows, 'used': got['used'], 'fields': got['fields'], **({'pivot': _pivot_counts(conn, got)} if got['walk'] else {})}


def select_some(conn, user: dict | None, query: dict, enough) -> dict:
    """As select (no pivot counts), but the rows read in pages in their order, stopping once enough(the rows so far) holds: a caller with a cap reads at most
    a page past it, never the whole table. {'rows', 'used', 'complete': whether every row the query picks was read}."""
    got = _select(conn, user, query)
    sel = got['sel']
    frame, s = sel['frame'], sel['frame']['sql']
    where, params = _condition(sel)
    formulas = [d for d in frame['derived'] if 'sql' in d]   # worked out on each page's rows, under the reader's rule (column_sql), as _fetch and page_after do
    worked = ''.join(f', {column_sql(d, s["guard"])}' for d in formulas)
    keys, cut = [f'derived:{d["english_name"]}' for d in formulas], 1 + len(s['columns'])
    rows, last = [], None
    with _every_row(conn) if formulas else nullcontext():   # a set filtered on a formula may read every page: under one Query deadline, as _fetch
        while True:
            after = f' AND {s["rid"]} > ?' if last is not None else ''
            page = conn.execute(f'SELECT {s["rid"]}{"".join(", " + _quote(c) for c in s["columns"])}{worked} FROM {s["name"]} WHERE ({where}){after} ORDER BY {s["rid"]} LIMIT {SOME_PAGE}',
                                [*params, *([last] if last is not None else [])]).fetchall()
            if not page:
                return {'rows': rows, 'used': got['used'], 'complete': True}
            last = page[-1][0]
            rids = [g[0] for g in page]
            pos, num = _numbers_of(conn, frame, 'pos', rids), _numbers_of(conn, frame, 'n', rids)
            for g in page:
                r = _row(frame, pos[g[0]], num[g[0]], dict(zip(s['columns'], g[1:cut])), g[0], worked=dict(zip(keys, g[cut:])))
                if all(test(r) for test in sel['post']):
                    rows.append(r)
                    if enough(rows):
                        return {'rows': rows, 'used': got['used'], 'complete': False}


SOME_PAGE = 200   # the rows select_some reads at once


def _key_sql(columns: list[str], readable: list[str]) -> list[str] | None:
    """The canonical form of each key column, as SQL; None when one of them is hidden from this person or gone (its value reads as None: no key)."""
    if any(c not in readable for c in columns):
        return None
    return [canonical_sql(_quote(c)) for c in columns]


def _in_keys(forms: list[str], keys) -> tuple[str, list]:
    """A row whose key (forms, each canonical) is one of these tuples."""
    keys = sorted(keys)
    if len(forms) == 1:
        return f'{forms[0]} IN (SELECT value FROM json_each(?))', [json.dumps([k[0] for k in keys])]
    picks = ', '.join(f"json_extract(value, '$[{i}]')" for i in range(len(forms)))
    return f'({", ".join(forms)}) IN (SELECT {picks} FROM json_each(?))', [json.dumps([list(k) for k in keys])]


def _pivot(conn, user: dict | None, query: dict, sel: dict) -> tuple[list[str], dict]:
    """(the definitions the pivot stands on, what _pivot_counts needs); `sel` is held to the rows of its type the source rows link to. A many-to-many relation
    is walked through its link table (each link row names one object at each end) or on the key both types share; a relation on several column pairs matches
    a row when every pair holds; a key is matched as every surface reads one (_canonical), each column of it, and a key with an empty column finds nothing."""
    p, frame = query['pivot'], sel['frame']
    relation = element_row(conn, relation_id(p['relation']))
    if relation is None or not _relation_visible(conn, relation, user):
        raise TypeRefused(tr('没有这个关系', 'There is no such relation'), 404)
    rc = _content(relation)
    other = 'to' if p['side'] == 'from' else 'from'
    if rc[p['side']] != p['source']['type'] or rc[other] != query['type']:
        raise TypeRefused(tr(f'关系“{rc["name"]}”不是从“{p["source"]["type"]}”连到“{query["type"]}”的', f'The relation "{rc["name"]}" does not connect "{p["source"]["type"]}" to "{query["type"]}"'))
    source = _select(conn, user, p['source'])
    src_cols, dst_cols = as_list(rc[f'{p["side"]}_column']), as_list(rc[f'{other}_column'])
    through: dict | None = None   # through a link table: {a source key: the target keys its link rows name}
    link = rc.get('link')
    if link:
        dataset = current_dataset(conn, link['dataset'])
        if dataset is None:
            raise TypeRefused(tr(f'数据集“{link["dataset"]}”已经不在了', f'The dataset "{link["dataset"]}" is gone'), 409)
        here, there = as_list(link[f'{p["side"]}_column']), as_list(link[f'{other}_column'])
        through = {}
        heavy_work.need()   # every row of the link table, during a request in a slot
        name = _quote(dataset['table_name'])
        stored = [d[0] for d in conn.execute(f'SELECT * FROM {name} LIMIT 0').description]
        wanted = [c for c in dict.fromkeys([*here, *there]) if c in stored]
        for values in conn.execute(f'SELECT {", ".join(_quote(c) for c in wanted) or "NULL"} FROM {name} ORDER BY {table_row(conn, name)}'):
            rec = dict(zip(wanted, values))
            a, b = _key(rec, here), _key(rec, there)
            if a is not None and b is not None:
                through.setdefault(a, set()).add(b)
    reached = []   # for each source row: the target keys it reaches
    for r in _fetch(conn, source['sel'], columns=src_cols):
        k = _key(r['rec'], src_cols)
        reached.append(set() if k is None else through.get(k, set()) if through is not None else {k})
    linked = set().union(*reached)
    forms = _key_sql(dst_cols, frame['sql']['columns'])
    sel['where'].append(_in_keys(forms, linked) if forms is not None and linked else ('0', []))
    side_name = name_from(rc, p['side'])
    walk = {'relation': relation, 'content': rc, 'name': side_name, 'reached': reached, 'forms': forms, 'columns': dst_cols,
            'source': {'type': p['source']['type'], 'name': source['frame']['content']['name']}, 'target': {'type': query['type'], 'name': frame['content']['name']},
            'who_can_confirm': [] if relation['state'] == 'confirmed' else _confirmers(conn, relation, user)[1]}
    return [relation['element_id'], *source['used']], walk


def _key(rec: dict, columns: list[str]) -> tuple | None:
    """A row's key on these columns as it is matched (_canonical, each column), or None when any of them is empty."""
    parts = []
    for c in columns:
        if _row_text(rec.get(c)) is None:
            return None
        parts.append(_canonical(rec.get(c)))
    return tuple(parts)


def _pivot_counts(conn, got: dict) -> dict:
    """What a pivot says beside its rows (after the target's own filters): the relation and whether it is confirmed (who can confirm it when not), the objects on
    each side (the source objects picked, how many of them reach one, the target objects reached) and, across a many-to-many relation, the overlap as the relation
    reports it for a grouped answer: source objects that reach more than one target, and target objects reached from more than one source (adding up per source
    counts those twice)."""
    walk, sel = got['walk'], got['sel']
    row, rc = walk['relation'], walk['content']
    per_key: dict = {}
    if walk['forms'] is not None:
        if sel['post']:
            for r in _fetch(conn, sel, columns=walk['columns']):
                k = _key(r['rec'], walk['columns'])
                per_key[k] = per_key.get(k, 0) + 1
        else:
            where, params = _condition(sel)
            for *k, n in conn.execute(f'SELECT {", ".join(walk["forms"])}, COUNT(*) FROM {sel["frame"]["sql"]["name"]} WHERE {where} GROUP BY {", ".join(str(i + 1) for i in range(len(walk["forms"])))}', params):
                per_key[tuple(k)] = n
    reach = [sum(per_key.get(k, 0) for k in keys) for keys in walk['reached']]
    sources_of: dict = {}
    for keys in walk['reached']:
        for k in keys:
            sources_of[k] = sources_of.get(k, 0) + 1
    out = {'relation': rc['english_name'], 'name': walk['name'], 'cardinality': rc['cardinality'], 'state': row['state'], 'confirmed': row['state'] == 'confirmed',
           'who_can_confirm': walk['who_can_confirm'],
           'sides': {'source': {**walk['source'], 'objects': len(walk['reached']), 'linked': sum(1 for n in reach if n)}, 'target': {**walk['target'], 'objects': sum(per_key.values())}},
           'overlap': None}
    if rc['cardinality'] == 'many_to_many':
        several = sum(1 for n in reach if n > 1)
        shared = sum(n for k, n in per_key.items() if sources_of.get(k, 0) > 1)
        out['overlap'] = {'sources': several, 'targets': shared, 'any': bool(several or shared)}
    return out


# --- standing ------------------------------------------------------------------------------------------------------------------------------------------------

def _standing(conn, used: list[str], notes: list[str] = (), user: dict | None = None) -> dict:
    """{'confirmed', 'reasons', 'lines'}: the caliber of what was selected. The type itself is a line only when it is not confirmed (a confirmed type is no
    definition worth reciting on every card). `notes` are sentences about the columns it read that the definitions do not carry (含重复计算), added as lines that are
    in colour: they are a caution, not a reason to grey."""
    lines = lines_of(conn, used, user)   # a reason quoting whole-data counts: not to a person a row rule limits
    shown = [l for l in lines if l['kind'] != 'type' or not l['confirmed']]
    return {'confirmed': all(l['confirmed'] for l in lines), 'reasons': grey_reasons(lines), 'why': root_reason(conn, lines, user),
            'lines': [*shown, *({'id': f'note:{n}', 'kind': 'note', 'name': n, 'confirmed': True, 'line': n} for n in notes)]}


def _doubled_groups(rows: list[dict], group: dict, measure: dict) -> dict:
    """{a group's key: the doubled-sum flag over its own rows} for the groups that count an object twice."""
    members: dict = {}
    for r in rows:
        members.setdefault(_row_text(_value(r, group)), []).append(r['rid'])   # by row number, as derived_properties keys its doubled rows
    return {k: d for k, owners in members.items() if (d := doubled_over(measure['doubled_rows'], owners))}


def _flagged(conn, body: dict, used: list[str], notes: list[str], measure: dict | None, doubled: dict | None, by_group: dict | None, drawn: list[dict] | None, user: dict | None = None) -> dict:
    """The chart with its standing and the doubled-sum flag over the rows it charts: one value's over all of them; each drawn group's (bar, slice or table row)
    over its own, and the chart's as a whole (the groups' together) only when a drawn group carries one."""
    if by_group is not None and drawn is not None:
        flagged = [i for i in drawn if i['key'] in by_group]
        for i in flagged:
            i['doubled'] = by_group[i['key']]
        if flagged:
            doubled = {'relations': flagged[0]['doubled']['relations'], 'shared': sum(i['doubled']['shared'] for i in flagged), 'repeated': sum(i['doubled']['repeated'] for i in flagged)}
    notes = [*notes, *([_doubled_note(measure['name'], doubled)] if doubled else [])]
    return {**body, 'standing': _standing(conn, used, notes, user), **({'doubled': doubled} if doubled else {})}


def _doubled_note(name: str, doubled: dict) -> str:
    """The doubled-sum flag of a derived property a chart adds up or averages, as a line of its standing."""
    names = tr('、', ', ').join(tr(f'“{n}”', f'"{n}"') for n in doubled['relations'])
    return tr(f'“{name}”经过多对多关系{names}，有的对象算进了不止一个值：把它加起来会重复算', f'"{name}" goes across the many-to-many relation {names} and some objects went into more than one value: adding it up counts them twice')


def _fan_notes(conn, table: dict, fields: list, user: dict | None) -> list[str]:
    """For the columns of this type that a chart or table reads: the sentence about each that was worked out over a repeated join (over this person's rows,
    when a row rule limits them)."""
    dataset = table['dataset']
    fanned = fan_marks(conn, dataset['id'], reader_rows.reader_of(conn, user))
    return [tr(f'“{f["name"]}”{fan_note()}', f'"{f["name"]}" {fan_note()}') for f in fields if f is not None and not f['derived'] and not f.get('via') and f.get('column') in fanned]


def _fan_of(conn, user: dict | None, table: dict, field: dict) -> tuple[bool, str | None]:
    """(whether this field of the type is a figure a join copied: a column in fan_marks of the dataset version it reads, or a derived function worked out from one;
    the pipeline whose join did, None when this person may not open it)."""
    marked = fan_pipelines(conn, table['dataset']['id'], user)
    if not marked or field.get('via'):
        return False, None
    if not field['derived']:
        return field['column'] in marked, marked.get(field['column'])
    content = _content(element_row(conn, field['element']))
    hit = [i['column'] for i in content.get('inputs') or [] if i.get('column') in marked] if content['kind'] == 'function' else []
    return bool(hit), marked[hit[0]] if hit else None


def _type_line(conn, user: dict | None, row: dict) -> dict:
    content = _content(row)
    return {'id': content['english_name'], 'name': content['name'], **{k: v for k, v in _state_view(conn, row, user).items() if k in ('state', 'proposed_by', 'reason', 'confirmed_by', 'confirmed_on')}}


# --- the page of a type ------------------------------------------------------------------------------------------------------------------------------------

def _relations_of(conn, user: dict | None, english: str) -> list[dict]:
    """The relations of a type this person may see, each way: a pivot goes from the type to the one on the other end."""
    relations = []
    for (element_id,) in conn.execute('SELECT element_id FROM element_state WHERE element_id LIKE ? ORDER BY element_id', (f'{RELATION_PREFIX}%',)).fetchall():
        rel = element_row(conn, element_id)
        rc = _content(rel)
        if english not in (rc['from'], rc['to']) or not _relation_visible(conn, rel, user):   # every relation: many to many and several column pairs too
            continue
        who = [] if rel['state'] == 'confirmed' else _confirmers(conn, rel, user)[1]   # a pivot over it is grey until one of them confirms it
        for side in ('from', 'to'):
            if rc[side] == english:   # a relation of a type to itself is two ways: as the one it starts from, and as the one it ends at
                other = rc['to' if side == 'from' else 'from']
                relations.append({'id': rc['english_name'], 'name': name_from(rc, side), **({'relation_name': rc['name']} if name_from(rc, side) != rc['name'] else {}),
                                  'side': side, 'other': other, 'other_name': _content(element_row(conn, type_id(other)))['name'],
                                  'state': rel['state'], 'confirmed': rel['state'] == 'confirmed', 'cardinality': rc['cardinality'], 'who_can_confirm': who,
                                  **({'link': rc['link']['dataset']} if rc.get('link') else {}), **({'link_default': rc['link_default']} if rc.get('link_default') and rel['state'] == 'confirmed' else {})})   # said only once confirmed
    return relations


@_one_read
def explore_meta(conn, user: dict | None, english: str) -> dict:
    """What the explorer offers on a type: its fields (with the values a filter can be picked from), the views, and the relations a pivot can go through."""
    table = _frame(conn, user, english)
    table['options'] = _option_pass(conn, table)   # the fields with few values, in one statement
    row = table['row']
    return {'type': _type_line(conn, user, row), 'dataset': table['dataset']['name'], 'dataset_version': table['dataset']['version'], 'rows': _count(conn, _picking(table)),
            'rows_limited': table['limit'] is not None, 'fields': [_field_view(conn, table, f) for f in table['fields']],
            'views': [{k: v[k] for k in ('id', 'name', 'says', 'state', 'reason', 'confirmed_by', 'confirmed_on')} for v in list_views(conn, english, user) if not v['problems']],
            'relations': _relations_of(conn, user, english), 'reach': reach_options(conn, user, english), 'charts': CHARTS, 'aggregations': AGGREGATIONS, 'filter_ops': FILTER_OPS}


def name_field(table: dict) -> dict | None:
    """The column that names an object of this type (客户名称, 产品名称, name): a text column, not the key, called ...名称, ...名, or name; None when no column does."""
    for f in table['fields']:
        if f['derived'] or f['is_key'] or f['code'] or f['type'] != 'text':
            continue
        if f['name'].endswith(('名称', '名')) or f['name'].casefold().endswith('name'):
            return f
    return None


def _name_of(table: dict, row: dict) -> str | None:
    f = name_field(table)
    return None if f is None else _row_text(_value(row, f))


def _object_key(table: dict, row: dict) -> tuple[dict, str]:
    key = {c: row['rec'].get(c) for c in table['content']['key']}
    return key, ' + '.join('' if v is None else str(v) for v in key.values())


def _display(table: dict, row: dict) -> list:
    return [_value(row, f) for f in table['fields']]


def _columns(table: dict) -> list[dict]:
    return [{'column': f['key'], 'name': f['name'], 'type': f['type'], 'key': f['is_key'], 'derived': f['derived'], 'confirmed': f['confirmed'], 'says': f['says'],
             **({'ai_generated': True} if f.get('ai_generated') else {}), **({'model_written': True} if f.get('model_written') else {})} for f in table['fields']]


def _enums(table: dict) -> dict:
    return {f['key']: {'state': f['meaning']['state'], 'labels': f['labels']} for f in table['fields'] if f['code']}


@_one_read
def explore_table(conn, user: dict | None, raw_query, page=1) -> dict:
    """One page of the instances a query selects, in the shape the objects tab reads (columns, rows, enums), with the row number of each (for its own page) and the standing."""
    query = normalize_query(raw_query)
    got = _select(conn, user, query)
    table, sel = got['frame'], got['sel']
    total = _count(conn, sel)
    pages = max(1, -(-total // OBJECT_PAGE))
    page = min(max(whole_page(page), 1), pages)
    shown = _fetch(conn, sel, (page - 1) * OBJECT_PAGE, OBJECT_PAGE)
    return {'query': query, 'columns': _columns(table), 'rows': [_display(table, r) for r in shown], 'numbers': [r['n'] for r in shown], 'total': total, 'page': page, 'pages': pages,
            'limit': OBJECT_PAGE, 'dataset': table['dataset']['name'], 'dataset_version': table['dataset']['version'], 'rows_limited': table['limit'] is not None,
            'enums': _enums(table), 'standing': _standing(conn, got['used'], _fan_notes(conn, table, table['fields'], user), user), **({'pivot': _pivot_counts(conn, got)} if got['walk'] else {})}


# --- charts --------------------------------------------------------------------------------------------------------------------------------------------------

def normalize_chart(raw) -> dict:
    """{'kind', 'group', 'measure', 'fn', 'bins', 'top', 'order'} from what a page sent; what is missing for the kind is said in words. `top` keeps the N biggest
    groups of a bar, a pie or a statistics table (by value; a statistics table by rows), `order` puts the groups from the biggest or the smallest."""
    if not isinstance(raw, dict) or not isinstance(raw.get('kind'), str) or raw['kind'] not in CHARTS:
        raise TypeRefused(tr(f'图要写明种类（kind）：{tr("、", ", ").join(CHARTS)}', f'A chart needs a kind: {", ".join(CHARTS)}'))
    out = {'kind': raw['kind'], 'group': raw.get('group') or None, 'measure': raw.get('measure') or None, 'fn': raw.get('fn') or 'count', 'bins': raw.get('bins', 10), 'top': raw.get('top') or None,
           'order': raw.get('order') or None}
    for name in ('group', 'measure'):
        if out[name] is not None and not isinstance(out[name], str):
            raise TypeRefused(tr(f'{name} 要写字段的名字', f'{name} needs a field name'))
    if raw.get('links') is not None:   # a group through a relation: what to do with the objects that have no linked object (said only when chosen)
        if raw['links'] not in LINK_CHOICES:
            raise TypeRefused(tr('“没有关联对象的”只能选 inner（不算）或 kept（算进来并单独数出）', 'Objects with no linked object can be left out (inner) or kept and counted (kept)'))
        if not (isinstance(out['group'], str) and out['group'].startswith(VIA)):
            raise TypeRefused(tr('只有按关联对象的属性分组时，才能选怎样处理没有关联对象的', 'How objects with no linked object are treated can be chosen only for a group taken through a relation'))
        out['links'] = raw['links']
    if not isinstance(out['fn'], str) or out['fn'] not in AGGREGATIONS:
        raise TypeRefused(tr(f'统计方式要是 {tr("、", ", ").join(AGGREGATIONS)} 之一', f'The statistic must be one of: {", ".join(AGGREGATIONS)}'))
    if not isinstance(out['bins'], int) or isinstance(out['bins'], bool) or not 2 <= out['bins'] <= MAX_BINS:
        raise TypeRefused(tr(f'直方图的分段数要在 2 到 {MAX_BINS} 之间', f'A histogram needs 2 to {MAX_BINS} bins'))
    if out['top'] is not None and (not isinstance(out['top'], int) or isinstance(out['top'], bool) or not 1 <= out['top'] <= MAX_GROUPS):
        raise TypeRefused(tr(f'只看前几组最少 1、最多 {MAX_GROUPS}', f'The top-groups limit is at least 1 and at most {MAX_GROUPS}'))
    if out['order'] is not None and (not isinstance(out['order'], str) or out['order'] not in ORDERS):   # a list or an object is not a key of ORDERS
        raise TypeRefused(tr(f'排序要写 {tr("、", ", ").join(f"{k}（{v}）" for k, v in ORDERS.items())}', f'The order must be one of: {", ".join(f"{k} ({v})" for k, v in ORDERS.items())}'))
    return out


def _chart_fields(table: dict, chart: dict) -> tuple[dict | None, dict | None]:
    group = measure = None
    if chart['group'] is not None:
        group = table['by_key'].get(chart['group'])
        if group is None:
            raise TypeRefused(tr(f'这个对象类型里没有“{chart["group"]}”这个字段', f'This object type has no field "{chart["group"]}"'))
    if chart['measure'] is not None:
        measure = table['by_key'].get(chart['measure'])
        if measure is None:
            raise TypeRefused(tr(f'这个对象类型里没有“{chart["measure"]}”这个字段', f'This object type has no field "{chart["measure"]}"'))
    kind = chart['kind']
    if kind in ('bar', 'pie') and group is None:
        raise TypeRefused(tr(f'{CHARTS[kind]}要选按哪一列分组', f'{CHARTS[kind]} needs a column to group by'))
    if kind in ('histogram', 'table') and (measure is None or measure['type'] not in NUMBER_TYPES or measure['code']):
        raise TypeRefused(tr(f'{CHARTS[kind]}要选一个数字列来量（代码列不算：代码的大小没有意义）', f'{CHARTS[kind]} needs a number column to measure (a code column does not count: the size of a code means nothing)'))
    if kind == 'histogram' and group is not None:
        raise TypeRefused(tr('直方图不分组', 'A histogram does not group'))
    if kind != 'table' and measure is not None:
        columns = [{'name': measure['key'], 'type': measure['type'], 'origin': f'code:{measure["key"]}' if measure['code'] else measure['key']}]
        options = aggregation_options(columns, frozenset({f'code:{measure["key"]}'} if measure['code'] else ()))
        if kind != 'histogram' and chart['fn'] not in options[measure['key']]:
            raise TypeRefused(tr(f'“{measure["name"]}”不能{AGGREGATIONS[chart["fn"]]}；可以用：{tr("、", ", ").join(AGGREGATIONS[f] for f in options[measure["key"]])}', f'"{measure["name"]}" cannot be measured with {AGGREGATIONS[chart["fn"]]}; you can use: {", ".join(AGGREGATIONS[f] for f in options[measure["key"]])}'))
    if kind != 'table' and kind != 'histogram' and measure is None and chart['fn'] != 'count':
        raise TypeRefused(tr(f'{AGGREGATIONS[chart["fn"]]}要指定哪一列', f'{AGGREGATIONS[chart["fn"]]} needs a column'))
    if kind == 'pie' and chart['fn'] not in ADDITIVE:
        raise TypeRefused(tr('饼图是份额，只能用计数或求和', 'A pie chart shows shares, so it can use only count or sum'))
    return group, measure


def _memory(pairs) -> sqlite3.Connection:
    """(group, measure) texts as a throwaway table t (g, m), for the rows a chart reads in Python."""
    mem = sqlite3.connect(':memory:')
    register(mem)
    mem.execute('CREATE TABLE t (g, m)')
    mem.executemany('INSERT INTO t VALUES (?, ?)', pairs)
    return mem


def _pairs(rows: list[dict], group: dict | None, measure: dict | None) -> list[tuple]:
    return [(_row_text(_value(r, group)) if group else None, _row_text(_value(r, measure)) if measure else None) for r in rows]


def _stored(sel: dict, group: dict | None, measure: dict | None, reached: dict | None = None, placed: bool = True) -> tuple[str, list]:
    """SQL of the rows a chart reads, as (g, m) texts in the rows' order, over the table itself: the same rows _memory would hold. With `reached` (a group through
    a relation), the rows it places (placed) or the ones it does not, grouped by the key they carry."""
    s = sel['frame']['sql']
    where, params = _condition(sel)
    m = row_text(_quote(measure['column'])) if measure else 'NULL'
    if reached is None:
        g = row_text(_quote(group['column'])) if group else 'NULL'
        return f'SELECT {g} AS g, {m} AS m FROM {s["name"]} WHERE {where} ORDER BY {s["rid"]}', params
    forms = _key_sql(reached['here'], s['columns'])
    keys = [f'k{i}' for i in range(len(reached['here']))]
    if reached['link']['column'] is not None:
        shown = row_text(_quote(reached['link']['column'])) if reached['link']['column'] in s['columns'] else 'NULL'
    else:
        shown = row_text(" || ' + ' || ".join(f"COALESCE({_quote(c)}, '')" if c in s['columns'] else "''" for c in reached['here']))
    inner = (f'SELECT {s["rid"]} AS r_, {", ".join(f"{f} AS {k}" for f, k in zip(forms or ["NULL"] * len(keys), keys))}, {m} AS m_, {shown} AS l_ '
             f'FROM {s["name"]} WHERE {where}')
    found = json.dumps([[*k, _row_text(v)] for k, v in reached["found"].items()])   # read as the group is (a cell held as bytes too); row_text below leaves it as it is
    picked = ', '.join(f"json_extract(value, '$[{i}]') AS {k}" for i, k in enumerate(keys))
    other = f"SELECT {picked}, json_extract(value, '$[{len(keys)}]') AS v, 1 AS hit FROM json_each(?)"
    on = ' AND '.join(f'o.{k} = s.{k}' for k in keys)
    if placed:
        return f'SELECT {row_text("o.v")} AS g, s.m_ AS m FROM ({inner}) AS s JOIN ({other}) AS o ON {on} ORDER BY s.r_', [*params, found]
    return f'SELECT s.l_ AS g, s.m_ AS m FROM ({inner}) AS s LEFT JOIN ({other}) AS o ON {on} WHERE o.hit IS NULL ORDER BY s.r_', [*params, found]


def _group_label(group: dict, value, confirmed_meaning: bool) -> str:
    if value is None:
        return empty_group()
    label = group['labels'].get(value) if group['code'] and confirmed_meaning else None
    return f'{value} {label}' if label else str(value)


def _group_order(group: dict, items: list[dict]) -> list[dict]:
    """Numbers, dates and codes in their own order; the rest by size, the biggest first."""
    if group['type'] in NUMBER_TYPES:
        return sorted(items, key=lambda i: (i['key'] is None, _number(i['key']) if _number(i['key']) is not None else 0, str(i['key'])))
    if group['type'] in ORDERED_TEXT or group['code']:
        return sorted(items, key=lambda i: (i['key'] is None, str(i['key'])))
    return sorted(items, key=lambda i: (-(i['value'] if isinstance(i['value'], (int, float)) else 0), i['key'] is None, str(i['key'])))


def _grouped(db, source: tuple[str, list], group, measure, fn: str, confirmed_meaning: bool) -> list[dict]:
    """Every group with its aggregation and rows, labelled, in no particular order."""
    col = {'name': 'm', 'type': measure['type']} if measure else None
    sql, params, _ = _aggregate_sql(fn, col)
    found = [{'key': k, 'value': v, 'rows': n} for k, v, n in db.execute(f'SELECT g, {sql}, COUNT(*) FROM ({source[0]}) GROUP BY g', [*params, *source[1]])]
    for item in found:
        item['label'] = _group_label(group, item['key'], confirmed_meaning)
    return found


def _size(item: dict) -> float:
    return float(item['value']) if isinstance(item['value'], (int, float)) else float('-inf')


def _arranged(group: dict, items: list[dict], chart: dict) -> tuple[list[dict], list[dict]]:
    """(the groups to draw, the groups left out). Past the cap or the top N the biggest groups are the ones kept; what is drawn then goes in the order asked for, or in
    the group's own order (numbers, dates and codes in sequence, the rest biggest first)."""
    limit = chart['top'] or MAX_GROUPS
    if len(items) > limit:
        ranked = sorted(items, key=lambda i: (-_size(i), str(i['label'])))
        kept, left = ranked[:limit], ranked[limit:]
    else:
        kept, left = items, []
    if chart['order'] in ORDERS:
        kept = sorted(kept, key=lambda i: (i['value'] is None, -_size(i) if chart['order'] == 'desc' else _size(i), str(i['label'])))
    elif chart['top']:
        kept = sorted(kept, key=lambda i: (-_size(i), str(i['label'])))
    else:
        kept = _group_order(group, kept)
    return kept, sorted(left, key=lambda i: (-_size(i), str(i['label'])))


def _named(items: list[dict], with_value: bool) -> list[dict]:
    """The groups a chart did not draw as a reader is told of them: the label, the rows and, when the chart measures something, its value (the first few)."""
    return [{'label': i['label'], 'rows': i['rows'], 'value': i['value'] if with_value else None} for i in items[:NAMED_LEFT_OUT]]


def _histogram(texts: list, bins: int) -> dict:
    numbers, missing = [], 0
    for text in texts:
        v = _number(text or '')
        if v is None or math.isnan(v) or math.isinf(v):
            missing += 1
        else:
            numbers.append(v)
    if not numbers:
        return {'bins': [], 'missing': missing, 'values': 0}
    low, high = min(numbers), max(numbers)
    if low == high:
        return {'bins': [{'from': low, 'to': high, 'count': len(numbers)}], 'missing': missing, 'values': len(numbers)}
    width = (high - low) / bins
    counts = [0] * bins
    for v in numbers:
        counts[min(int((v - low) / width), bins - 1)] += 1
    return {'bins': [{'from': round(low + i * width, 6), 'to': round(low + (i + 1) * width, 6), 'count': c} for i, c in enumerate(counts)], 'missing': missing, 'values': len(numbers)}


@_one_read
def explore_chart(conn, user: dict | None, raw_query, raw_chart, used_out: list | None = None) -> dict:
    """A chart of what a query selects. kind: number (one value: the aggregation of the measure over the rows), bar and pie (the aggregation of the measure for each
    group), histogram (a number column in equal-width bins), table (the statistics of a number column, for each group or for all). The result carries what it was
    worked out on (rows), the standing (grey and why) and, for a group, what it counted but did not draw: the groups past the cap or the top N, named with their rows
    and value, and the rows a group through a relation could not place (their key has no match on the other end), named the same way.
    The rows are grouped and aggregated in SQLite, on the table itself; a chart that reads a derived property or a filter only Python can read gets the rows it
    reads in Python and aggregates them in a throwaway table, with the same SQL."""
    query, chart = normalize_query(raw_query), normalize_chart(raw_chart)
    heavy_work.need()   # every row the query selects is grouped, and as many groups as there are come back: during a request, in a slot
    got = _select(conn, user, query)
    table, sel = got['frame'], got['sel']
    used = list(got['used'])
    reached = None
    if chart['group'] is not None and chart['group'].startswith(VIA):
        reached = _reach(conn, user, table, query, chart['group'])
        table = {**table, 'by_key': {**table['by_key'], chart['group']: reached['field']}}
        used += reached['used']
    group, measure = _chart_fields(table, chart)
    for f in (group, measure):
        if f is not None and f.get('ai_text'):
            raise TypeRefused(text_only_refusal(f['name']))
    meaning = True
    for f in (group, measure):
        if f is not None and f['derived']:
            used.append(f['element'])
    if group is not None and group['code'] and group['meaning'] and group['meaning']['element']:
        used.append(group['meaning']['element'])
        meaning = group['meaning']['state'] == 'confirmed'
    if used_out is not None:   # the definitions it stands on, for a caller that says them with their versions (api_v1); the answer is the same
        used_out.extend(used)
    kind = chart['kind']
    distorted = kind in ('table', 'histogram') or (kind in ('number', 'bar', 'pie') and chart['fn'] not in REPEAT_SAFE)   # a statistics table carries a sum; a histogram counts the copies
    unmeasured = not_measured(conn, table['dataset']['id']) if distorted and measure is not None else None
    if unmeasured:   # a version whose copies were never measured: any column of it
        raise TypeRefused(not_measured_refusal(table['dataset']['name'], shown_pipeline(conn, unmeasured, user)))
    fanned, pipeline = _fan_of(conn, user, table, measure) if distorted and measure is not None else (False, None)
    if fanned:
        raise TypeRefused(fan_refusal(measure['name'], pipeline, chart['fn'] if kind in ('number', 'bar', 'pie') else 'table'))
    adds = measure is not None and measure.get('doubled_rows') and (kind == 'table' or (kind in ('number', 'bar', 'pie') and chart['fn'] in DOUBLED_FNS))   # adding up values that may share objects
    rows = None   # the rows themselves, when the chart reads what only Python can
    if sel['post'] or any(f is not None and f['derived'] for f in (group, measure)):
        rows = _fetch(conn, sel)
    total = len(rows) if rows is not None else _count(conn, sel)
    placed = unplaced = None
    if reached is not None and rows is not None:
        placed, unplaced = [], []
        for r in rows:
            link = _key(r['rec'], reached['here'])
            if link is not None and link in reached['found']:
                placed.append({**r, 'via': {chart['group']: reached['found'][link]}})
            else:
                unplaced.append({**r, 'via': {reached['link']['key']: ' + '.join('' if r['rec'].get(c) is None else str(r['rec'].get(c)) for c in reached['here'])}} if reached['link']['via'] else r)
        rows = placed
    by_group = _doubled_groups(rows, group, measure) if adds and group is not None else None   # each bar over its own rows
    doubled = doubled_over(measure['doubled_rows'], [r['rid'] for r in rows]) if adds and group is None else None   # one value over the rows charted
    out = {'query': query, 'chart': chart, 'rows': total, 'standing': None, 'group': group and group['name'], 'measure': measure and measure['name'],   # the standing: once the flag is counted (_flagged)
           'fn': chart['fn'], 'rows_limited': table['limit'] is not None, **({'pivot': _pivot_counts(conn, got)} if got['walk'] else {}),
           **({'ai_generated': ai} if (ai := [f['name'] for f in (group, measure) if f is not None and f.get('ai_generated')]) else {}),   # a category or number the model gave each row
           **({'groups_model_written': True} if group is not None and (group.get('model_written') or group.get('ai_generated')) else {})}   # each group's key is a value the model wrote (model_text.LABELS); what code counts over them is not
    if kind == 'histogram':
        if rows is not None:
            texts = [m for _, m in _pairs(rows, None, measure)]
        else:
            texts = [m for _, m in conn.execute(*_stored(sel, None, measure))]
        return {**out, 'standing': _standing(conn, used, _fan_notes(conn, table, [group, measure], user), user), **_histogram(texts, chart['bins'])}
    finish = lambda body, drawn=None: _flagged(conn, {**out, **body}, used, _fan_notes(conn, table, [group, measure], user), measure, doubled, by_group, drawn, user)
    other = None   # the rows a group through a relation does not place
    links, by_default = chart.get('links'), False
    if links is None and reached is not None:   # nothing chosen: the relation's default, when it has one
        links = next((r['link_default'] for r in _relations_of(conn, user, query['type']) if r['id'] == chart['group'].split(':', 2)[1] and r.get('link_default') and r['confirmed']), None)   # only a confirmed default: one that waits changes nothing
        by_default = links is not None
    if rows is not None:
        db, source = _memory(_pairs(rows, group, measure)), ('SELECT g, m FROM t', [])
        if unplaced is not None:
            other, left_out = _memory(_pairs(unplaced, reached['link'], measure)), ('SELECT g, m FROM t', [])
    else:
        register(conn)
        db, source = conn, _stored(sel, group, measure, reached)
        if reached is not None:
            other, left_out = conn, _stored(sel, None, measure, reached, placed=False)
    try:
        no_link = None
        if reached is not None and links is None:
            out = {**out, **_unplaced(other, left_out, reached, measure, chart)}
        elif reached is not None:   # (a default of the relation is a choice nobody made: said as coming from the relation)   # the choice was made: the objects with no linked object are left out (inner) or are a group of their own (kept), counted either way
            no_link = _no_link(other, left_out, measure, chart)
            n = no_link['rows'] if no_link else 0
            out = {**out, 'rows': total - n if links == 'inner' else total, 'links': {'mode': links, 'kept_without_link': n if links == 'kept' else 0, 'left_out': n if links == 'inner' else 0, 'through': reached['other_name'], **({'from': 'relation'} if by_default else {})}}
            if links == 'kept' and kind == 'number':   # one value over every object
                if db is not conn:
                    db.close()
                if rows is not None:
                    db, source = _memory(_pairs([*placed, *unplaced], None, measure)), ('SELECT g, m FROM t', [])
                else:
                    db, source = conn, _stored(sel, None, measure)
        if kind == 'number':
            sql, params, _ = _aggregate_sql(chart['fn'], {'name': 'm', 'type': measure['type']} if measure else None)
            value = db.execute(f'SELECT {sql} FROM ({source[0]})', [*params, *source[1]]).fetchone()[0]
            return finish({'value': value})
        if kind == 'table':
            col = {'name': 'm', 'type': measure['type']}
            aggs = [_aggregate_sql(fn, col) for fn in STAT_COLUMNS]
            parts = ', '.join(a[0] for a in aggs)
            params = [p for a in aggs for p in a[1]]
            found = [{'key': r[0], 'rows': r[1], 'values': list(r[2:]), 'value': r[1]} for r in db.execute(f'SELECT g, COUNT(*), {parts} FROM ({source[0]}) GROUP BY g', [*params, *source[1]])]
            for item in found:
                item['label'] = _group_label(group, item['key'], meaning) if group else tr('全部', 'All')
            if links == 'kept' and no_link:
                stat = other.execute(f'SELECT COUNT(*), {parts} FROM ({left_out[0]})', [*params, *left_out[1]]).fetchone()
                found.append({'key': None, 'rows': stat[0], 'values': list(stat[1:]), 'value': stat[0], 'label': no_link['label'], 'no_link': True})
            shown, left = _arranged(group, found, chart) if group else (found, [])
            for item in shown:
                item.pop('value', None)
            return finish({'columns': [{'fn': fn, 'name': name} for fn, name in STAT_COLUMNS.items()], 'table': shown, 'groups_hidden': len(left), 'rows_hidden': sum(i['rows'] for i in left),
                           'hidden_groups': _named(left, False)}, shown)
        found = _grouped(db, source, group, measure, chart['fn'], meaning)
        if links == 'kept' and no_link:
            found.append(no_link)
        items, left = _arranged(group, found, chart)
        if kind == 'pie' and any(isinstance(i['value'], (int, float)) and i['value'] < 0 for i in items):
            raise TypeRefused(tr('这一列有负数，不能画成饼图（份额不能是负的）', 'This column has negative numbers and cannot be drawn as a pie chart (a share cannot be negative)'))
        return finish({'groups': items, 'groups_hidden': len(left), 'rows_hidden': sum(i['rows'] for i in left), 'hidden_groups': _named(left, measure is not None)}, items)
    finally:
        for made in {db, other} - {conn, None}:
            made.close()


def _no_link(db, source: tuple[str, list], measure: dict | None, chart: dict) -> dict | None:
    """The objects a group through a relation could not place, as one group (rows, and the aggregation over them), or None when every object was placed."""
    sql, params, _ = _aggregate_sql(chart['fn'], {'name': 'm', 'type': measure['type']} if measure else None)
    value, rows = db.execute(f'SELECT {sql}, COUNT(*) FROM ({source[0]})', [*params, *source[1]]).fetchone()
    return {'key': None, 'value': value, 'rows': rows, 'label': tr('（没有关联对象）', '(no linked object)'), 'no_link': True} if rows else None


# --- a group reached through a relation --------------------------------------------------------------------------------------------------------------------

def _many_end(rel: dict) -> bool:
    """Whether the type this relation is seen from is on its many end, so each of its rows reaches at most one row on the other."""
    return rel['cardinality'] != 'many_to_many' and (rel['cardinality'] == 'one_to_one' or (rel['cardinality'] == 'many_to_one') == (rel['side'] == 'from'))


def reach_options(conn, user: dict | None, english: str) -> list[dict]:
    """The properties a group can be taken from through a confirmed relation whose one end is the other type: [{'key': 'via:<relation>:<column>', 'name': '客户的客户名称',
    'relation', 'relation_name', 'other', 'column'}]."""
    out = []
    for rel in _relations_of(conn, user, english):
        if not (rel['confirmed'] and _many_end(rel)):
            continue
        other = _content(element_row(conn, type_id(rel['other'])))
        link = as_list(_content(element_row(conn, relation_id(rel['id'])))[f'{"to" if rel["side"] == "from" else "from"}_column'])
        kept = hidden_columns(conn, type_id(rel['other']), user)
        out += [{'key': f'{VIA}{rel["id"]}:{p["column"]}', 'name': tr(f'{rel["other_name"]}的{p["name"]}', f'{rel["other_name"]}: {p["name"]}'), 'relation': rel['id'], 'relation_name': rel['name'], 'other': rel['other'], 'column': p['column'],
                 **({'link_default': rel['link_default']} if rel.get('link_default') else {})}
                for p in other['properties'] if p['column'] not in link and p['column'] not in kept]
    return out


def _reach(conn, user: dict | None, table: dict, query: dict, key: str) -> dict:
    """A group through a relation: {'field', 'found' ({the key of a row on the other end, as it is matched: the value of the column the group reads}, read over
    the rows of the other type this person may read, the first row of a key), 'here' (the columns of this type that carry the key), 'link' (a field that reads
    the key, for the rows it does not place), 'other_name', 'used'}."""
    _, relation, column = key.split(':', 2) if key.count(':') >= 2 else (None, None, None)
    rel = next((r for r in _relations_of(conn, user, query['type']) if r['id'] == relation and _many_end(r)), None)
    if rel is None:
        raise TypeRefused(tr(f'这个关系不是从“{table["content"]["name"]}”连到一个对象的（多对一）：{relation}', f'This relation does not connect "{table["content"]["name"]}" to a single object (many to one): {relation}'))
    rc = _content(element_row(conn, relation_id(relation)))
    other_side = 'to' if rel['side'] == 'from' else 'from'
    other = _frame(conn, user, rel['other'])
    base = other['by_key'].get(column)
    if base is None or base['derived']:
        raise TypeRefused(tr(f'“{rel["other_name"]}”里没有“{column}”这个字段', f'"{rel["other_name"]}" has no field "{column}"'))
    here, there = as_list(rc[f'{rel["side"]}_column']), as_list(rc[f'{other_side}_column'])
    found: dict = {}
    for r in _fetch(conn, _picking(other), columns=[*there, base['column']]):
        link = _key(r['rec'], there)
        if link is not None:
            found.setdefault(link, _value(r, base))   # a key that repeats on the one end keeps its first row: a confirmed relation has none
    field = {**base, 'key': key, 'name': tr(f'{rel["other_name"]}的{base["name"]}', f'{rel["other_name"]}: {base["name"]}'), 'via': True, 'is_key': False}
    if len(here) == 1:   # the rows it could not place are named by the key they carry: one column as itself
        shown = {'key': here[0], 'column': here[0], 'derived': False, 'via': False}
    else:   # several: the columns together (site + slot), as the relation reads them
        shown = {'key': ' + '.join(here), 'column': None, 'derived': False, 'via': True}
    return {'field': field, 'found': found, 'here': here, 'link': shown, 'other_name': rel['other_name'], 'used': [relation_id(relation), other['row']['element_id']]}


def _unplaced(db, source: tuple[str, list], reached: dict, measure: dict | None, chart: dict) -> dict:
    """The rows a group through a relation could not place, by the key they carry: {'unplaced': [{'label', 'rows', 'value'}], 'unplaced_groups', 'unplaced_rows'}."""
    rows = db.execute(f'SELECT COUNT(*) FROM ({source[0]})', source[1]).fetchone()[0]
    if not rows:
        return {'unplaced': [], 'unplaced_groups': 0, 'unplaced_rows': 0}
    items = sorted(_grouped(db, source, {'labels': {}, 'code': False}, measure, chart['fn'] if chart['kind'] in ('bar', 'pie') else 'count', True), key=lambda i: (-i['rows'], str(i['label'])))
    with_value = measure is not None and chart['kind'] in ('bar', 'pie')
    return {'unplaced': _named(items, with_value), 'unplaced_groups': len(items), 'unplaced_rows': rows, 'unplaced_through': reached['other_name']}


# --- one object ------------------------------------------------------------------------------------------------------------------------------------------

@_one_read
def explore_object(conn, user: dict | None, english: str, n) -> dict:
    """One object: its fields (as the objects tab shows a row), and for each relation of its type the objects related to it (how many, the first few) with the query
    that opens the whole set in the explorer. A type or a relation this person may not see is not listed; the counts are of the rows they may read."""
    table = _frame(conn, user, english)
    sel = _picking(table)
    _keep_rows(sel, _rows_at(conn, table, 'n', [int(n)]) if isinstance(n, int) and n > 0 else [])
    found = next(iter(_fetch(conn, sel)), None)
    if found is None:
        raise TypeRefused(tr('没有这个对象', 'There is no such object'), 404)
    key, text = _object_key(table, found)
    related = []
    for rel in _relations_of(conn, user, english):
        try:
            query = {'type': rel['other'], 'view': None, 'filters': [], 'rows': None,
                     'pivot': {'relation': rel['id'], 'side': rel['side'], 'source': {'type': english, 'view': None, 'filters': [], 'rows': [n], 'pivot': None}}}
            got = _select(conn, user, query)
            count = _count(conn, got['sel'])
            first = _fetch(conn, got['sel'], 0, RELATED_SHOWN)
        except TypeRefused:   # the other type's data is gone or unreadable now: the page does not list a count it cannot stand behind
            continue
        other = got['frame']
        related.append({**rel, 'count': count, 'objects': [{'n': r['n'], 'text': _object_key(other, r)[1], 'name': _name_of(other, r)} for r in first], 'query': query,
                        'rows_limited': other['limit'] is not None})
    return {'type': _type_line(conn, user, table['row']), 'n': n, 'key': key, 'text': text, 'columns': _columns(table), 'row': _display(table, found), 'enums': _enums(table),
            'dataset': table['dataset']['name'], 'dataset_version': table['dataset']['version'], 'related': related, 'standing': _standing(conn, [table['row']['element_id']], (), user)}


# --- /api/v1: a page after a row number, and what an answer stood on -------------------------------------------------------------------------------------
#
# api_v1 holds no SQL and reads no row: it asks these, inside one read transaction (one_read), so the rows, the total, the standing, the versions and the pins
# of a page are of one moment of the file.

@contextlib.contextmanager
def one_read(conn):
    """The reads inside as one read transaction, as _one_read gives a single question; inside a caller's transaction, that one."""
    if conn.in_transaction:
        yield
        return
    conn.execute('BEGIN')
    try:
        yield
    finally:
        if conn.in_transaction:
            conn.execute('COMMIT')


def hop(conn, user: dict | None, relation, source_type: str, side: str | None, target: str | None) -> tuple[str, str]:
    """(which end of the relation the source set is on, the type at the other end) for one hop from a set of `source_type`. The end is worked out when the
    relation joins two types and must be given when it joins a type to itself. A relation this person may not see answers what was given (the explorer then
    refuses it with its own words, as one that is not there)."""
    row = element_row(conn, relation_id(relation)) if isinstance(relation, str) and relation else None
    if row is None or not _relation_visible(conn, row, user):
        return side or 'from', target or source_type
    rc = _content(row)
    if rc['from'] == rc['to'] and side is None:
        raise TypeRefused(tr(f'关系“{rc["name"]}”连着同一个对象类型的两端：要写明起点在哪一端（side：from 或 to）',
                             f'The relation "{rc["name"]}" joins a type to itself: say which end the set starts from (side: from or to)'))
    if side is None:
        side = 'to' if rc['to'] == source_type and rc['from'] != source_type else 'from'
    return side, target or rc['to' if side == 'from' else 'from']


def _datasets_derived_read(conn, elements) -> list[str]:
    """The names of the datasets the derived properties among `elements` read, and those of the derived properties they read in turn (element_dep, which
    a derived property's definition writes: every type's dataset on its path and every link table)."""
    todo = [e for e in dict.fromkeys(elements) if isinstance(e, str) and e.startswith('derived:')]
    seen, names = set(todo), []
    while todo:
        for (depends,) in conn.execute('SELECT depends_on FROM element_dep WHERE element_id = ? ORDER BY depends_on', (todo.pop(),)).fetchall():
            if depends.startswith('dataset:'):
                names.append(depends[len('dataset:'):])
            elif depends.startswith('derived:') and depends not in seen:
                seen.add(depends)
                todo.append(depends)
    return list(dict.fromkeys(names))


def provenance(conn, user: dict | None, used: list[str], read: tuple = ()) -> dict:
    """What an answer stood on, read in the caller's transaction: {'confirmed', 'why', 'definitions' (each definition it stands on, as caliber says it to this
    reader, with its version), 'datasets' ({name: version} of every dataset read: each type's, a link table's), 'pins' (a SHA-256 of the definitions' ids,
    versions and states, the dataset versions read, the derived properties `read` beside them, and, for each type, the row rule and the columns kept from this
    reader: what a page token is held to)}."""
    lines = lines_of(conn, used, user)
    definitions, pinned = [], []
    for line in lines:
        row = element_row(conn, line['id'])
        definitions.append({'id': line['id'], 'kind': line['kind'], 'name': line['name'], 'state': line['state'], 'version': row['version'] if row else None,
                            'confirmed_by': line['by'], 'confirmed_on': line['on'], **({'self_confirmed': True} if line.get('self_confirmed') else {}), 'reason': line['reason']})
        pinned.append([line['id'], row['version'] if row else None, line['state']])
    for element in dict.fromkeys(read):
        row = element_row(conn, element)
        pinned.append([element, row['version'] if row else None, row['state'] if row else None])
    datasets, versions, readers = {}, {}, []
    for element in dict.fromkeys(used):
        row = element_row(conn, element)
        if row is None or not row['content_json']:
            continue
        content = _content(row)
        named = []
        if element.startswith(type_id('')):
            named.append(content['dataset'])
            readers.append([element, restriction(conn, element, user), sorted(hidden_columns(conn, element, user))])
        elif element.startswith(RELATION_PREFIX) and content.get('link'):
            named.append(content['link']['dataset'])
        for name in named:
            dataset = current_dataset(conn, name)
            if dataset is not None:
                datasets[name], versions[name] = dataset['version'], dataset['id']
    for name in _datasets_derived_read(conn, [*used, *read]):   # the other data a derived property reads (a count over another type's rows, a link table)
        dataset = current_dataset(conn, name)
        if dataset is not None and name not in datasets:
            datasets[name], versions[name] = dataset['version'], dataset['id']
    pins = hashlib.sha256(json.dumps([pinned, sorted(versions.items()), readers], ensure_ascii=False, sort_keys=True, default=str).encode('utf-8')).hexdigest()
    return {'confirmed': all(l['confirmed'] for l in lines), 'why': root_reason(conn, lines, user), 'definitions': definitions, 'datasets': datasets, 'pins': pins}


@_one_read
def page_after(conn, user: dict | None, query: dict, after: int | None, size: int, count: bool = True, check=None, confirmed_columns_only: bool = False) -> dict:
    """One page of the rows a normalised query picks, after the row numbered `after` (None: from the first), in row-number order: a seek, not an OFFSET, and
    no place numbering, so a page costs the same wherever it lies. {'columns', 'rows' (as the explorer table shows them), 'last' (the row number to go on
    after) or None at the end, 'total' (when `count`), 'rows_limited', and what provenance gives}. `check(provenance)` runs before any row is read and may
    refuse; `confirmed_columns_only` leaves out the derived properties not confirmed. A selection only Python can test reads every row it picks, as select does.

    Heavy work, the explorer table's rule: a page of at most OBJECT_PAGE rows (the table's own page, which it reads with no slot) reads in the request; a larger
    page (up to the 1,000 /api/v1 allows) hands Python more rows than a page, so it takes a slot of heavy_work first (need: 503 busy when none comes), as a
    read of every row does."""
    with searching(confirmed_columns_only):
        got = _select(conn, user, query)
    frame, sel = got['frame'], got['sel']
    fields = [f for f in frame['fields'] if not (confirmed_columns_only and f['derived'] and not f['confirmed'])]
    table = {**frame, 'fields': fields}
    said = provenance(conn, user, got['used'], [f['element'] for f in fields if f['derived']])
    if check is not None:
        check(said)
    total = _count(conn, sel) if count else None
    s = frame['sql']
    if sel['post']:
        rows = [r for r in _fetch(conn, sel) if after is None or r['rid'] > after][:size + 1]
    else:
        if size > OBJECT_PAGE:
            heavy_work.need()
        where, params = _condition(sel)
        seek = f' AND {s["rid"]} > ?'
        formulas = [d for d in frame['derived'] if 'sql' in d]   # worked out on the page's rows, under the reader's rule (column_sql), as _fetch does
        worked = ''.join(f', {column_sql(d, s["guard"])}' for d in formulas)
        got_rows = conn.execute(f'SELECT {s["rid"]}{"".join(", " + _quote(c) for c in s["columns"])}{worked} FROM {s["name"]} WHERE {where}{seek if after is not None else ""} '
                                f'ORDER BY {s["rid"]} LIMIT {int(size)}', [*params, *([after] if after is not None else [])]).fetchall()
        keys, cut = [f'derived:{d["english_name"]}' for d in formulas], 1 + len(s['columns'])
        rows = [_row(frame, rid=g[0], pos=None, n=None, rec=dict(zip(s['columns'], g[1:cut])), worked=dict(zip(keys, g[cut:]))) for g in got_rows]
        if len(rows) == size:   # whether a row follows: its row number alone, so a page hands Python no more than its own rows
            following = conn.execute(f'SELECT {s["rid"]} FROM {s["name"]} WHERE {where}{seek} ORDER BY {s["rid"]} LIMIT 1', [*params, rows[-1]['rid']]).fetchone()
            rows += [{'rid': following[0]}] if following else []
    more = len(rows) > size
    rows = rows[:size]
    return {'columns': _columns(table), 'rows': [_display(table, r) for r in rows], 'last': rows[-1]['rid'] if more else None, 'total': total,
            'rows_limited': frame['limit'] is not None, 'enums': _enums(table), **said}


@_one_read
def aggregate(conn, user: dict | None, raw_query, raw_chart, check=None, confirmed_only: bool = True) -> dict:
    """explore_chart's answer and what it stood on (provenance), read at one moment; `check(provenance)` may refuse it. A search reads only confirmed fields
    under `confirmed_only` (searching)."""
    used: list = []
    with searching(confirmed_only):
        body = explore_chart(conn, user, raw_query, raw_chart, used_out=used)
    said = provenance(conn, user, used)
    if check is not None:
        check(said)
    return {'chart': body, **said}


@_one_read
def describe(conn, user: dict | None, english: str, check=None) -> dict:
    """explore_meta's answer and what it stands on (the type), read at one moment; `check(provenance)` may refuse it."""
    meta = explore_meta(conn, user, english)
    said = provenance(conn, user, [type_id(english)])
    if check is not None:
        check(said)
    return {'meta': meta, **said}
