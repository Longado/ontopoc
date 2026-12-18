"""Views on the workspace: a named choice of the rows of one object type, kept like the type itself. A view is one element (objview:<name>) with a person's
definition, a state, a confirmation snapshot and what it reads (element_dep: the type, its dataset, and the meanings its conditions use).

A view is an object type plus conditions and/or "latest per key":
  conditions   a code column "is" or "is not" one of its meanings (订单.状态码 不是 已取消); all of them must hold
  formulas     (`derived`, only when a person writes one) a per-row formula of the same type, a derived property of kind function that gives a number or yes/no,
               compared with a number (高风险 = 1, 风险分 >= 3); the view stands on that property as on a meaning: it is confirmed only once the property is, and
               goes back for another look when the property changes
  latest       one row per key, the one with the greatest value of an ordering column (库存快照: per 产品编号 the greatest 快照月份); a row with no key stays.
               It is taken first and the conditions are applied to what it leaves, so a later version that is cancelled drops the object, an earlier one does not
               come back. Ties go to the row that comes later in the file.
Only the choice of rows is the view's: the values an answer reads are the type's own. Saving shows how many rows it keeps of how many (the evidence a
person reads); confirming is another builder, the version and the counts they saw (409 when either moved), the type and the meanings it names confirmed.
A view goes to needs_look when the type or a meaning under it does (object_types._flag follows element_dep) and when a new upload changes how many rows it
keeps or the rows there are (recheck_dependents calls view_problems). Saving with another type, conditions or latest rule puts it forward again; the
description is an edit only. The name is the id, so it is fixed from creation. Who sees a view follows its type (a viewer: confirmed ones only).

Question answering reads confirmed views through workspace_questions: named_views' per-run views are SQL over a run's stored tables and stay as they are; this
is the same idea over the workspace's elements, picked by rows in code (answer_checks.definition_check and choose_rows are the engine's, shared).
"""
from __future__ import annotations

from ontology_poc_generator.lang import TrMap, tr
from ontology_poc_generator.name_text import keeping, twin
import functools
import hashlib
import json

from ontology_poc_generator import other_names
from ontology_poc_generator.named_views import NUMERIC, orderable
from ontology_poc_generator.object_types import (
    edit_sends_back,
    keep_unsaid,
    limited_note, MAX_DESCRIPTION, MAX_NAME, TYPE_PREFIX, VIEW_PREFIX, TypeRefused, _content, _edit_names, _label, _state_view, _text, _type_row, _visible,
    dataset_columns, element_row, enum_id, log_entries, refuse_if_limited, type_id, waiting_for_viewer, was_confirmed, whole_type_row, write_confirmation, write_elements)
from ontology_poc_generator.code_meanings import code_spelling
from ontology_poc_generator.public_ontology import workspace_key
from ontology_poc_generator import reader_rows
from ontology_poc_generator.row_rules import restriction
from ontology_poc_generator.type_access import reads_hidden
from ontology_poc_generator.workspace_store import _describe, current_dataset

OPS = TrMap({'is': ('是', 'is'), 'is_not': ('不是', 'is not')})
FORMULA_OPS = {'equals': '=', 'more_than': '>', 'at_least': '>=', 'less_than': '<', 'at_most': '<='}   # a per-row formula compared with a number
FORMULA_TYPES = ('integer', 'decimal', 'boolean')
MAX_FILTERS = 5


def view_id(name: str) -> str:
    return f'{VIEW_PREFIX}{name}'


def meaning_labels(conn, english_name: str, column: str) -> dict[str, str]:
    """{code: label} of the meanings on file for this column, in whatever state; empty when none."""
    row = element_row(conn, enum_id(english_name, column))
    return {e['value']: e['label'] for e in _content(row)['values'] if e['label']} if row and row['content_json'] else {}


# --- which rows a definition keeps ---------------------------------------------------------------------------------------------------------------------

def _rank(value, numeric: bool) -> tuple:
    """A value of the ordering column as something that can be compared: blank or unreadable ranks below every value."""
    text = '' if value is None else str(value).strip()
    if numeric:
        try:
            return (1, float(text)) if text else (0, 0.0)
        except ValueError:
            return (0, 0.0)
    return (1, text) if text else (0, '')


@functools.cache
def _yes_no() -> dict[str, float]:
    """A yes/no formula's value as derived_properties.text_of keeps it, read as 1 or 0."""
    from ontology_poc_generator.derived_properties import text_of   # derived_properties reads this module: imported here, where it is used
    return {text_of(1, 'boolean'): 1.0, text_of(0, 'boolean'): 0.0, 'true': 1.0, 'false': 0.0}


def formula_number(value) -> float | None:
    """A per-row formula's value as the number a view compares: a yes/no as 1 or 0, an empty or unreadable value as None (never kept)."""
    if isinstance(value, str) and value in _yes_no():
        return _yes_no()[value]
    try:
        return float(str(value).strip()) if value is not None and str(value).strip() else None
    except ValueError:
        return None


def _formula_holds(value, op: str, bound) -> bool:
    x, b = formula_number(value), float(bound)
    return x is not None and {'equals': x == b, 'more_than': x > b, 'at_least': x >= b, 'less_than': x < b, 'at_most': x <= b}[op]


def kept_positions(records: list[dict], kinds: dict[str, str], labels: dict[str, dict[str, str]], content: dict, formulas: dict[str, str] | None = None) -> list[int]:
    """The positions (from 1) of the rows of `records` this definition keeps. kinds: {column: inferred type}, labels: {column: {code: label}} of the columns
    the conditions name. formulas: {derived property: the column of `records` that holds its value} for the per-row formulas the conditions compare."""
    positions = list(range(1, len(records) + 1))
    latest = content.get('latest')
    if latest:
        numeric = kinds[latest['order']] in NUMERIC
        best: dict[tuple, tuple] = {}
        as_key = workspace_key()
        loose = []
        for i, record in enumerate(records, 1):
            key = tuple(as_key(record.get(c)) for c in latest['key'])   # a key as every surface resolves it (D-4): case and inner spaces kept
            if not all(key):   # a row with no key names no object: it stays
                loose.append(i)
                continue
            rank = (_rank(record.get(latest['order']), numeric), i)   # the later row wins a tie
            if key not in best or rank > best[key][0]:
                best[key] = (rank, i)
        positions = sorted([p for _, p in best.values()] + loose)
    for f in content['filters']:   # a confirmed code by its spelling: A and a, 1 and 1.0 are two codes
        wanted = {code_spelling(c) for c, label in labels[f['column']].items() if label == f['label']}
        positions = [p for p in positions if (code_spelling(records[p - 1].get(f['column'])) in wanted) == (f['op'] == 'is')]
    for d in content.get('derived') or []:   # a row with no value for the formula is not kept
        column = (formulas or {})[d['property']]
        positions = [p for p in positions if _formula_holds(records[p - 1].get(column), d['op'], d['value'])]
    return positions


def _read_problems(conn, content: dict, reader: reader_rows.Reader | None = None) -> tuple[list[str], dict | None, dict, list | None]:
    """(what stops the definition being read now, in words; the current dataset; its columns; with a reader, their numbered rows). Which columns there are and
    which meanings are written are the team's; with a reader (a person a row rule limits) the type each column reads as, and the values it holds, are worked out
    over their rows, as if no other row were there: whether the latest rule's column can be put in order depends on every value it holds."""
    type_row = element_row(conn, type_id(content['type']))
    if type_row is None:
        return [tr(f'对象类型“{content["type"]}”已经不在了', f'The object type "{content["type"]}" is gone')], None, {}, None
    dataset = current_dataset(conn, _content(type_row)['dataset'])
    if dataset is None:
        return [tr(f'数据集“{_content(type_row)["dataset"]}”已经不在了', f'The dataset "{_content(type_row)["dataset"]}" is gone')], None, {}, None
    cols = dataset_columns(conn, dataset['id'])
    problems = []
    latest = content.get('latest')
    named = [*(f['column'] for f in content['filters']), *((latest['key'] + [latest['order']]) if latest else [])]
    gone = [c for c in dict.fromkeys(named) if c not in cols]
    if gone:
        return [tr(f'{dataset["name"]} 第 {dataset["version"]} 版里没有这些列了：{tr("、", ", ").join(gone)}', f'{dataset["name"]} version {dataset["version"]} no longer has these columns: {", ".join(gone)}')], dataset, cols, None
    numbered, empty = None, set()
    if reader is not None:
        numbered = reader_rows.rows(conn, dataset, reader)
        # each cell as text, as the explorer reads it (str: a cell SQLite holds as a BLOB comes back as bytes, which _describe cannot count or type)
        held = {name: [None if (v := r.get(name)) is None else v if isinstance(v, str) else str(v) for _, r in numbered] for name in cols}
        cols = {name: (lambda said: {'type': said['inferred_type'], 'counts': json.loads(said['value_counts_json']) if said['value_counts_json'] else None})(
            _describe(held[name])) for name in cols}
        empty = {name for name in cols if all(v is None or v.strip() == '' for v in held[name])}   # no value of theirs to put in order: none fails to
    for f in content['filters']:
        if f['label'] not in meaning_labels(conn, content['type'], f['column']).values():
            problems.append(tr(f'“{f["label"]}”现在不是“{f["column"]}”已写的含义', f'"{f["label"]}" is no longer one of the meanings written for "{f["column"]}"'))
    if latest and latest['order'] not in empty and not orderable(cols[latest['order']]['type']):
        problems.append(tr(f'“{latest["order"]}”现在的内容排不出先后（数字、年月、日期才可以）', f'"{latest["order"]}" now holds content that cannot be put in order (only numbers, months and dates can)'))
    return problems, dataset, cols, numbered


def _formula_values(conn, content: dict) -> tuple[dict[str, dict], list[str]]:
    """({derived property: {row number: value}} over every row, the problems) for the per-row formulas a view's conditions compare."""
    from ontology_poc_generator.derived_properties import derived_id, evaluate   # derived_properties reads this module: imported here, where it is used
    values, problems = {}, []
    for d in content.get('derived') or []:
        row = element_row(conn, derived_id(content['type'], d['property']))
        if row is None:
            problems.append(tr(f'派生属性“{d.get("name") or d["property"]}”已经不在了', f'The derived property "{d.get("name") or d["property"]}" is gone'))
            continue
        result = evaluate(conn, _content(row), None)
        if result['problems']:
            problems += result['problems']
            continue
        values[d['property']] = result['values']
    return values, problems


def view_summary(conn, content: dict, reader: reader_rows.Reader | None = None) -> dict:
    """The definition on the current data: {'problems': [...]} when it cannot be read, else {'problems': [], 'rows': kept, 'of': all, 'dataset', 'version',
    'positions'}. 'positions' are the row numbers of the rows it keeps (a row's own number, never its place: they differ once the table has a gap). With no
    reader every row is read: the definition's check on the team's data (reader_rows.everything, integrity). With a reader (a person a row rule limits) only
    their rows are, as if no other row were there: the latest rule picks the latest of each key among them, so a later row kept from them takes nothing out."""
    problems, dataset, cols, numbered = _read_problems(conn, content, reader)
    formulas, more = _formula_values(conn, content) if content.get('derived') else ({}, [])
    if problems or more:
        return {'problems': problems + more}
    numbered = reader_rows.everything(conn, dataset, 'integrity') if reader is None else numbered
    numbers = [n for n, _ in numbered]
    records = [r for _, r in numbered]
    if formulas:   # each row with the formulas' values beside its own, under names no column has (the values are by row number)
        records = [{**r, **{f'\x00{name}': values.get(n) for name, values in formulas.items()}} for n, r in numbered]
    labels = {f['column']: meaning_labels(conn, content['type'], f['column']) for f in content['filters']}
    places = kept_positions(records, {n: c['type'] for n, c in cols.items()}, labels, content, {name: f'\x00{name}' for name in formulas})   # places in `records`
    positions = [numbers[p - 1] for p in places]
    return {'problems': [], 'rows': len(positions), 'of': len(records), 'dataset': dataset['name'], 'version': dataset['version'], 'positions': positions,
            'codes': {c: cols[c]['counts'] or {} for c in dict.fromkeys(f['column'] for f in content['filters'])},
            'signature': _signature(records, places, content, _content(element_row(conn, type_id(content['type'])))['key'])}


def _signature(records: list[dict], positions: list[int], content: dict, type_key: list[str]) -> str:
    """A hash of which rows the view keeps, by the type's key (and for a latest rule, the key and the ordering value it picked on): the same count of other rows
    gives another hash."""
    latest = content.get('latest')
    columns = list(dict.fromkeys([*type_key, *((latest['key'] + [latest['order']]) if latest else [])]))
    kept = sorted(['' if records[p - 1].get(c) is None else str(records[p - 1].get(c)) for c in columns] for p in positions)
    return hashlib.sha256(json.dumps(kept, ensure_ascii=False).encode('utf-8')).hexdigest()


def _public(summary: dict) -> dict:
    return {k: v for k, v in summary.items() if k not in ('positions', 'signature', 'codes')}


def seen_of_view(summary: dict) -> dict | None:
    """What a person reads of a view, which confirming has to quote: the dataset version and how many rows it keeps of how many."""
    return None if summary['problems'] else {'dataset_version': summary['version'], 'rows': summary['rows'], 'of': summary['of']}


def _by_code(item: tuple) -> tuple:
    code = item[0]
    return (0, float(code), code) if code.replace('.', '', 1).isdigit() else (1, 0.0, code)


def in_out_text(conn, content: dict) -> str:
    """What the conditions of a view let in and keep out, spelled out from the confirmed meanings: 状态码 不是 2（已取消）：算进 0 已交付、1 生产中. The codes with a
    meaning on file that the condition does not name are the ones that come in (for "is not") or stay out (for "is"); "" when the view has no condition.
    Several "is not" conditions on one column are said together, with what all of them let in: 状态码 不是 0（新建）、4（已取消）：算进 1 已付款."""
    parts, together = [], {}
    for f in content['filters']:
        if f['op'] == 'is_not':
            together.setdefault(f['column'], []).append(f['label'])
    said_together = set()
    for f in content['filters']:
        labels = meaning_labels(conn, content['type'], f['column'])
        out = together.get(f['column'], []) if f['op'] == 'is_not' else [f['label']]
        if f['op'] == 'is_not' and len(out) > 1:
            if f['column'] in said_together:
                continue
            said_together.add(f['column'])
        named = sorted(((c, l) for c, l in labels.items() if l in out), key=_by_code)
        others = sorted(((c, l) for c, l in labels.items() if l not in out), key=_by_code)
        codes = [tr(f'{c}（{l}）', f'{c} ({l})') for c, l in named] + [tr(f'?（{l}）', f'? ({l})') for l in out if l not in labels.values()] if len(out) > 1 else []
        said = (tr(f'{f["column"]} {OPS[f["op"]]} {"、".join(codes)}', f'{f["column"]} {OPS[f["op"]]} {", ".join(codes)}') if codes else
                tr(f'{f["column"]} {OPS[f["op"]]} {tr("、", ", ").join(c for c, _ in named) or "?"}（{f["label"]}）', f'{f["column"]} {OPS[f["op"]]} {", ".join(c for c, _ in named) or "?"} ({f["label"]})'))
        rest = tr("、", ", ").join(f"{c} {l}" for c, l in others)
        parts.append(tr(f'{said}：{"算进" if f["op"] == "is_not" else "不算"} {rest}', f'{said}: {"counts" if f["op"] == "is_not" else "leaves out"} {rest}') if rest else said)
    return tr('；', '; ').join(parts)


def describe(content: dict, type_name: str | None = None) -> str:
    """The definition as a sentence: 订单里 状态码 不是 已取消 的行（先取每个 产品编号 里 快照月份 最新的一行）."""
    latest = content.get('latest')
    parts = [tr(f'{f["column"]} {OPS[f["op"]]}「{f["label"]}」', f'{f["column"]} {OPS[f["op"]]} "{f["label"]}"') for f in content['filters']]
    parts += [tr(f'{d.get("name") or d["property"]} {FORMULA_OPS[d["op"]]} {d["value"]}', f'{d.get("name") or d["property"]} {FORMULA_OPS[d["op"]]} {d["value"]}') for d in content.get('derived') or []]
    first = tr(f'每个「{"」「".join(latest["key"])}」只留「{latest["order"]}」最新的一行', f'for each "{", ".join(latest["key"])}" keep only the row with the latest "{latest["order"]}"') if latest else ''
    return tr(f'{type_name or content["type"]}里', f'{type_name or content["type"]}: ') + (f'{first}' if first else '') + (tr(f'{"，再" if first else ""}只留 {"，且 ".join(parts)} 的行', f'{", then " if first else ""}keep rows where {" and ".join(parts)}') if parts else '')


def view_problems(conn, row: dict) -> list[str]:
    """For a confirmed view, after a dataset moved: what is different now, in words (empty when it keeps the same rows of the same count as when it was confirmed)."""
    content = _content(row)
    summary = view_summary(conn, content)
    if summary['problems']:
        return summary['problems']
    was = json.loads(row['anchors_json'])
    if (summary['rows'], summary['of']) == (was['rows'], was['of']):
        if summary['signature'] == was.get('signature', summary['signature']):
            return []
        return [tr(f'{summary["dataset"]} 第 {summary["version"]} 版之后，视图留下的还是 {summary["rows"]} / {summary["of"]} 行，但已经不是确认时的那些行', f'After {summary["dataset"]} version {summary["version"]}, the view still keeps {summary["rows"]} / {summary["of"]} rows, but they are not the rows it kept when confirmed')]
    return [tr(f'{summary["dataset"]} 第 {summary["version"]} 版之后，视图留下的行变了：确认时 {was["rows"]} / {was["of"]} 行，现在 {summary["rows"]} / {summary["of"]} 行', f'After {summary["dataset"]} version {summary["version"]}, the rows the view keeps changed: when confirmed {was["rows"]} / {was["of"]}, now {summary["rows"]} / {summary["of"]}')]


# --- the definition a person writes -------------------------------------------------------------------------------------------------------------------

def check_definition(conn, payload: dict, user: dict | None, name: str | None = None) -> dict:
    """The content of a view as a person wrote it: a name, the type (which this person may see), conditions on its code columns using meanings that are
    written, and/or a latest rule on columns of its dataset that can be put in order. TypeRefused says what is wrong."""
    name = _text(payload.get('name') if name is None else name, tr('视图的名字', 'The view name'), MAX_NAME, field='name')
    description = _text(payload.get('description') or '', tr('说明', 'The description'), MAX_DESCRIPTION, required=False, prose=True, field='description')
    type_row = whole_type_row(conn, payload.get('type'), user)
    type_content = _content(type_row)
    dataset = current_dataset(conn, type_content['dataset'])
    if dataset is None:
        raise TypeRefused(tr(f'数据集“{type_content["dataset"]}”已经不在了', f'The dataset "{type_content["dataset"]}" is gone'), 409)
    cols = dataset_columns(conn, dataset['id'])
    posted = payload.get('filters') or []
    if not isinstance(posted, list) or len(posted) > MAX_FILTERS or not all(isinstance(f, dict) for f in posted):
        raise TypeRefused(tr(f'条件要写成列表，最多 {MAX_FILTERS} 个', f'Conditions must be a list of at most {MAX_FILTERS}'))
    codes = {p['column'] for p in type_content['properties'] if p['enum']}
    filters = []
    for f in posted:
        column, op, label = f.get('column'), f.get('op'), f.get('label')
        if column not in codes:
            raise TypeRefused(tr(f'“{column}”不是“{type_content["name"]}”的代码列，没有含义可以拿来筛', f'"{column}" is not a code column of "{type_content["name"]}", so there is no meaning to filter on'))
        if op not in OPS:
            raise TypeRefused(tr('条件只能是“是”或“不是”', 'A condition must be "is" or "is not"'))
        known = sorted(set(meaning_labels(conn, type_content['english_name'], column).values()))
        if label not in known:
            raise TypeRefused(tr(f'“{label}”不是“{column}”已写的含义', f'"{label}" is not one of the meanings written for "{column}"') + (tr(f'：{tr("、", ", ").join(known)}', f': {", ".join(known)}') if known else tr('，先给这一列写含义', '. Write meanings for this column first')))
        filters.append({'column': column, 'op': op, 'label': label})
    latest = payload.get('latest')
    if latest is not None:
        keys, order = latest.get('key') if isinstance(latest, dict) else None, latest.get('order') if isinstance(latest, dict) else None
        if not isinstance(keys, list) or not keys or len(set(map(str, keys))) != len(keys) or not all(isinstance(k, str) and k in cols for k in keys):
            raise TypeRefused(tr(f'“每个…只留最新”的编号要选“{type_content["dataset"]}”里的一列或几列，不重复', f'The key for "keep only the latest per…" must be one or more columns of "{type_content["dataset"]}", without repeats'))
        if order not in cols or order in keys:
            raise TypeRefused(tr('比先后的列要选数据集里的一列，不能是编号列', 'The column that orders rows must be one column of the dataset, not a key column'))
        if not orderable(cols[order]['type']):
            raise TypeRefused(tr(f'“{order}”里的内容排不出先后（数字、年月、日期才可以）', f'The content of "{order}" cannot be put in order (only numbers, months and dates can)'))
        latest = {'key': list(keys), 'order': order}
    from ontology_poc_generator import workspace_questions   # the switch for the newer shapes; it reads this module, so it is imported here
    formulas = _formula_conditions(conn, type_content, payload.get('derived'), user, len(filters)) if workspace_questions.ROW_ANSWERS else []
    if not filters and latest is None and not formulas:
        raise TypeRefused(tr('视图要写至少一个条件，或者“每个编号只留最新的一行”', 'A view needs at least one condition, or "keep only the latest row per key"'))
    also = other_names.clean(payload.get('other_names'), tr(f'视图“{name}”', f'the view "{name}"'), 'other_names')
    return other_names.put({'name': name, 'description': description, 'type': type_content['english_name'], 'filters': filters, 'latest': latest, **({'derived': formulas} if formulas else {})}, also)


def _formula_conditions(conn, type_content: dict, posted, user: dict | None, filters: int) -> list[dict]:
    """The per-row formulas a view compares, as a person wrote them: [{'property', 'name', 'op', 'value'}], each a derived property of kind function on the view's
    own type that this person may see and that gives a number or a yes/no, compared with a number. TypeRefused says what is wrong."""
    from ontology_poc_generator.derived_properties import derived_id, derived_visible   # derived_properties reads this module: imported here, where it is used
    if posted in (None, []):
        return []
    if not isinstance(posted, list) or not all(isinstance(d, dict) for d in posted) or len(posted) + filters > MAX_FILTERS:
        raise TypeRefused(tr(f'条件要写成列表，最多 {MAX_FILTERS} 个', f'Conditions must be a list of at most {MAX_FILTERS}'))
    out = []
    for d in posted:
        prop, op, value = d.get('property'), d.get('op'), d.get('value')
        row = element_row(conn, derived_id(type_content['english_name'], str(prop))) if isinstance(prop, str) else None
        if row is None or not derived_visible(conn, row, user):
            raise TypeRefused(tr(f'“{type_content["name"]}”没有派生属性“{prop}”', f'"{type_content["name"]}" has no derived property "{prop}"'))
        content = _content(row)
        if content['kind'] != 'function' or content.get('output_type') not in FORMULA_TYPES:
            raise TypeRefused(tr(f'视图只能用按每一行算的派生属性（函数），而且它算出的是数字或是否；“{content["name"]}”不是', f'A view can only use a derived property worked out on each row (a function) that gives a number or a yes/no; "{content["name"]}" is not one'))
        if op not in FORMULA_OPS:
            raise TypeRefused(tr('派生属性的条件只能是 =、>、>=、<、<=', 'A condition on a derived property can only be =, >, >=, < or <='))
        number = formula_number(value) if not isinstance(value, bool) else None
        if number is None or isinstance(value, (list, dict)):
            raise TypeRefused(tr(f'“{content["name"]}”要和一个数比（是否写 1 或 0）', f'"{content["name"]}" must be compared with a number (1 or 0 for a yes/no)'))
        out.append({'property': content['english_name'], 'name': content['name'], 'op': op, 'value': int(number) if number.is_integer() else number})
    return out


def check_names_free(conn, content: dict) -> None:
    """The name is the id, so it is unique case-insensitively among views, and it is not the name of an object type (a question names one or the other); its other
    names clash with no name in their scope or a type's (other_names.check_view)."""
    mine = view_id(content['name'])
    for element_id, in conn.execute("SELECT element_id FROM element_state WHERE element_id LIKE 'objview:%'"):
        if element_id != mine and twin(content['name'], [element_id[len(VIEW_PREFIX):]]) is not None:   # case apart, in another spelling, or reading as it (name_text.twin)
            raise TypeRefused(tr(f'已经有叫“{element_id[len(VIEW_PREFIX):]}”的视图（名字不分大小写）', f'There is already a view named "{element_id[len(VIEW_PREFIX):]}" (names ignore case)'), 409)
    for element_id, other in conn.execute("SELECT element_id, content_json FROM element_state WHERE element_id LIKE 'objtype:%'"):
        if twin(content['name'], [json.loads(other)['name'], element_id[len(TYPE_PREFIX):]]) is not None:
            raise TypeRefused(tr(f'已经有叫“{content["name"]}”的对象类型，视图换一个名字', f'There is already an object type named "{content["name"]}"; give the view another name'), 409)
    other_names.check_view(conn, content, mine, 'view')


def reset_reasons(old: dict, new: dict) -> list[str]:
    """What changed that a confirmation was about: the type, the conditions, the latest rule. The description is not on the list."""
    said = [label for key, label in (('type', tr('对象类型', 'the object type')), ('filters', tr('条件', 'the conditions')), ('latest', tr('“只留最新”的规则', 'the "keep only the latest" rule'))) if old[key] != new[key]]
    formulas = lambda c: [(d['property'], d['op'], d['value']) for d in c.get('derived') or []]
    return said + ([tr('派生属性的条件', 'the conditions on derived properties')] if formulas(old) != formulas(new) else [])


def _evidence(summary: dict) -> str:
    return f'dataset:{summary["dataset"]}@v{summary["version"]}'


def _reads(content: dict, summary: dict) -> list[str]:
    return [type_id(content['type']), f'dataset:{summary["dataset"]}', *(enum_id(content['type'], c) for c in dict.fromkeys(f['column'] for f in content['filters'])),
            *(f'derived:{content["type"]}:{d["property"]}' for d in content.get('derived') or [])]


def _anchors(summary: dict) -> dict:
    """What a confirmation was made against. `codes` are the values each code column of the conditions had then, so a value that shows up later can be asked about."""
    return {'dataset': summary['dataset'], 'version': summary['version'], 'rows': summary['rows'], 'of': summary['of'], 'signature': summary['signature'],
            'codes': {c: sorted(counts) for c, counts in summary['codes'].items()}}


def _change(content: dict, summary: dict, who: str | None) -> tuple:
    return (view_id(content['name']), 'checked', _evidence(summary), who, content, _anchors(summary), who)


def create_view(conn, payload: dict, who: str | None, user: dict | None) -> dict:
    """Put a view forward (state checked, the person its proposer): how many rows it keeps is counted on the full current data. Returns {'id', 'rows', 'of'}."""
    content = check_definition(conn, payload, user)
    if element_row(conn, view_id(content['name'])):
        raise TypeRefused(tr(f'已经有叫“{content["name"]}”的视图', f'There is already a view named "{content["name"]}"'), 409)
    check_names_free(conn, content)
    summary = view_summary(conn, content)
    if summary['problems']:
        raise TypeRefused(tr('；', '; ').join(summary['problems']), 409)
    write_elements(conn, [_change(content, summary, who)], {view_id(content['name']): _reads(content, summary)})
    limited = restriction(conn, type_id(content['type']), user) is not None   # the count is of the whole data
    return {'id': content['name'], 'rows': None if limited else summary['rows'], 'of': None if limited else summary['of'], **({'limited_note': limited_note()} if limited else {})}


def update_view(conn, payload: dict, who: str | None, user: dict | None) -> dict:
    """{id, version, ...the fields of create}: a change to the type, conditions or latest rule puts it forward again as this person's (a confirmed one that
    changes stops being confirmed); so does saving one that was sent back; the description keeps the state (on one that waits; a confirmed one is put forward again by any change of what it says, whoever makes it: object_types.edit_sends_back). 409 when the version has moved."""
    row = _view_row(conn, payload.get('id'), user)
    if payload.get('version') != row['version']:
        raise TypeRefused(tr('这个视图在你打开之后被改了，请刷新后再改', 'This view was changed after you opened it. Refresh and edit again'), 409)
    old = _content(row)
    with keeping(old):   # a name or text it already holds is not refused again by a newer rule
        content = check_definition(conn, keep_unsaid(payload, old), user, old['name'])
    if 'other_names' not in payload:   # an edit that does not say them keeps the other names on file
        content = other_names.put(content, other_names.of(old))
    others = other_names.of(old) != other_names.of(content)
    if others:
        other_names.check_view(conn, content, row['element_id'], 'view')
    reset = reset_reasons(old, content) or edit_sends_back(row, user, old['description'] != content['description'], others)
    if reset or row['state'] in ('proposed', 'rejected'):
        summary = view_summary(conn, content)
        if summary['problems']:
            raise TypeRefused(tr('；', '; ').join(summary['problems']), 409)
        write_elements(conn, [_change(content, summary, who)], {row['element_id']: _reads(content, summary)}, {row['element_id']: row['version']},
                       _flag_measures(row['element_id'], content['name']) if row['state'] == 'confirmed' else None)
    elif old['description'] != content['description'] or others:
        _edit_names(conn, row, content, who)
    return {'id': old['name'], 'state': element_row(conn, row['element_id'])['state'], 'reset': reset}


def _flag_measures(element_id: str, name: str):
    """The write's after-step for a confirmed view put forward again: the confirmed measures over it (measures) go to needs another look. Only those: what
    else reads a view is as it was."""
    def after(conn):
        from ontology_poc_generator.object_types import _flag
        for (reader,) in conn.execute("SELECT element_id FROM element_dep WHERE depends_on = ? AND substr(element_id, 1, 8) = 'measure:'", (element_id,)).fetchall():
            _flag(conn, reader, tr(f'它用的“{name}”视图改了，要重新确认', f'The view "{name}" it uses changed and needs confirming again'), None, [], 'definition', 'parent')
    return after


def confirm_view(conn, payload: dict, who: str | None, user: dict | None) -> dict:
    """{id, version, seen}: confirm what the person looked at. `seen` is {dataset_version, rows, of} of the detail they read; the count is made again on the
    data as it is and the confirmation is refused (409) when it is not that. The type and the meanings the conditions use must be confirmed. Another
    builder (SelfConfirmation otherwise)."""
    row = _view_row(conn, payload.get('id'), user)
    refuse_if_limited(conn, row, user)
    if payload.get('version') != row['version']:
        raise TypeRefused(tr('确认要带上你看到的那一版；它在你看过之后被改了，请刷新后重新看一遍', 'Confirming needs the version you saw; it was changed after you looked, so refresh and look again'), 409)
    if row['state'] == 'confirmed':
        raise TypeRefused(tr('已经确认过了', 'Already confirmed'), 409)
    if row['state'] == 'rejected':
        raise TypeRefused(tr('已经被退回了：要先按退回的理由改，再重新提出', 'It was sent back: change it as the reason says, then put it forward again'), 409)
    if not isinstance(payload.get('seen'), dict):
        raise TypeRefused(tr('确认要带上你看到的数据版本和行数（seen）', 'Confirming needs the data version and row count you saw (seen)'))
    content = _content(row)
    waiting = waiting_on(conn, content)
    if waiting:
        raise TypeRefused(tr(f'视图用到的{tr("、", ", ").join("“" + w["name"] + "”" for w in waiting)}还没有确认，要先确认它们', f'The view uses {", ".join(w["name"] for w in waiting)}, which are not confirmed yet. Confirm them first'), 409)
    summary = view_summary(conn, content)
    if summary['problems']:
        raise TypeRefused(tr(f'按现在的数据过不了检查，不能确认：{tr("；", "; ").join(summary["problems"])}', f'It fails the checks on the current data and cannot be confirmed: {"; ".join(summary["problems"])}'), 409)
    if payload['seen'] != seen_of_view(summary):
        raise TypeRefused(tr(f'数据在你看过之后变了：{summary["dataset"]} 现在是第 {summary["version"]} 版，视图留下 {summary["rows"]} / {summary["of"]} 行，和你看到的不一样，请刷新后重新看一遍', f'The data changed after you looked: {summary["dataset"]} is now version {summary["version"]} and the view keeps {summary["rows"]} / {summary["of"]} rows, not what you saw. Refresh and look again'), 409)
    open_ = open_new_values(conn, row, summary)
    choices = _choices(payload.get('new_values'), open_) if open_ else {}
    out = [o for o in open_ if choices[(o['column'], o['value'])] == 'out']
    if out:   # the definition changes, so it is not what the other builder looked at either: it goes to them
        return _keep_out(conn, row, content, out, who)
    write_confirmation(conn, row['element_id'], content, _evidence(summary), who, _anchors(summary), {summary['dataset']: summary['version']}, row['version'], _reads(content, summary),
                       snapshot={'new_values': [{**o, 'choice': 'in'} for o in open_]} if open_ else None)
    return {'state': 'confirmed'}


# --- what the pages read ------------------------------------------------------------------------------------------------------------------------------

def _view_row(conn, name, user: dict | None) -> dict:
    row = element_row(conn, view_id(str(name)))
    if row is None or not view_visible(conn, row, user):
        raise TypeRefused(tr('没有这个视图', 'There is no such view'), 404)
    return row


def view_visible(conn, row: dict, user: dict | None) -> bool:
    """A view is seen by those who may see its type; a viewer also needs it confirmed (and so the type)."""
    if user is not None and user['role'] == 'viewer' and row['state'] != 'confirmed':
        return False
    type_row = element_row(conn, type_id(_content(row)['type']))
    return type_row is not None and _visible(conn, type_row, user) and not reads_hidden(conn, row['element_id'], user, _content(row))


def view_waiting_for_viewer(conn, row: dict | None, user: dict | None) -> bool:
    """A view a viewer would read if it were confirmed, that was confirmed once and now waits for a confirmer (changed and put forward again, or sent for another
    look by the data): like a type that waits (object_types.waiting_for_viewer), they are told its name and who it waits for, nothing of what changed or why.
    One nobody ever confirmed, or one sent back, is not this."""
    if row is None or user is None or user['role'] != 'viewer' or row['state'] not in ('proposed', 'checked', 'needs_look') or not was_confirmed(conn, row['element_id']):
        return False
    content = _content(row)
    type_row = element_row(conn, type_id(content['type']))
    return type_row is not None and (_visible(conn, type_row, user) or waiting_for_viewer(conn, type_row, user)) and not reads_hidden(conn, row['element_id'], user, content)


def waiting_on(conn, content: dict) -> list[dict]:
    """What a view stands on that is not confirmed: its type, and the meanings its conditions use, as [{'id', 'name', 'state'}]."""
    out = []
    type_row = element_row(conn, type_id(content['type']))
    if type_row and type_row['state'] != 'confirmed':
        out.append({'id': content['type'], 'name': _content(type_row)['name'], 'state': type_row['state']})
    for column in dict.fromkeys(f['column'] for f in content['filters']):
        meaning = element_row(conn, enum_id(content['type'], column))
        if meaning is None or meaning['state'] != 'confirmed':
            out.append({'id': f'{content["type"]}:{column}', 'name': f'{_content(type_row)["name"] if type_row else content["type"]}.{column}', 'state': meaning['state'] if meaning else None})
    for d in content.get('derived') or []:
        formula = element_row(conn, f'derived:{content["type"]}:{d["property"]}')
        if formula is None or formula['state'] != 'confirmed':
            out.append({'id': f'derived:{content["type"]}:{d["property"]}', 'name': f'{_content(type_row)["name"] if type_row else content["type"]}.{d.get("name") or d["property"]}', 'state': formula['state'] if formula else None})
    return out


def open_new_values(conn, row: dict, summary: dict) -> list[dict]:
    """The values a code column of an "is not" condition has now that it did not have when the view was confirmed, and that the condition does not already keep out
    (by the meaning written for them): [{'column', 'value', 'label', 'rows'}]. The view lets each of them in unless someone says otherwise, so confirming asks.
    Only a view that needs another look asks; one confirmed before the codes were kept has no such question."""
    was = json.loads(row['anchors_json']).get('codes') if row['state'] == 'needs_look' and row['anchors_json'] and not summary['problems'] else None
    if was is None:
        return []
    content = _content(row)
    out = []
    for column in dict.fromkeys(f['column'] for f in content['filters'] if f['op'] == 'is_not'):
        labels = meaning_labels(conn, content['type'], column)
        kept_out = {f['label'] for f in content['filters'] if f['column'] == column and f['op'] == 'is_not'}
        for value in sorted(set(summary['codes'][column]) - set(was.get(column, [])), key=lambda v: _by_code((v,))):
            if labels.get(value) not in kept_out:
                out.append({'column': column, 'value': value, 'label': labels.get(value, ''), 'rows': summary['codes'][column][value]})
    return out



def new_value_reason(conn, row: dict) -> str | None:
    """Why a view waits on values its condition columns have now that they did not have when it was confirmed, written from the meanings on file now: each new
    value with its meaning once someone wrote one, whether the condition as written lets it in, and whether a meaning is still to be written; the meanings'
    own needs-a-look only while they are not confirmed again. None when no condition column has a new value (or the view was confirmed before codes were kept)."""
    was = json.loads(row['anchors_json']).get('codes') if row['anchors_json'] else None
    if was is None:
        return None
    content = _content(row)
    summary = view_summary(conn, content)
    if summary['problems']:
        return None
    return new_value_words(conn, content, was, summary['codes'])


def new_value_words(conn, content: dict, was: dict, codes: dict) -> str | None:
    """new_value_reason's words for conditions `content` ({'type', 'filters'}: a view, or a derived property's conditions on the type it measures), from the values
    each condition column had then (`was`: {column: [values]}) and has now (`codes`: {column: {value: rows}})."""
    said = []
    for column in dict.fromkeys(f['column'] for f in content['filters']):
        now = codes.get(column) or {}
        new = sorted(set(now) - set(was.get(column, [])), key=lambda v: _by_code((v,)))
        if not new:
            continue
        labels = meaning_labels(conn, content['type'], column)
        wanted = {f['label'] for f in content['filters'] if f['column'] == column and f['op'] == 'is'}
        kept_out = {f['label'] for f in content['filters'] if f['column'] == column and f['op'] == 'is_not'}
        comes_in = {v: (not wanted or labels.get(v) in wanted) and labels.get(v) not in kept_out for v in new}
        meanings = element_row(conn, enum_id(content['type'], column))
        state = meanings['state'] if meanings else 'confirmed'
        named = _label(conn, meanings['element_id']) if meanings else ''
        head = {'confirmed': '', 'needs_look': tr(f'它用的{named}需要再看（原因见那一组含义）。', f'It uses {named}, which needs review (see the reason on that set of meanings). '),
                'rejected': tr(f'它用的{named}被退回了，要先按退回的理由改。', f'It uses {named}, which was sent back; change it as the reason says first. ')}.get(state, tr(f'它用的{named}已经重写，在等另一位确认。', f'It uses {named}, which has been rewritten and waits for someone else to confirm. '))
        listed = tr('、', ', ').join(tr(f'{v}（{labels[v]}，{now[v]} 行）', f'{v} ({labels[v]}, {now[v]} rows)') if labels.get(v) else tr(f'{v}（{now[v]} 行）', f'{v} ({now[v]} rows)') for v in new)
        if len(set(comes_in.values())) == 1:
            default = tr(f'{"它们" if len(new) > 1 else "它"}{"会算进来" if comes_in[new[0]] else "不会算进来"}', f'{"they are" if len(new) > 1 else "it is"} {"counted" if comes_in[new[0]] else "left out"}')
        else:
            default = tr(f'{tr("、", ", ").join(v for v in new if comes_in[v])} 会算进来，{tr("、", ", ").join(v for v in new if not comes_in[v])} 不会', f'{", ".join(v for v in new if comes_in[v])} are counted and {", ".join(v for v in new if not comes_in[v])} are not')
        unnamed = [v for v in new if not labels.get(v)]
        said.append(tr(f'{head}“{column}”出现了新值 {listed}：新值 {tr("、", ", ").join(new)} 算不算进来？按现在的写法（{in_out_text(conn, content)}），{default}。', f'{head}"{column}" has new values {listed}: should the new values {", ".join(new)} be counted? As it is written now ({in_out_text(conn, content)}), {default}. ')
                    + (tr(f'请先给新值 {tr("、", ", ").join(unnamed)} 写含义，再决定', f'Write meanings for the new values {", ".join(unnamed)} first, then decide') if unnamed else ''))
    return tr('；', '; ').join(said) or None


def refresh_new_value_reasons(conn, english_name: str, column: str) -> None:
    """After the meanings of one code column were written or confirmed: the views on that type that need another look and read the column get their reason
    written again from the meanings as they are now, so none of them keeps quoting meanings from before (or asking for one that has been written). The state,
    version and log stay: only the words of the reason change."""
    for (element_id,) in conn.execute("SELECT element_id FROM element_state WHERE substr(element_id, 1, ?) = ? AND state = 'needs_look'",
                                      (len(VIEW_PREFIX), VIEW_PREFIX)).fetchall():
        row = element_row(conn, element_id)
        content = _content(row)
        if content['type'] != english_name or column not in {f['column'] for f in content['filters']} or not any(mark in (row['reason'] or '') for mark in ('出现了新值', ' has new values ')):
            continue   # a view sent back for its rows, its type or an edit keeps its own reason
        reason = new_value_reason(conn, row)
        if reason and reason != row['reason']:
            conn.execute("UPDATE element_state SET reason = ? WHERE element_id = ? AND version = ? AND state = 'needs_look'", (reason, element_id, row['version']))

def _choices(asked, open_: list[dict]) -> dict[tuple, str]:
    """{(column, value): 'in' | 'out'} from the request; 409 naming what is still unanswered."""
    picked = {(c.get('column'), c.get('value')): c.get('choice') for c in asked if isinstance(c, dict)} if isinstance(asked, list) else {}
    missing = [o for o in open_ if picked.get((o['column'], o['value'])) not in ('in', 'out')]
    if missing:
        said = tr('；', '; ').join(tr(f'“{o["column"]}”出现了新值 {o["value"]}（{o["rows"]} 行）：新值 {o["value"]} 算不算进来', f'"{o["column"]}" has a new value {o["value"]} ({o["rows"]} rows): should {o["value"]} be counted') for o in missing)
        raise TypeRefused(tr(f'{said}？先选“算进来”或“不算进来”，再确认', f'{said}? Choose "count it" or "leave it out" first, then confirm'), 409)
    return picked


def _keep_out(conn, row: dict, content: dict, out: list[dict], who: str | None) -> dict:
    """"不算进来": a condition for each of these values (by its meaning) is added, and the changed view is this person's proposal for another builder to confirm."""
    unnamed = [o['value'] for o in out if not o['label']]
    if unnamed:
        raise TypeRefused(tr(f'新值 {tr("、", ", ").join(unnamed)} 还没有写含义，没法写成条件：先给它写含义，再选“不算进来”', f'The new values {", ".join(unnamed)} have no meaning yet, so they cannot become a condition. Write their meanings first, then choose "leave it out"'), 409)
    added = list({(o['column'], o['label']): {'column': o['column'], 'op': 'is_not', 'label': o['label']} for o in out}.values())
    changed = {**content, 'filters': [*content['filters'], *added]}
    if len(changed['filters']) > MAX_FILTERS:
        raise TypeRefused(tr(f'条件最多 {MAX_FILTERS} 个，加上新值的就超了', f'At most {MAX_FILTERS} conditions, and adding the new values would go over'), 409)
    summary = view_summary(conn, changed)
    if summary['problems']:
        raise TypeRefused(tr('；', '; ').join(summary['problems']), 409)
    write_elements(conn, [_change(changed, summary, who)], {row['element_id']: _reads(changed, summary)}, {row['element_id']: row['version']})
    return {'state': 'checked', 'added': [{'column': a['column'], 'label': a['label']} for a in added]}


def view_state(conn, row: dict, user: dict | None) -> dict:
    """_state_view, and that a view whose type or meanings are not confirmed cannot be confirmed yet."""
    state = _state_view(conn, row, user)
    waiting = waiting_on(conn, _content(row))
    return {**state, 'can_confirm': state['can_confirm'] and not waiting, 'waiting_on': waiting}


def _line(conn, row: dict, user: dict | None, summary: dict, type_name: str) -> dict:
    content = _content(row)
    anchors = json.loads(row['anchors_json']) if row['anchors_json'] else None
    limited = restriction(conn, type_id(content['type']), user) is not None   # counts of the whole data are not theirs; list_views puts the counts of their rows in
    return {'id': content['name'], 'name': content['name'], **({'other_names': other_names.of(content)} if other_names.of(content) else {}), 'description': content['description'], 'type': content['type'], 'type_name': type_name,
            'filters': content['filters'], 'latest': content['latest'], **({'derived': content['derived']} if content.get('derived') else {}), 'says': describe(content, type_name), 'caliber': in_out_text(conn, content), 'problems': summary['problems'],
            'rows': None if limited else summary.get('rows'), 'of': None if limited else summary.get('of'), 'dataset': summary.get('dataset'), 'dataset_version': summary.get('version'),
            'seen': None if limited else seen_of_view(summary), 'anchored': None if limited else anchors, **({'limited_note': limited_note()} if limited else {}), **view_state(conn, row, user)}


def list_views(conn, english_name: str, user: dict | None) -> list[dict]:
    """The views of one type this person may see, with how many rows each keeps on the data as it is now."""
    type_row = _type_row(conn, english_name, user)
    type_name = _content(type_row)['name']
    limit = restriction(conn, type_row['element_id'], user)
    reader = reader_rows.reader_of(conn, user) if limit is not None else None   # a row rule limits the type: each view is read over this person's rows
    out = []
    for element_id, in conn.execute("SELECT element_id FROM element_state WHERE element_id LIKE 'objview:%' ORDER BY element_id").fetchall():
        row = element_row(conn, element_id)
        if _content(row)['type'] == english_name and view_visible(conn, row, user):
            summary = view_summary(conn, _content(row), reader)
            line = _line(conn, row, user, _public(summary), type_name)
            line['new_values'] = [] if limit is not None else open_new_values(conn, row, summary)   # a person a row rule limits cannot confirm, and the counts are of the whole data
            if limit is not None and not summary['problems']:   # the counts are of the rows this person may read
                line['rows'], line['of'] = summary['rows'], summary['of']
            out.append(line)
    return out


def view_form(conn, english_name: str, user: dict | None) -> dict:
    """What the form for a new view offers on this type: the code columns with the meanings written for them, and the columns of its dataset with whether
    they can be put in order."""
    type_row = whole_type_row(conn, english_name, user)
    content = _content(type_row)
    dataset = current_dataset(conn, content['dataset'])
    cols = dataset_columns(conn, dataset['id']) if dataset else {}
    from ontology_poc_generator import workspace_questions   # the switch for the newer shapes; it reads this module, so it is imported here
    return {'codes': [{'column': p['column'], 'name': p['name'], 'labels': sorted(set(meaning_labels(conn, english_name, p['column']).values()))} for p in content['properties'] if p['enum']],
            'columns': [{'name': n, 'orderable': orderable(c['type'])} for n, c in cols.items()], **({'formulas': _formula_options(conn, english_name, user)} if workspace_questions.ROW_ANSWERS else {})}


def _formula_options(conn, english_name: str, user: dict | None) -> list[dict]:
    """The per-row formulas of this type a view may compare: derived properties of kind function that give a number or a yes/no, with their state."""
    from ontology_poc_generator.derived_properties import derived_visible   # derived_properties reads this module: imported here, where it is used
    out = []
    for (element_id,) in conn.execute("SELECT element_id FROM element_state WHERE substr(element_id, 1, ?) = ? ORDER BY element_id", (len(f'derived:{english_name}:'), f'derived:{english_name}:')).fetchall():
        row = element_row(conn, element_id)
        c = _content(row)
        if c['kind'] == 'function' and c.get('output_type') in FORMULA_TYPES and derived_visible(conn, row, user):
            out.append({'property': c['english_name'], 'name': c['name'], 'type': c['output_type'], 'state': row['state']})
    return out


def view_log(conn, name: str, user: dict | None) -> list[dict]:
    return log_entries(conn, [_view_row(conn, name, user)['element_id']], user)
