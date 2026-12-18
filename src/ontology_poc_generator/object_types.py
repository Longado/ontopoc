"""Object types and the meanings of their codes, kept on the workspace: a type is built from a dataset by name, no run is involved.

Each type is one element (objtype:<English name>) and each enum column of it that someone gave meanings to is another (enum:<English name>:<column>), both
rows of element_state. The states a person sees: proposed (a model wrote it), checked (a person put it forward and the checks ran clean), confirmed (another
person looked at the evidence and said yes), needs_look (it was confirmed, and the data underneath moved). Every confirmation keeps a snapshot of the
definition, its evidence and the dataset versions it was confirmed on (table confirmation). element_dep says what an element reads: a type reads its
dataset and the meanings of its enum columns, a meaning reads its column. When a dataset gets a new current version, recheck_dependents runs the checks behind
each confirmed element that reads it again and moves the ones whose result changed to needs_look, with the reason in words, and so on to what reads them.

Who may confirm: a builder other than the one who put it forward while two-person confirmation is active (accounts.two_person). Everything here raises
TypeRefused with a plain Chinese message and the HTTP status it deserves; SelfConfirmation (from the store) is the one refusal of who.
For a state that is not confirmed, element_state.confirmed_by and confirmed_at mean who wrote it last and when (as everywhere in this file's store); the
person who confirmed, and when, are read from the confirmation snapshots.
"""
from __future__ import annotations

from ontology_poc_generator.sql_names import table_row
from ontology_poc_generator.lang import TrMap, current, speaking, tr
from ontology_poc_generator.name_text import keeping
from ontology_poc_generator.name_text import AmbiguousName, refusal, refused_in_name, refused_in_prose, resolve_name, stored_form, twin, unchanged
import contextlib
import contextvars
import json
import re
import sys
import threading
import unicodedata

from ontology_poc_generator.accounts import two_person
from ontology_poc_generator.assistant_checks import drafted_mark
from ontology_poc_generator.draft_receipts import spend as spend_receipt
from ontology_poc_generator.code_meanings import check_enum, merge_enum
from ontology_poc_generator import other_names, reader_rows
from ontology_poc_generator.row_rules import keeps, restriction
from ontology_poc_generator.type_access import can_access, column_allowed, dataset_hidden, hidden_columns, hidden_values, reads_hidden, visible_to
from ontology_poc_generator import value_types
from ontology_poc_generator.value_types import SHARED_PREFIX, VALUE_TYPE_PREFIX, effective, uses_of, waiting_uses
from ontology_poc_generator.value_rules import EXAMPLES, REASON_EXAMPLES, RuleRefused, broken_text, columns_of, must_hold, note as rules_note, read_rules, run as run_rules, says as rule_says
from ontology_poc_generator.actor import actor_id_for
from ontology_poc_generator.workspace_store import (
    SelfConfirmation, barred, sample_people, fan_note, StaleElement, _canonical, _describe, _key_of, _quote, check_key, current_dataset, each_record, element_state_writes, fan_marks, log_line,
    may_confirm, model_written_columns, next_record, now_text, record_result, restore_if_back, tracked)
from ontology_poc_generator.rights import withheld

TYPE_PREFIX = 'objtype:'
ENUM_PREFIX = 'enum:'
RELATION_PREFIX = 'relation:'
VIEW_PREFIX = 'objview:'
ACTION_PREFIX = 'objaction:'
PIPELINE_PREFIX = 'pipeline:'
DERIVED_PREFIX = 'derived:'
PROFILE_PREFIX = 'agentprofile:'   # an agent profile (agent_profiles): a team's configured agent, confirmed like a definition
ENGLISH_NAME = re.compile(r'[A-Za-z][A-Za-z0-9_]{0,39}')
MAX_NAME, MAX_DESCRIPTION = 40, 200
OBJECT_PAGE = 50
TYPE_NAME = TrMap({'integer': ('整数', 'integer'), 'decimal': ('小数', 'decimal'), 'text': ('文本', 'text'), 'date': ('日期', 'date'), 'month': ('月份', 'month'), 'datetime': ('日期时间', 'date and time'), 'boolean': ('是否', 'yes/no')})
KEY_REFUSED = ('decimal', 'boolean')   # a real number or a two-valued column is not an identity
KEY_WARNED = ('date', 'datetime', 'month')
FITS = {'integer': ('integer', 'decimal', 'text'), 'decimal': ('decimal', 'text'), 'text': ('text',), 'date': ('date', 'datetime', 'text'),
        'month': ('month', 'text'), 'datetime': ('datetime', 'text'), 'boolean': ('boolean', 'text')}   # what a column of this inferred type may be declared as
CODE_TYPES = ('integer', 'text')   # a code column is one of these, never boolean
WAITING = ('proposed', 'checked')
def limited_note() -> str:
    return tr('受行规则限制，看不到全部数据的统计', 'A row rule limits you, so you cannot see statistics over all the data')


class TypeRefused(ValueError):
    """A refusal in plain Chinese. status: the HTTP status; detail: what the page needs to show it (the repeated keys)."""

    def __init__(self, message: str, status: int = 400, detail: dict | None = None):
        super().__init__(message)
        self.status, self.detail = status, detail


def type_id(english_name: str) -> str:
    return f'{TYPE_PREFIX}{english_name}'


def enum_id(english_name: str, column: str) -> str:
    return f'{ENUM_PREFIX}{english_name}:{column}'


def element_row(conn, element_id: str) -> dict | None:
    cursor = conn.execute('SELECT * FROM element_state WHERE element_id = ?', (element_id,))
    found = cursor.fetchone()
    return dict(zip([c[0] for c in cursor.description], found)) if found else None


def _content(row: dict) -> dict:
    return json.loads(row['content_json'])


def dataset_columns(conn, dataset_id: int) -> dict[str, dict]:
    return {name: {'type': kind, 'distinct': distinct, 'missing': missing, 'counts': json.loads(counts) if counts else None}
            for name, kind, distinct, missing, counts in conn.execute(
                'SELECT name, inferred_type, distinct_count, missing_count, value_counts_json FROM "column" WHERE dataset_id = ? ORDER BY position', (dataset_id,))}


def has_control(text: str, scripts: bool = True) -> bool:
    """Whether a name holds a character it may not (name_text.refused_in_name): a control character (a tab is let through), a bidi embedding, override or isolate,
    or an invisible spacer. A control character breaks the sheet title of a download and garbles its file name; a bidi override makes a name read otherwise than
    it is stored (U+202E), in the page and in the logs. What scripts and emoji need (ZWNJ, ZWJ, LRM, RLM, variation selectors, tags) passes. So a new name with one
    is refused (_text, and a dataset's name: workspace_datasets._name). A name stored before is read as it is: a download leaves the characters out of its file
    name and sheet title (workspace_datasets.plain_name)."""
    return refused_in_name(text, scripts=scripts) is not None


def control_refusal(what: str, text: str = '', prose: bool = False) -> str:
    code = (refused_in_prose if prose else refused_in_name)(text) or 'U+0000'
    return refusal(what, code, prose)


def _text(value, what: str, limit: int, required: bool = True, prose: bool = False, field: str | None = None) -> str:
    """A name (prose=False) or a description (prose=True) as kept, trimmed, on one line."""
    text = value.strip() if isinstance(value, str) else ''
    if (required and not text) or len(text) > limit or '\n' in text:
        raise TypeRefused(tr(f'{what}要写 1 到 {limit} 个字，不能换行', f'{what} must be 1 to {limit} characters, on one line') if required else tr(f'{what}最多 {limit} 个字，不能换行', f'{what} must be at most {limit} characters, on one line'))
    if (refused_in_prose if prose else refused_in_name)(text, field):   # field: where an old definition kept this text (name_text.keeping): it passes unchanged there only
        raise TypeRefused(control_refusal(what, text, prose))
    return text if prose or unchanged(text, field) else stored_form(text)   # a name is kept NFC with one space; one that is the old definition's own, as it was written


def _by_value(values) -> list[str]:
    return sorted(values, key=lambda v: (0, int(v), v) if re.fullmatch(r'-?\d{1,18}', v) else (1, 0, v))


def _set_deps(conn, element_id: str, depends_on: list[str]) -> None:
    conn.execute("DELETE FROM element_dep WHERE element_id = ? AND depends_on NOT LIKE 'enum:%'", (element_id,))   # what a type reads of its meanings is added as they are made
    conn.executemany('INSERT OR IGNORE INTO element_dep(element_id, depends_on) VALUES (?, ?)', [(element_id, d) for d in depends_on])


def _add_dep(conn, element_id: str, depends_on: str) -> None:
    conn.execute('INSERT OR IGNORE INTO element_dep(element_id, depends_on) VALUES (?, ?)', (element_id, depends_on))


def stale_note() -> str:
    return tr('它在你看过之后被改了，请刷新后重新看一遍', 'It was changed after you looked at it. Refresh and look again')


def write_elements(conn, changes: list[tuple], reads: dict[str, list[str]], versions: dict[str, int] | None = None, after=None) -> None:
    """Keep the changes all together or not at all, with what each one reads. `versions`: the version of each element the writer read; one that has moved
    since is a 409 and nothing is written. `after(conn)` runs in the same transaction once the rows and what they read are written (the elements that
    stopped being confirmed move what reads them to needs_look there, so the two are never seen apart). Who can confirm what moved is told once it is written
    (one_telling)."""
    try:
        with one_telling(conn), element_state_writes(conn, changes, versions):
            for element_id, depends_on in reads.items():
                _set_deps(conn, element_id, depends_on)
            for element_id in reads:
                if element_id.startswith(ENUM_PREFIX):
                    _add_dep(conn, type_id(element_id[len(ENUM_PREFIX):].partition(':')[0]), element_id)
            if after:
                after(conn)
    except StaleElement:
        raise TypeRefused(stale_note(), 409) from None


# --- the definition a person writes -------------------------------------------------------------------------------------------------------------

def _key_failure(conn, result: dict) -> tuple[str, dict]:
    """(what is wrong with this key, in words; the detail a page shows) for a failed key check: the repeated values, up to 20, and how many rows are empty;
    or that the version has no rows at all, so there was nothing to check."""
    if not result['rows_checked']:
        detail = {'key_check': {'status': result['status'], 'rows_checked': 0, 'violations': 0, 'null_key_rows': 0, 'repeated_values': 0, 'repeated': []}}
        return no_rows_text(result['dataset']), detail
    repeated, count = result['repeated'], result['repeated_values']
    spelled = lambda r: tr(f'，写成 {"、".join(r["spellings"])}', f', written {" and ".join(r["spellings"])}') if r.get('spellings') else ''   # 3 and 3.00: one key to every lookup
    parts = []
    if result['violations']:
        shown = tr('、', ', ').join(tr(f'{" + ".join(r["key"])}（{r["rows"]} 行{spelled(r)}）', f'{" + ".join(r["key"])} ({r["rows"]} rows{spelled(r)})') for r in repeated[:5])
        parts.append(tr(f'{count} 个值重复，多出 {result["violations"]} 行，例如 {shown}', f'{count} values are repeated, {result["violations"]} extra rows, for example {shown}'))
    if result['null_key_rows']:
        parts.append(tr(f'{result["null_key_rows"]} 行是空的', f'{result["null_key_rows"]} rows are empty'))
    detail = {'key_check': {'status': result['status'], 'rows_checked': result['rows_checked'], 'violations': result['violations'],
                            'null_key_rows': result['null_key_rows'], 'repeated_values': count, 'repeated': repeated}}
    return tr(f'查了全部 {result["rows_checked"]} 行，{tr("；", "; ").join(parts)}', f'Checked all {result["rows_checked"]} rows: {"; ".join(parts)}'), detail


def no_rows_text(dataset: str) -> str:
    return tr(f'“{dataset}”这一版一行数据都没有，查了 0 行不算通过', f'"{dataset}" has no rows in this version, and a check over 0 rows does not count as passed')


def check_key_choice(conn, dataset: dict, cols: dict, key) -> tuple[dict, list[str]]:
    """(the key check, warnings) for these columns as the key of a type on this dataset version: no decimal or yes/no column, unique and filled on every row
    (the check is recorded: it is the evidence), a date column warns. TypeRefused names the repeated keys when it fails."""
    if not isinstance(key, list) or not key or not all(isinstance(c, str) for c in key) or len(set(key)) != len(key):
        raise TypeRefused(tr('主键要选一列或几列，不能重复', 'Pick one or more columns for the key, without repeats'))
    if set(key) - set(cols):
        raise TypeRefused(tr(f'数据集里没有这些列：{tr("、", ", ").join(sorted(set(key) - set(cols)))}', f'The dataset has no such columns: {", ".join(sorted(set(key) - set(cols)))}'))
    refuse_ai_columns(conn, dataset['name'], key, tr('主键', 'a key'))
    warnings = []
    for column in key:
        kind = cols[column]['type']
        if kind in KEY_REFUSED:
            raise TypeRefused(tr(f'“{column}”是{TYPE_NAME[kind]}列，不能做主键：{"小数会因为取整或精度对不上" if kind == "decimal" else "只有两个取值，最多对应两个对象"}', f'"{column}" is a {TYPE_NAME[kind]} column and cannot be a key: {"decimals stop matching once they are rounded" if kind == "decimal" else "it has only two values, so it can name at most two objects"}'))
        if kind in KEY_WARNED:
            warnings.append(tr(f'“{column}”是日期，用日期做主键容易重复，也容易被改；确认前请再想一下', f'"{column}" is a date. A date is easily repeated and easily changed as a key, so think again before you confirm'))
    key_check = check_key(conn, dataset['id'], key)
    if key_check['status'] != 'passed':
        why, detail = _key_failure(conn, key_check)
        if not key_check['rows_checked']:
            raise TypeRefused(tr(f'主键没法检查：{why}。先上传有数据的一版', f'The key cannot be checked: {why}. Upload a version with rows first'), detail=detail)
        raise TypeRefused(tr(f'这个主键不行：{why}。请换一个主键，或先处理数据里的重复', f'This key does not work: {why}. Pick another key, or deal with the repeats in the data first'), detail=detail)
    return key_check, warnings


def _readable_dataset(conn, name, user: dict | None) -> dict | None:
    """The current version of this dataset, or None when there is none or this person may not see it (dataset_hidden: it is not found to them)."""
    return current_dataset(conn, name) if isinstance(name, str) and not dataset_hidden(conn, name, user) else None


def _type_row(conn, english_name, user: dict | None) -> dict:
    """The row of an object type this person may see; a type they may not see is not there for them (404), whatever they try to do to it."""
    row = element_row(conn, type_id(str(english_name)))
    if row is None or not _visible(conn, row, user):
        raise TypeRefused(tr('没有这个对象类型', 'There is no such object type'), 404)
    return row


def kept_columns() -> str:
    return tr('这个对象类型有属性不让你看：它的定义、含义和建在它上面的东西，要由看得到全部属性的人来写', 'This object type has properties you cannot see: its definition, its meanings and what is built on it must be written by someone who can see every property')


def whole_type_row(conn, english_name, user: dict | None) -> dict:
    """_type_row for writing a definition or opening a form on the type: refused (403) to a person kept from any of its columns, who would otherwise name,
    or be shown, a column they may not see."""
    row = _type_row(conn, english_name, user)
    if hidden_columns(conn, row['element_id'], user):
        raise TypeRefused(kept_columns(), 403)
    return row


def refuse_ai_columns(conn, dataset_name: str, columns, what: str) -> None:
    """A column an LLM step wrote cannot be a key or a confirmed code meaning until its sample review has passed and the pipeline is confirmed by a second person."""
    from ontology_poc_generator.workspace_pipelines import ai_uncleared   # the pipelines read types, so the import is made here
    held = {c: why for c, why in ai_uncleared(conn, dataset_name).items() if c in columns}
    if held:
        column, why = next(iter(held.items()))
        raise TypeRefused(tr(f'“{column}”不能当{what}：{why}', f'"{column}" cannot be {what}: {why}'), 409)


def key_preview(conn, dataset_name, key, user: dict | None = None) -> dict:
    """The wizard's check of a chosen key before anything is saved: {'rows_checked', 'warnings'}, or TypeRefused (with the repeated keys in its detail)."""
    dataset = _readable_dataset(conn, dataset_name, user)
    if dataset is None:
        raise TypeRefused(tr(f'没有叫“{dataset_name}”的数据集', f'There is no dataset named "{dataset_name}"'), 404)
    check, warnings = check_key_choice(conn, dataset, dataset_columns(conn, dataset['id']), key)
    return {'rows_checked': check['rows_checked'], 'warnings': warnings}


def _stored_column(value, cols):
    """The column of the dataset a client means by `value`: the text itself, else the one column with its key (a client may send the decomposed form of a name stored
    composed). Two columns that read like it: 409, never a pick. A text that means none is returned as it is (the caller says there is no such column)."""
    if not isinstance(value, str) or value in cols:
        return value
    try:
        found = resolve_name(value, list(cols))
    except AmbiguousName as exc:
        raise TypeRefused(tr(f'“{value}”对得上数据集里不止一列，请写出列的原名', f'"{value}" matches more than one column of the dataset; write its exact name'), 409) from None
    return found if found is not None else value


def check_definition(conn, payload: dict, english_name: str | None = None, user: dict | None = None) -> tuple[dict, dict, list[str], dict]:
    """(content, posted meanings, warnings, key_check) of a type as a person wrote it, checked against the current version of the dataset: the key is
    unique and filled on every row (the check is recorded: it is the evidence), no real-number or yes/no key, typed properties that fit their columns, code
    columns with few enough values. Raises TypeRefused."""
    english = payload.get('english_name') if english_name is None else english_name
    if not isinstance(english, str) or not ENGLISH_NAME.fullmatch(english):
        raise TypeRefused(tr('英文名只能用字母、数字和下划线，字母开头，最多 40 个字符', 'The English name may use only letters, digits and underscores, must start with a letter, and is at most 40 characters'))
    if english.casefold() == 'new':
        raise TypeRefused(tr('英文名不能叫 new：页面的“新建”用了这个地址', 'The English name cannot be "new": the New page uses that address'))
    name = _text(payload.get('name'), tr('名称', 'The name'), MAX_NAME, field='name')
    description = _text(payload.get('description') or '', tr('说明', 'The description'), MAX_DESCRIPTION, required=False, prose=True, field='description')
    also = other_names.clean(payload.get('other_names'), tr(f'对象类型“{name}”', f'the object type "{name}"'), 'other_names')
    dataset = _readable_dataset(conn, payload.get('dataset'), user)
    if dataset is None:
        raise TypeRefused(tr(f'没有叫“{payload.get("dataset")}”的数据集', f'There is no dataset named "{payload.get("dataset")}"'), 404)
    cols = dataset_columns(conn, dataset['id'])
    key = payload.get('key')
    if isinstance(key, list):
        key = [_stored_column(k, cols) for k in key]
    kept = {c for (t,) in conn.execute("SELECT element_id FROM element_state WHERE element_id LIKE 'objtype:%' AND json_extract(content_json, '$.dataset') = ?", (dataset['name'],))
            for c in column_allowed(conn, t)} if isinstance(key, list) else set()
    named = {k for k in key if isinstance(k, str)} if isinstance(key, list) else set()
    if kept & named:   # a column kept from some people binds the dataset: it cannot name the objects of another type over it
        raise TypeRefused(tr(f'“{tr("、", ", ").join(sorted(kept & named))}”在这个数据集上只给部分人看，不能当编号；先在“权限”页让所有人看它', f'"{", ".join(sorted(kept & named))}" is shown to only some people on this dataset, so it cannot be a key. Let everyone see it on the Access page first'), 409)
    key_check, warnings = check_key_choice(conn, dataset, cols, key)
    wanted = payload.get('properties') or []
    if not isinstance(wanted, list) or not all(isinstance(p, dict) for p in wanted):
        raise TypeRefused(tr('属性要写成列表', 'Properties must be a list'))
    by_column: dict[str, dict] = {}
    for p in wanted:
        p = {**p, 'column': _stored_column(p.get('column'), cols)}
        if p.get('column') not in cols:
            raise TypeRefused(tr(f'数据集里没有这一列：{p.get("column")}', f'The dataset has no column "{p.get("column")}"'))
        if p['column'] in by_column:
            raise TypeRefused(tr(f'列“{p["column"]}”写了两次', f'The column "{p["column"]}" is listed twice'))
        by_column[p['column']] = p
    for column in key:
        by_column.setdefault(column, {'column': column})
    properties, shown_names = [], []
    for column, p in by_column.items():
        col = cols[column]
        use, base = _use_given(conn, p)
        kind = p.get('type') or base or col['type']
        if base is not None and kind != base:
            raise TypeRefused(tr(f'“{column}”用的{value_types.label(use)}是{TYPE_NAME[base]}，这一列也要当{TYPE_NAME[base]}用', f'"{column}" uses {value_types.label(use)}, which is {TYPE_NAME[base]}: the column must be used as {TYPE_NAME[base]} too'))
        if kind not in FITS[col['type']]:
            raise TypeRefused(tr(f'“{column}”里是{TYPE_NAME[col["type"]]}，不能当{TYPE_NAME.get(kind, kind)}用', f'"{column}" holds {TYPE_NAME[col["type"]]} values and cannot be used as {TYPE_NAME.get(kind, kind)}'))
        enum = p.get('enum') is True
        if enum and (kind not in CODE_TYPES or not col['counts']):
            raise TypeRefused(tr(f'“{column}”不能当代码列：代码列要是整数或文本，而且取值不超过 20 个', f'"{column}" cannot be a code column: a code column must be integer or text, with at most 20 values'))
        field = f'property:{column}'
        shown = _text(p.get('name') or column, tr('属性名称', 'The property name'), MAX_NAME, field=field)
        shown_names.append((shown, unchanged(shown, field)))
        said = {'column': column, 'name': shown, 'type': kind, 'enum': enum, **(_use_key(use) if use else {})}   # the use is kept only when there is one
        properties.append(other_names.put(said, other_names.clean(p.get('other_names'), tr(f'属性“{shown}”', f'the property "{shown}"'), f'other_names:{column}')))
    for i, (shown, kept) in enumerate(shown_names):   # a name that reads like another's is a repeat; one that is the old definition's own, as written, is not asked again (field by field)
        if not kept and twin(shown, [n for j, (n, _) in enumerate(shown_names) if j != i]) is not None:
            raise TypeRefused(tr(f'属性名称“{shown}”重复了', f'The property name "{shown}" is repeated'))
    other_names.check_properties(properties)
    content = other_names.put({'name': name, 'english_name': english, 'description': description, 'dataset': dataset['name'], 'key': list(key), 'properties': properties}, also)
    posted = payload.get('enums') or {}
    if isinstance(posted, dict):
        posted = {_stored_column(c, cols): entries for c, entries in posted.items()}
    if not isinstance(posted, dict):
        raise TypeRefused(tr('含义要写成 {列名: [{value, label}]}', 'Meanings must be written as {column: [{value, label}]}'))
    for column in posted:
        if not any(p['column'] == column and p['enum'] for p in properties):
            raise TypeRefused(tr(f'“{column}”不是这个类型里的代码列，没法写含义', f'"{column}" is not a code column of this type, so it cannot have meanings'))
    from ontology_poc_generator.cited_rules import reader   # cited_rules reads this module: imported here, where it is used
    on_file = element_row(conn, type_id(english))
    try:   # value rules are part of the type: kept only when there are some, so a type without them is stored as it always was
        rules = read_rules([] if payload.get('rules') is None else payload['rules'], properties, lambda column: bool(posted.get(column)) or bool(_kept_meanings(conn, english, column)),
                           reader(conn, user, (_content(on_file).get('rules') or []) if on_file and on_file['content_json'] else []))
    except RuleRefused as exc:
        raise TypeRefused(str(exc)) from None
    if rules:
        content['rules'] = rules
    return content, posted, warnings, key_check


def _use_given(conn, prop: dict) -> tuple[str | None, str | None]:
    """(the shared definition a property as written uses, the base type of its value type), or (None, None) for one that uses none. One of `value_type` and `shared`,
    naming a definition that is there (in any state: a type waits for it to be confirmed). TypeRefused otherwise."""
    named = {k: prop.get(k) for k in value_types.USE_KEYS if prop.get(k) is not None}
    if not named:
        return None, None
    if len(named) > 1 or not all(isinstance(v, str) and ENGLISH_NAME.fullmatch(v) for v in named.values()):
        raise TypeRefused(tr(f'“{prop.get("column")}”只能用一个值类型（value_type）或一个共享属性（shared），写英文名', f'"{prop.get("column")}" uses one value type (value_type) or one shared property (shared), by its English name'))
    key, english = next(iter(named.items()))
    use = value_types.value_type_id(english) if key == 'value_type' else value_types.shared_id(english)
    held = value_types.chain(conn, use)
    if not held or held[-1][0] != use or not held[0][1]['content'].get('base'):
        raise TypeRefused(tr(f'没有{value_types.label(use)}', f'There is no {value_types.label(use)}'))
    return use, held[0][1]['content']['base']


def _use_key(use: str) -> dict:
    """{'value_type': name} or {'shared': name}: how a property keeps the shared definition it uses."""
    return {'value_type' if use.startswith(VALUE_TYPE_PREFIX) else 'shared': use.partition(':')[2]}


def _meanings(kept: list[dict], column: str, col: dict, posted) -> list[dict]:
    """The meanings after a person's entries are put over the ones on file (check_enum, merge_enum): only values the data has or that already have a
    meaning (so a stale one can be taken back); a blank label takes one back. An entry's other names are its own; an entry that gives none keeps the ones on
    file for that value. TypeRefused when an other name clashes with another meaning of the column (other_names.check_meanings)."""
    profile = {'values': [{'value': v} for v in {*(col['counts'] or {}), *(e['value'] for e in kept)}]}
    try:
        entries = check_enum(profile, posted)
    except ValueError as exc:
        raise TypeRefused(str(exc)) from None
    was = {e['value']: other_names.of(e) for e in kept}
    said = {e['value']: e.get('description', '') for e in kept}   # an entry that does not send its description keeps the one on file
    entries = [{**e, 'description': said.get(e['value'], '')} if isinstance(raw, dict) and 'description' not in raw else e for e, raw in zip(entries, posted)]
    entries = [other_names.put(e, other_names.clean(raw.get('other_names'), tr(f'含义“{e["label"]}”', f'the meaning "{e["label"]}"')) if 'other_names' in raw else was.get(e['value']))
               for e, raw in zip(entries, posted)]
    merged = merge_enum(kept, entries)
    other_names.check_meanings(merged)
    return merged


def _kept_meanings(conn, english_name: str, column: str) -> list[dict]:
    row = element_row(conn, enum_id(english_name, column))
    return _content(row)['values'] if row and row['content_json'] else []


def check_names_free(conn, content: dict, old: dict | None = None) -> None:
    """The English name is the type's id, so it is unique case-insensitively; the display name too, by its key and its skeleton (name_text), unless it is what the
    old definition (`old`, an update) holds in that field; and other names clash with no name in their scope (other_names.check_type)."""
    mine = type_id(content['english_name'])
    kept = old is not None and old.get('name') == content['name']
    for element_id, other in conn.execute("SELECT element_id, content_json FROM element_state WHERE element_id LIKE 'objtype:%'"):
        if element_id == mine:
            continue
        if element_id.casefold() == mine.casefold():
            raise TypeRefused(tr(f'英文名“{content["english_name"]}”和已有的“{element_id[len(TYPE_PREFIX):]}”只差大小写', f'The English name "{content["english_name"]}" differs from the existing "{element_id[len(TYPE_PREFIX):]}" only in case'), 409)
        if not kept and twin(content['name'], [json.loads(other)['name']]) is not None:   # the same name, case apart, in another spelling, or one that reads as it
            raise TypeRefused(tr(f'已经有叫“{content["name"]}”的对象类型', f'There is already an object type named "{content["name"]}"'), 409)
    other_names.check_type(conn, content)


def _type_change(content: dict, dataset: dict, key_check: dict, who: str | None) -> tuple:
    anchors = {'dataset': dataset['name'], 'version': dataset['version'], 'key_rows': key_check['rows_checked']}
    return (type_id(content['english_name']), 'checked', f'check_result:{key_check["id"]},dataset:{dataset["name"]}@v{dataset["version"]}', who, content, anchors, who)


def _proposed_rules(conn, content: dict, dataset: dict, user: dict | None) -> tuple[dict, list[str]]:
    """What putting a type forward answers with about its value rules, once it is written: {'rules': the rules as this person reads them, with the rows that break
    each now} and a warning for each broken one (it can be proposed; it cannot be confirmed while one is broken). Nothing for a type without rules."""
    whole = _whole_pass(conn, content, dataset)
    if whole is not None:   # kept, so what is read on every page knows how the rules stand on this version without counting them again
        keep_count(conn, type_id(content['english_name']), content, whole)
    shown = rules_readout(conn, type_id(content['english_name']), content, dataset, user, whole) if effective(conn, content).get('rules') else None
    if shown is None:
        return {}, []
    warnings = [tr(f'值规则{r["says"]}：现在有 {r["broken"]} 行不满足。可以先提出，但有规则不满足时不能确认', f'The value rule {r["says"]}: {r["broken"]} rows break it now. It can be proposed, but it cannot be confirmed while a rule is broken')
                if must_hold(r) else tr(f'值规则{r["says"]}：现在有 {r["broken"]} 行不满足。只报告，不拦着确认', f'The value rule {r["says"]}: {r["broken"]} rows break it now. It only reports and does not stop confirming')
                for r in shown if r['broken']]
    return {'rules': shown}, warnings


def _meaning_change(conn, content: dict, column: str, values: list[dict], dataset: dict, cols: dict, who: str | None, fresh: bool = False) -> tuple | None:
    """The change that puts these meanings (the whole list now) forward, or None when they are what is already on file (saving a confirmed meaning again
    unchanged does not reset it). `fresh`: what is on file belongs to another dataset and is not compared."""
    row = element_row(conn, enum_id(content['english_name'], column))
    if not values:
        raise TypeRefused(tr(f'“{column}”至少要有一个取值写了含义', f'At least one value of "{column}" needs a meaning'))
    if not fresh and row and row['state'] in (*WAITING, 'confirmed') and values == _content(row)['values']:
        return None
    meaning = {'type': content['english_name'], 'column': column, 'dataset': dataset['name'], 'values': values}
    other_names.check_across(conn, other_names.entries_of(enum_id(content['english_name'], column), meaning), {enum_id(content['english_name'], column)})
    anchors = {'dataset': dataset['name'], 'version': dataset['version'], 'counts': dict(cols[column]['counts'] or {})}
    return (enum_id(content['english_name'], column), 'checked', f'dataset:{dataset["name"]}@v{dataset["version"]}', who, meaning, anchors, who)


def create_type(conn, payload: dict, who: str | None, user: dict | None = None) -> dict:
    """Put a new object type forward (state checked, the person who wrote it its proposer), with the meanings they gave to its code columns, if any.
    Returns {'id', 'warnings'}."""
    content, posted, warnings, key_check = check_definition(conn, payload, user=user)
    if element_row(conn, type_id(content['english_name'])):
        raise TypeRefused(tr(f'已经有英文名“{content["english_name"]}”的对象类型', f'There is already an object type with the English name "{content["english_name"]}"'), 409)
    check_names_free(conn, content)
    dataset = current_dataset(conn, content['dataset'])
    cols = dataset_columns(conn, dataset['id'])
    changes, reads = [_type_change(content, dataset, key_check, who)], {type_id(content['english_name']): [f'dataset:{dataset["name"]}', *_cited(content), *uses_of(content)]}
    for column, entries in posted.items():
        values = _meanings([], column, cols[column], entries)
        if values:
            changes.append(_meaning_change(conn, content, column, values, dataset, cols, who))
            reads[changes[-1][0]] = [f'column:{dataset["name"]}.{column}']
    write_elements(conn, changes, reads)
    shown, broken = _proposed_rules(conn, content, dataset, user)
    return {'id': content['english_name'], 'warnings': [*warnings, *broken], **shown}


def reset_reasons(old: dict, new: dict) -> list[str]:
    """What changed that a confirmation was about: the key, the source dataset, a property's type or whether it is a code column. The display names and
    the description are not on the list. (The meanings of a code column are their own element and reset themselves when their values change.)"""
    reasons = []
    if old['key'] != new['key']:
        reasons.append(tr('主键', 'the key'))
    if old['dataset'] != new['dataset']:
        reasons.append(tr('来源数据集', 'the source dataset'))
    kinds = lambda c: {p['column']: (p['type'], p['enum']) for p in c['properties']}
    if kinds(old) != kinds(new):
        reasons.append(tr('属性的类型', 'a property type'))
    uses = lambda c: {p['column']: value_types.use_of(p) for p in c['properties'] if value_types.use_of(p)}
    if uses(old) != uses(new):   # a column that starts or stops using a value type or a shared property: its rules and meaning change
        reasons.append(tr('属性用的共享定义', "a property's shared definition"))
    if old.get('rules', []) != new.get('rules', []):
        reasons.append(tr('值规则', 'the value rules'))
    return reasons


def token_edit(row: dict, user: dict | None, edited: bool, others: bool = False) -> list[str]:
    """[the reason] when a confirmed definition is edited with a token: whatever the edit, it is put forward again, as a change of what it means is, and a person
    confirms it again (a token's words must not stand beside a person's confirmation). [] for a person signed in, for nothing edited, or for one not confirmed.
    `others`: what changed is only its other names."""
    if (edited or others) and row['state'] == 'confirmed' and user is not None and user.get('token_id') is not None:
        return [tr('名称或说明（用令牌改的）', 'its name or description, with a token') if edited else tr('另称（用令牌改的）', 'its other names, with a token')]
    return []


def edit_sends_back(row: dict, user: dict | None, edited: bool, others: bool = False) -> list[str]:
    """[the reason] when an edit changes what a confirmed definition says without touching what its reset list names (its name, its description, its other names, a
    property's display name): it is put forward again by the path a token's edit takes (token_edit), whoever makes it, signed in or with a token, its last confirmer
    included, so a second person confirms the new words. [] for nothing edited, or for one that is not confirmed. (Pipelines keep token_edit: their rule is their own.)"""
    if not (edited or others) or row['state'] != 'confirmed':
        return []
    if user is not None and user.get('token_id') is not None:
        return token_edit(row, user, edited, others)
    return [tr('名称或说明', 'its name or description') if edited else tr('另称', 'its other names')]


def keep_unsaid(payload: dict, old: dict) -> dict:
    """An edit that does not send the description keeps the one on file: only a value actually sent (an empty one too) is a change. Every kind's update reads its
    payload through this, so a save that leaves the field out sends nothing back and puts nobody among those who changed it."""
    return payload if 'description' in payload else {**payload, 'description': old.get('description') or ''}


def keep_other_names(payload: dict, old: dict) -> dict:
    """An edit that does not say the other names keeps the ones on file: the type's own, and each property's that it lists without them; nor the description
    (keep_unsaid), nor a property's display name for a property it lists without one."""
    out = keep_unsaid({**payload, 'other_names': payload['other_names'] if 'other_names' in payload else other_names.of(old)}, old)
    if isinstance(payload.get('properties'), list):
        was = {p['column']: other_names.of(p) for p in old.get('properties', [])}
        shown = {p['column']: p['name'] for p in old.get('properties', [])}
        out['properties'] = [{**p, 'other_names': was.get(p.get('column'), [])} if isinstance(p, dict) and 'other_names' not in p else p for p in payload['properties']]
        out['properties'] = [{**p, 'name': shown[p['column']]} if isinstance(p, dict) and 'name' not in p and isinstance(p.get('column'), str) and p['column'] in shown else p
                             for p in out['properties']]
    return out


def others_changed(old: dict, new: dict) -> bool:
    """Whether the other names changed: the definition's own, or (for a type) a property's."""
    props = lambda c: {p['column']: other_names.of(p) for p in c.get('properties', []) if other_names.of(p)}
    return other_names.of(old) != other_names.of(new) or props(old) != props(new)


def _meaning_columns(conn, english_name: str) -> list[str]:
    """The code columns of this type that have a meaning element."""
    prefix = f'{ENUM_PREFIX}{english_name}:'
    return [element_id[len(prefix):] for (element_id,) in conn.execute('SELECT element_id FROM element_state WHERE substr(element_id, 1, ?) = ?', (len(prefix), prefix))]


def _retire_meanings(conn, english_name: str, columns: list[str], who: str | None, why: str) -> None:
    """Take the meanings of these columns away (inside the caller's transaction): they were about a column that is no longer a code column, or about another
    dataset's values. The type's log says so; the confirmation snapshots they leave stay."""
    for column in columns:
        element = enum_id(english_name, column)
        conn.execute('DELETE FROM element_dep WHERE element_id = ? OR depends_on = ?', (element, element))
        conn.execute('DELETE FROM element_state WHERE element_id = ?', (element,))
    if columns:
        log_line(conn, who or tr('未署名', 'unsigned'), type_id(english_name), 'meanings_retired', after={'columns': columns, 'reason': why})


def _confirmed_meaning(conn, english_name: str, column: str) -> bool:
    row = element_row(conn, enum_id(english_name, column))
    return bool(row) and row['state'] == 'confirmed'


def _meaning_reset_flags(conn, columns: list[str], english_name: str) -> None:
    """A confirmed set of meanings was changed (inside the caller's transaction): what reads it, the type and through it the relations, is not confirmed on them any more."""
    moved: list[str] = []
    for column in columns:
        _flag_readers(conn, enum_id(english_name, column), tr(f'“{column}”的含义改了，要重新确认', f'The meanings of "{column}" changed and need confirming again'), moved)


def update_type(conn, payload: dict, who: str | None, user: dict | None = None) -> dict:
    """Save a changed definition ({id, version, ...the fields of create}). `version` is the one the person was looking at: 409 when it has moved. A change
    on the reset list (reset_reasons) makes it checked again with this person as its proposer, and so does saving a model's draft; a change to the names or
    the description, the other names or a property's display name keeps the state of one that waits and goes to the log; a confirmed one is put forward again by any change of what it says, whoever makes it (edit_sends_back). Meanings in the payload are put forward like propose_meanings does; the meanings of a column
    that is no longer a code column, or of a dataset the type no longer reads, are taken away (post them again to keep them). Everything is written in one
    transaction, with what a confirmed element that stopped being confirmed moves. Returns {'id', 'state', 'reset', 'warnings'}."""
    row = whole_type_row(conn, payload.get('id'), user)
    if payload.get('version') != row['version']:
        raise TypeRefused(tr('这个对象类型在你打开之后被改了，请刷新后再改', 'This object type was changed after you opened it. Refresh and edit again'), 409)
    old = _content(row)
    kept = {} if payload.get('rules') is not None else {'rules': old.get('rules', [])}   # a request that says nothing of the rules keeps them; [] takes them away
    with keeping(old):   # a name or text it already holds is not refused again by a newer rule
        content, posted, warnings, key_check = check_definition(conn, keep_other_names({**payload, **kept, 'english_name': old['english_name']}, old), old['english_name'], user)   # and nothing of the other names, keeps those
    check_names_free(conn, content, old)
    dataset = current_dataset(conn, content['dataset'])
    cols = dataset_columns(conn, dataset['id'])
    renamed, others = _type_words(old) != _type_words(content), others_changed(old, content)
    reset = reset_reasons(old, content) or edit_sends_back(row, user, renamed, others)
    if mark := drafted_mark(conn, payload, who, user, 'type', content, old.get('drafted'), old['english_name']):   # applied from the assistant's draft: who, when (a later ordinary edit keeps it)
        content = {**content, 'drafted': mark}
    english = old['english_name']
    existing = _meaning_columns(conn, english)
    moved_dataset = old['dataset'] != content['dataset']
    codes_now = {p['column'] for p in content['properties'] if p['enum']}
    retire = [c for c in existing if (moved_dataset or c not in codes_now) and c not in posted]
    changes, reads, was_confirmed = [], {}, []
    if reset or row['state'] in ('proposed', 'rejected'):   # a model's draft a person saves becomes theirs, checked, even with nothing changed; so does one that was sent back
        changes.append(_type_change(content, dataset, key_check, who))
        reads[type_id(english)] = [f'dataset:{dataset["name"]}', *_cited(content), *uses_of(content)]
    for column, entries in posted.items():
        fresh = moved_dataset and column in existing
        kept = [] if fresh else _kept_meanings(conn, english, column)
        change = _meaning_change(conn, content, column, _meanings(kept, column, cols[column], entries), dataset, cols, who, fresh)
        if change:
            changes.append(change)
            reads[change[0]] = [f'column:{dataset["name"]}.{column}']
            if _confirmed_meaning(conn, english, column):
                was_confirmed.append(column)
    if not changes:   # (something to retire always comes with a change on the reset list)
        if renamed or others:
            _edit_names(conn, row, content, who)
        shown, broken = _proposed_rules(conn, content, dataset, user)
        return {'id': english, 'state': row['state'], 'reset': reset, 'warnings': [*warnings, *broken], **shown}

    def after(c):
        if old.get('rules', []) != content.get('rules', []):   # a "known" note was about the rules as they were: it does not come back with them
            from ontology_poc_generator.cited_rules import drop_stale_notes   # cited_rules reads this module
            drop_stale_notes(c, english, content, who)
        if reset and row['state'] == 'confirmed':   # the type is not confirmed any more: what reads it (the relations) cannot stand on it
            _flag_readers(c, row['element_id'], tr(f'它连接的“{old["name"]}”类型改了{tr("、", ", ").join(reset)}，要重新确认', f'The type "{old["name"]}" it connects to changed ({", ".join(reset)}) and needs confirming again'), [])
        _meaning_reset_flags(c, was_confirmed, english)
        _retire_meanings(c, english, retire, who, tr('来源数据集换了' if moved_dataset else '不再是代码列', 'the source dataset changed' if moved_dataset else 'it is no longer a code column'))

    write_elements(conn, changes, reads, {row['element_id']: row['version']}, after)
    spend_receipt(conn, payload, user)
    if not reset and (renamed or others):
        _edit_names(conn, element_row(conn, row['element_id']), content, who)
    shown, broken = _proposed_rules(conn, content, dataset, user)
    return {'id': english, 'state': element_row(conn, row['element_id'])['state'], 'reset': reset, 'warnings': [*warnings, *broken], **shown}


def _cited(content: dict) -> list[str]:
    """The documents the type's value rules cite: it reads them, so sending one back, removing or replacing it moves the type (cited_rules.document_moved)."""
    from ontology_poc_generator.cited_rules import documents_of   # cited_rules reads this module
    return documents_of(content)


def _citation_problems(conn, content: dict) -> list[str]:
    """What in the citations of a type's rules holds it back from confirmation now (cited_rules.problems); nothing for a type that cites nothing."""
    if not any('cite' in r for r in content.get('rules') or []):
        return []
    from ontology_poc_generator.cited_rules import problems   # cited_rules reads this module
    return problems(conn, content)


def _type_words(content: dict) -> tuple:
    """What a type says that is not on its reset list: its name, its description and each property's display name."""
    return content['name'], content['description'], {p['column']: p['name'] for p in content['properties']}


def _edit_names(conn, row: dict, content: dict, who: str | None) -> None:
    """A change to the display name, the description or the other names (a type's own and its properties', and its properties' display names) of a definition that
    waits (one that is confirmed is put forward again instead: edit_sends_back): the state stays, the log says who, and the writer joins those who changed it since it
    was last confirmed (workspace_store.next_record); when that puts it back exactly as it was last confirmed, and an edit is what sent it back, it is confirmed
    again as it was (restore_if_back)."""
    old = _content(row)
    new = other_names.put({**old, 'name': content['name'], 'description': content['description']}, other_names.of(content))
    typed = row['element_id'].startswith(TYPE_PREFIX)   # only a type's properties are named by their column (an action's are something else)
    named = lambda c: {p['column']: other_names.of(p) for p in c.get('properties', []) if other_names.of(p)} if typed else {}
    if typed and 'properties' in content:   # a property's display name and other names, by its column; the rest of the property as it is on file
        theirs = {p['column']: p for p in content['properties']}
        new['properties'] = [other_names.put({**p, 'name': theirs[p['column']]['name'] if p['column'] in theirs else p['name']}, other_names.of(theirs[p['column']]) if p['column'] in theirs else other_names.of(p))
                             for p in old['properties']]
    said = lambda c: {**({'other_names': other_names.of(c)} if other_names.of(old) or other_names.of(new) else {}),
                      **({'property_other_names': named(c)} if named(old) != named(new) else {})}   # said only when there are some: a log line as before other names existed otherwise
    shown = lambda c: {p['column']: p['name'] for p in c['properties']} if typed else {}
    names = {'property_names': shown(new)} if shown(old) != shown(new) else {}
    text = json.dumps(new, ensure_ascii=False, sort_keys=True)
    conn.execute('BEGIN IMMEDIATE')
    try:
        held = conn.execute('SELECT * FROM element_state WHERE element_id = ?', (row['element_id'],))
        before = dict(zip([c[0] for c in held.description], held.fetchone()))
        record, was = next_record(conn, row['element_id'], before, text, before['state'], actor_id_for(who))
        conn.execute('UPDATE element_state SET content_json = ?, changed_json = ?, version = version + 1 WHERE element_id = ?', (text, record, row['element_id']))
        log_line(conn, who or tr('未署名', 'unsigned'), row['element_id'], 'edited', before={'name': old['name'], 'description': old['description'], **said(old), **({'property_names': shown(old)} if names else {})},
                 after={'name': content['name'], 'description': content['description'], **said(new), **names, 'state': row['state']})
        if was is not None:
            restore_if_back(conn, row['element_id'], was)
        conn.execute('COMMIT')
    except BaseException:
        conn.execute('ROLLBACK')
        raise


def propose_meanings(conn, payload: dict, who: str | None, user: dict | None = None) -> dict:
    """{id: the type, column, values: [{value, label, description}]}: what some values of one code column mean, put over what is on file (a blank label
    takes a value's meaning back). The meanings become the person's proposal: checked, and another builder confirms them. Meanings that were confirmed and
    are changed move the type that reads them, and the relations on it, to needs_look (in the same write). Returns {'changed': bool}."""
    row = whole_type_row(conn, payload.get('id'), user)
    if restriction(conn, row['element_id'], user) is not None:   # which values the column holds is a fact of every row: a value only hidden rows hold would be told apart from one no row holds
        raise TypeRefused(tr('你受行规则限制，看不到这一列的全部取值：含义要由能看全部行的建设者来写', 'A row rule keeps you from seeing every value of this column: a builder who reads every row writes its meanings'), 403)
    content, column = _content(row), payload.get('column')
    if not any(p['column'] == column and p['enum'] for p in content['properties']):
        raise TypeRefused(tr(f'“{column}”不是这个类型里的代码列', f'"{column}" is not a code column of this type'))
    dataset = current_dataset(conn, content['dataset'])
    cols = dataset_columns(conn, dataset['id']) if dataset else {}
    if column not in cols:
        raise TypeRefused(tr(f'数据集里已经没有“{column}”这一列', f'The dataset no longer has the column "{column}"'), 409)
    values = _meanings(_kept_meanings(conn, content['english_name'], column), column, cols[column], payload.get('values'))
    change = _meaning_change(conn, content, column, values, dataset, cols, who)
    if change is None:
        return {'changed': False}
    was = element_row(conn, change[0])
    write_elements(conn, [change], {change[0]: [f'column:{dataset["name"]}.{column}']}, {change[0]: was['version']} if was else None,
                   (lambda c: _meaning_reset_flags(c, [column], content['english_name'])) if was and was['state'] == 'confirmed' else None)
    _refresh_view_reasons(conn, content['english_name'], column)
    return {'changed': True}


def _refresh_view_reasons(conn, english_name: str, column: str) -> None:
    """The views and derived properties that wait on a new value of this column get their question written again from the meanings as they are now."""
    from ontology_poc_generator.object_views import refresh_new_value_reasons   # object_views and derived_properties read this module
    from ontology_poc_generator.derived_properties import refresh_new_value_reasons as refresh_derived
    refresh_new_value_reasons(conn, english_name, column)
    refresh_derived(conn, english_name, column)


# --- checks: now, and again when the data moves ---------------------------------------------------------------------------------------------------

def _type_problems(conn, content: dict, record: bool = True, ahead: dict | None = None, saved_only: bool = False) -> tuple[list[str], int | None, int | None]:
    """(what is wrong now, the id of the key check that ran, the id of the value rules' check) for a type, read from the current version of its dataset. Each value
    rule that some row breaks is a problem of its own, saying which rule and how many rows. `record=False`: the checks are not kept (a page asking whether it can
    be confirmed now). `ahead`: the rules already counted on this version before a write lock was taken (_rules_ahead), used only when it was counted on the same
    version, the same rules and the same codes. `saved_only` (what is read on every page): the rules are not counted, the last kept count on this version is
    used (_saved_rules), and without one that the rules are not counted yet is itself a problem."""
    content = effective(conn, content)   # with the rules its columns inherit from the shared definitions they use (none: as it is)
    dataset = current_dataset(conn, content['dataset'])
    if dataset is None:
        return [tr(f'数据集“{content["dataset"]}”已经不在了', f'The dataset "{content["dataset"]}" is gone')], None, None
    cols = dataset_columns(conn, dataset['id'])
    gone = [p['column'] for p in content['properties'] if p['column'] not in cols]
    if gone:
        return [tr(f'{dataset["name"]} 第 {dataset["version"]} 版里没有这些列了：{tr("、", ", ").join(gone)}', f'{dataset["name"]} version {dataset["version"]} no longer has these columns: {", ".join(gone)}')], None, None
    problems = [tr(f'“{p["column"]}”现在的内容是{TYPE_NAME[cols[p["column"]]["type"]]}，装不进{TYPE_NAME[p["type"]]}', f'"{p["column"]}" now holds {TYPE_NAME[cols[p["column"]]["type"]]} values, which do not fit {TYPE_NAME[p["type"]]}')
                for p in content['properties'] if p['type'] not in FITS[cols[p['column']]['type']]]
    key_check = check_key(conn, dataset['id'], content['key'], record, purpose='integrity')   # the type's standing: its key over every row
    if key_check['status'] != 'passed' and not key_check['rows_checked']:
        problems.append(tr(f'主键“{" + ".join(content["key"])}”没法检查：{no_rows_text(dataset["name"])}', f'The key "{" + ".join(content["key"])}" cannot be checked: {no_rows_text(dataset["name"])}'))
    elif key_check['status'] != 'passed':
        problems.append(tr(f'主键“{" + ".join(content["key"])}”现在不唯一或有空值：{_key_failure(conn, key_check)[0]}', f'The key "{" + ".join(content["key"])}" is no longer unique or has empty values: {_key_failure(conn, key_check)[0]}'))
    if not content.get('rules'):
        return problems, key_check['id'], None
    if saved_only:
        saved = _saved_rules(conn, content, dataset)
        if saved is None:   # not counted on this version: a type whose rules only report waits for nothing
            return [*problems, *([unchecked_rules_text(dataset)] if any(map(must_hold, content['rules'])) else [])], key_check['id'], None
        names = {p['column']: p['name'] for p in content['properties']}
        return [*problems, *(broken_text(rule_says(rule, names, _unsent(conn, content)), n, saved['rows_checked'], []) for rule, n in zip(content['rules'], saved['broken']) if n and must_hold(rule))], key_check['id'], None
    codes = _rule_codes(conn, content, content['rules'])
    ahead = ahead if ahead is not None else (_COUNTED.get() or {}).get(type_id(content['english_name']))
    same = ahead is not None and (ahead['dataset_id'], ahead['rules'], ahead['codes']) == (dataset['id'], content['rules'], codes)
    try:
        found = ahead['found'] if same else _rule_pass(conn, content, dataset, content['rules'], REASON_EXAMPLES)
    except RulesUncheckable:
        found = None
    if found is None:   # the count failed: the rules are not known to hold (rules that only report hold nothing back)
        return [*problems, *([uncheckable_text(conn, type_id(content['english_name']))] if any(map(must_hold, content['rules'])) else [])], key_check['id'], None
    names = {p['column']: p['name'] for p in content['properties']}
    problems += [broken_text(rule_says(rule, names, _unsent(conn, content)), result['broken'], found['rows_checked'], result['examples']) for rule, result in zip(content['rules'], found['rules'])
                 if result['broken'] and must_hold(rule)]   # a rule that only reports lists its rows on the page; it is never a reason
    return problems, key_check['id'], _record_rules(conn, content, dataset, found) if record else None


def _unsent(conn, content: dict) -> frozenset:
    """The columns whose values are not sent to the model, when the type has a conditional rule (whose sentence would write their values): a reason is stored once
    and read by agents too (agent/unconfirmed, standing, MCP), so it names no such value. Empty otherwise: the older kinds' sentences hold no cell value."""
    if not any(r['check'] == 'when' for r in content.get('rules') or []):
        return frozenset()
    return frozenset(hidden_values(conn, type_id(content['english_name'])))


def _rule_codes(conn, content: dict, rules: list[dict]) -> dict[str, list[str]]:
    """The values each code rule allows: the values its column's meanings give a meaning to."""
    return {r['column']: [e['value'] for e in _kept_meanings(conn, content['english_name'], r['column'])] for r in rules if r['check'] == 'in_codes'}


class RulesUncheckable(Exception):
    """Counting a type's value rules failed; the service log says which type (and no data value)."""


def uncheckable_text(conn, element_id: str) -> str:
    """Why a type whose rules could not be counted is not trusted, and who can look."""
    row = element_row(conn, element_id)
    who = tr('、', ', ').join(name for _, name in confirmer_people(conn, row)) if row else ''
    return tr(f'值规则没法检查：数规则时出了错，不能当作成立。请{who or "能确认它的人"}看一下', f'Its value rules could not be checked: counting them failed, so they cannot be taken to hold. {who or "Someone who can confirm it"} should look')


def _rule_pass(conn, content: dict, dataset: dict, rules: list[dict], examples: int, only: str | None = None) -> dict:
    """The value rules counted on the current version of the type's dataset, in one pass (value_rules.run): a code rule reads the values its column's meanings name.
    Any failure is written to the service log with the type's id and nothing of the data, and raised as RulesUncheckable."""
    kinds = {p['column']: p['type'] for p in content['properties']}
    try:
        return run_rules(conn, dataset['table_name'], rules, kinds, _rule_codes(conn, content, rules), content['key'], examples, only)
    except Exception as exc:
        print(f'value rules of {type_id(content["english_name"])} could not be counted: {type(exc).__name__}', file=sys.stderr, flush=True)
        raise RulesUncheckable(type_id(content['english_name'])) from None


def _whole_pass(conn, content: dict, dataset: dict | None, examples: int = EXAMPLES) -> dict | None:
    """The value rules of a type counted over all rows of the current version, in the shape a later check takes as `ahead`; None for a type without rules or
    one whose columns are not all there (its own check says so). 'found' is None when counting failed (RulesUncheckable): the checks that take it say so."""
    content = effective(conn, content)
    if not content.get('rules') or dataset is None:
        return None
    cols = dataset_columns(conn, dataset['id'])
    if any(c not in cols for c in [*content['key'], *(p['column'] for p in content['properties'])]):
        return None
    try:
        found = _rule_pass(conn, content, dataset, content['rules'], examples)
    except RulesUncheckable:
        found = None
    return {'dataset_id': dataset['id'], 'rules': content['rules'], 'codes': _rule_codes(conn, content, content['rules']), 'found': found}


def _rules_ahead(conn, readers) -> dict[str, dict]:
    """The value rules of each confirmed type among these readers, counted on the current version of its dataset before the recheck takes the write lock, so the
    lock is held no longer than the key check needs: a stored version never changes, and the recheck uses a count only when the version, the rules and the codes
    are still the ones it was made on (otherwise it counts again, inside)."""
    ahead = {}
    for element_id in sorted(r for r in readers if r.startswith(TYPE_PREFIX)):
        row = element_row(conn, element_id)
        content = _content(row) if row is not None and row['state'] == 'confirmed' else {}
        found = _whole_pass(conn, content, current_dataset(conn, content['dataset']), REASON_EXAMPLES) if content.get('rules') else None
        if found is not None:
            ahead[element_id] = found
    return ahead


_COUNTED = contextvars.ContextVar('ontopoc_rules_counted', default=None)   # {type id: a count made before a write lock} for the checks run inside counted_ahead


@contextlib.contextmanager
def counted_ahead(conn, element_ids):
    """Count the value rules of these types on their current data now, before the caller takes the write lock, so the checks it runs under the lock (confirming a
    group) use these counts instead of reading the rows again (each is used only while its version, rules and codes are unchanged). Yields the counts."""
    counts = {}
    for element_id in element_ids:
        row = element_row(conn, element_id) if element_id.startswith(TYPE_PREFIX) else None
        content = _content(row) if row and row['content_json'] else {}
        found = _whole_pass(conn, content, current_dataset(conn, content['dataset'])) if content.get('rules') else None
        if found is not None:
            counts[element_id] = found
    token = _COUNTED.set({**(_COUNTED.get() or {}), **counts})
    try:
        yield counts
    finally:
        _COUNTED.reset(token)


def keep_count(conn, element_id: str, content: dict, found: dict) -> None:
    """Keep a count made while reading (a page that opened the type), so the reads made on every page can stand on it: one statement, written only when the same
    count is not already the one kept for this version (two readers at once keep one row), and never inside the caller's transaction."""
    if conn.in_transaction or found['found'] is None:
        return
    samples = json.dumps({'rules': found['rules'], 'codes': found['codes'], 'broken': [r['broken'] for r in found['found']['rules']]}, ensure_ascii=False)
    broken = [r['broken'] for r in found['found']['rules']]
    conn.execute("INSERT INTO check_result(element_id, check_type, query, rows_checked, violations, samples_json, status, checked_at, dataset_id, null_key_rows) "
                 "SELECT ?, 'value_rules', ?, ?, ?, ?, ?, ?, ?, NULL WHERE NOT EXISTS (SELECT 1 FROM check_result WHERE id = (SELECT MAX(id) FROM check_result "
                 "WHERE element_id = ? AND check_type = 'value_rules' AND dataset_id = ?) AND samples_json = ?)",
                 (element_id, found['found']['query'], found['found']['rows_checked'], sum(broken), samples, 'failed' if any(broken) else 'passed', now_text(),
                  found['dataset_id'], element_id, found['dataset_id'], samples))


_SETTLING = threading.Lock()   # one settle at a time in this process: requests that arrive together wait, and then find the type already judged


def _latest_counts(conn) -> dict[str, tuple]:
    """{type id: (dataset id, rows checked, what was kept)} of the latest kept count of every type's value rules, in one read of the kept checks."""
    return {e: (d, n, json.loads(k) if k else {}) for e, d, n, k in conn.execute(
        "SELECT element_id, dataset_id, rows_checked, samples_json FROM check_result WHERE id IN (SELECT MAX(id) FROM check_result WHERE check_type = 'value_rules' GROUP BY element_id)")}


def rules_untrusted(conn, element_id: str, latest: dict | None = None) -> dict | None:
    """The one test of whether a type's value rules may be relied on. A type with rules holds them only when its LATEST kept count was made on its current data
    version, for its current rules and codes, and shows no broken row for any rule. None when that is so (or the type has no rules); otherwise {'counted': False}
    (no count, or one on other data, rules or codes: count before trusting it) or {'counted': True, 'problems': [which rule, how many rows]}. Reads no data row.
    `latest`: _latest_counts, when the caller reads it once for many types."""
    row = element_row(conn, element_id)
    content = effective(conn, _content(row)) if row and row['content_json'] else {}
    if not any(map(must_hold, content.get('rules') or [])):   # no rules, or only rules that report: nothing to hold
        return None
    dataset = current_dataset(conn, content['dataset'])
    if latest is None:   # one type: its own latest count
        found = conn.execute("SELECT dataset_id, rows_checked, samples_json FROM check_result WHERE element_id = ? AND check_type = 'value_rules' ORDER BY id DESC LIMIT 1", (element_id,)).fetchone()
        latest = {element_id: (found[0], found[1], json.loads(found[2]) if found[2] else {})} if found else {}
    kept = latest.get(element_id)
    if dataset is None or kept is None or kept[0] != dataset['id'] or kept[2].get('rules') != content['rules'] or kept[2].get('codes') != _rule_codes(conn, content, content['rules']):
        return {'counted': False}
    names = {p['column']: p['name'] for p in content['properties']}
    problems = [broken_text(rule_says(rule, names, _unsent(conn, content)), n, kept[1], []) for rule, n in zip(content['rules'], kept[2].get('broken') or []) if n and must_hold(rule)]
    return {'counted': True, 'problems': problems} if problems else None


def presented_row(conn, row: dict | None) -> dict | None:
    """The row of an element as every reader shows it and relies on it: a confirmed type whose value rules are not known to hold (rules_untrusted: an older
    version wrote to the file) reads as needing another look, with the reason, until it is judged; anything else as stored. Reads no data row; writes nothing."""
    if row is None or row['state'] != 'confirmed' or not row['element_id'].startswith(TYPE_PREFIX) or ('"rules"' not in (row['content_json'] or '') and not value_types.adopts(row['content_json'])):
        return row
    verdict = rules_untrusted(conn, row['element_id'])
    if verdict is None:
        return row
    dataset = current_dataset(conn, _content(row)['dataset'])
    reason = tr('；', '; ').join(verdict['problems']) if verdict['counted'] else unchecked_rules_text(dataset) if dataset else tr('值规则没法检查', 'Its value rules cannot be checked')
    return {**row, 'state': 'needs_look', 'cause': 'data', 'via': 'self', 'reason': reason, 'untrusted': True}


def settle_rules(conn, only: list[str] | None = None) -> set[str]:
    """Every confirmed type that fails rules_untrusted is judged now: one with no usable count is counted (outside any lock), one whose count shows a broken rule,
    or whose count now shows one, or whose count failed, goes back to needs another look the way a recheck sends it, under the write lock, and who can confirm
    it is told once. Finding them reads no data row; requests that arrive together settle one at a time. Returns the ids that could not be judged because the
    caller holds a transaction: they are not to be used."""
    def failing():
        latest = _latest_counts(conn)
        return {e: verdict for (e,) in conn.execute("SELECT element_id FROM element_state WHERE element_id LIKE 'objtype:%' AND state = 'confirmed' "
                                                     "AND (json_extract(content_json, '$.rules') IS NOT NULL OR instr(content_json, ?) OR instr(content_json, ?))", value_types._MARKS).fetchall()
                if (only is None or e in only) and (verdict := rules_untrusted(conn, e, latest)) is not None}
    if not failing():
        return set()
    if conn.in_transaction:
        return set(failing())
    with _SETTLING:
        found = failing()   # again, now that this request has its turn: another may have judged them
        counts = {}
        for element_id, verdict in found.items():
            if not verdict['counted']:   # the slow part, before the lock
                content = _content(element_row(conn, element_id))
                counts[element_id] = _whole_pass(conn, content, current_dataset(conn, content['dataset']), REASON_EXAMPLES)
        with one_telling(conn):
            conn.execute('BEGIN IMMEDIATE')
            try:
                moved: list[str] = []
                for element_id, verdict in found.items():
                    row = element_row(conn, element_id)
                    if row is None or row['state'] != 'confirmed':
                        continue
                    if verdict['counted']:
                        problems = verdict['problems']   # its own kept count, on this data, shows a broken rule
                    elif counts.get(element_id) is None:
                        continue   # its columns are gone: its own check says so at the next data change
                    else:
                        problems = _type_problems(conn, _content(row), ahead=counts[element_id])[0]   # keeps the key check and the count, as a recheck does
                    if problems:
                        _flag(conn, element_id, tr('；', '; ').join(problems), None, moved, 'data')
                conn.execute('COMMIT')
            except BaseException:
                conn.execute('ROLLBACK')
                raise
    return set()


def _record_rules(conn, content: dict, dataset: dict, found: dict) -> int:
    """Keep the value rules' check beside the key check: the query, the rows it read, how many rows broke each rule."""
    broken = [r['broken'] for r in found['rules']]
    return record_result(conn, type_id(content['english_name']), dataset['id'], 'value_rules', found['query'], found['rows_checked'], sum(broken), None,
                         {'rules': content['rules'], 'codes': _rule_codes(conn, content, content['rules']), 'broken': broken}, 'failed' if any(broken) else 'passed')


def _saved_rules(conn, content: dict, dataset: dict) -> dict | None:
    """The rows that broke each rule as the latest kept check counted them (a proposal, a confirmation, a recheck or an opened page), when it counted these rules
    with these codes on this very version; None otherwise. Reads no data row: what is read on every page stands on it."""
    found = conn.execute("SELECT rows_checked, samples_json, dataset_id FROM check_result WHERE element_id = ? AND check_type = 'value_rules' ORDER BY id DESC LIMIT 1",
                         (type_id(content['english_name']),)).fetchone()
    kept = json.loads(found[1]) if found and found[1] else {}
    if not found or found[2] != dataset['id'] or kept.get('rules') != content['rules'] or kept.get('codes') != _rule_codes(conn, content, content['rules']):
        return None
    return {'rows_checked': found[0], 'broken': kept['broken']}


def unchecked_rules_text(dataset: dict) -> str:
    return tr(f'值规则还没有按 {dataset["name"]} 第 {dataset["version"]} 版数过：打开对象类型来数', f'The value rules have not been counted on {dataset["name"]} version {dataset["version"]} yet: open the type to count them')


def rules_readout(conn, element_id: str, content: dict, dataset: dict | None, user: dict | None, ahead: dict | None = None, saved_only: bool = False) -> list[dict] | None:
    """_rules_readout with each rule's citation as this person may read it: the quote while it stands, nothing at all for someone who may not read the document."""
    rules = _rules_readout(conn, element_id, content, dataset, user, ahead, saved_only)
    if not rules or not any('cite' in r for r in rules):
        return rules
    from ontology_poc_generator.cited_rules import readout   # cited_rules reads this module
    return readout(conn, user, rules)


def _rules_readout(conn, element_id: str, content: dict, dataset: dict | None, user: dict | None, ahead: dict | None = None, saved_only: bool = False) -> list[dict] | None:
    """The value rules as this person may read them, each with what it says and the rows that break it now with up to 20 of their keys: counted over the
    rows a row rule lets them see, and without a rule on a column kept from them. None when there is no rule for them to read. `ahead` (_whole_pass): the
    count over all rows already made, used when this person reads all rows and every rule. `saved_only` (a list read on every page): no row is read; the counts are
    the last kept ones on this version (_saved_rules), 'counted' False when there are none, 'own_rows' for a person a row rule limits (their rows are counted on
    the type's page)."""
    content = effective(conn, content)
    hidden = hidden_columns(conn, element_id, user)
    rules = [r for r in content.get('rules') or [] if not columns_of(r) & hidden]
    if not rules:
        return None
    names = {p['column']: p['name'] for p in content['properties']}
    cols = dataset_columns(conn, dataset['id']) if dataset else {}
    if dataset is None or any(c not in cols for r in rules for c in [*columns_of(r), *content['key']]):   # what the type's own check says is gone: nothing to count
        return [{**r, 'says': rule_says(r, names), 'broken': None, 'examples': []} for r in rules]
    limit = restriction(conn, element_id, user)
    if saved_only:
        saved = _saved_rules(conn, content, dataset) if limit is None else None
        counted = 'own_rows' if limit is not None else saved is not None
        return [{**r, 'says': rule_says(r, names), 'broken': saved['broken'][content['rules'].index(r)] if saved else None, 'examples': [], 'counted': counted} for r in rules]
    if ahead is not None and limit is None and rules == content['rules']:
        if ahead['found'] is None:   # counting failed: nothing is known of them
            return [{**r, 'says': rule_says(r, names), 'broken': None, 'examples': []} for r in rules]
        return [{**r, 'says': rule_says(r, names), 'broken': f['broken'], 'examples': f['examples']} for r, f in zip(rules, ahead['found']['rules'])]
    only = None
    if limit is not None:   # a row rule names this person: only their rows are counted, through a temporary list of them
        table = _quote(dataset['table_name'])
        row = table_row(conn, table)   # rowid, or its other name when a column is called rowid (sql_names)
        rule, params = reader_rows.where(conn, dataset, reader_rows.reader_of(conn, user), [c[1] for c in conn.execute(f'PRAGMA main.table_info({table})')], _quote)
        kept = conn.execute(f'SELECT {row} FROM {table} WHERE {rule} ORDER BY {row}', params).fetchall()
        only = 'value_rule_rows'
        conn.execute(f'DROP TABLE IF EXISTS temp.{only}')
        conn.execute(f'CREATE TEMP TABLE {only} (r INTEGER PRIMARY KEY)')
        conn.executemany(f'INSERT INTO temp.{only} VALUES (?)', kept)
    try:
        found = _rule_pass(conn, content, dataset, rules, EXAMPLES, only)
    except RulesUncheckable:
        return [{**r, 'says': rule_says(r, names), 'broken': None, 'examples': []} for r in rules]
    finally:
        if only:
            conn.execute(f'DROP TABLE IF EXISTS temp.{only}')
    return [{**r, 'says': rule_says(r, names), 'broken': f['broken'], 'examples': f['examples']} for r, f in zip(rules, found['rules'])]


def _new_codes(conn, row: dict) -> dict[str, int]:
    """{value: rows} of the values a code column has now that it did not have when its meanings were confirmed."""
    content, was = _content(row), json.loads(row['anchors_json'])['counts']
    dataset = current_dataset(conn, content['dataset'])
    col = (dataset_columns(conn, dataset['id']) if dataset else {}).get(content['column'])
    now = col['counts'] if col and col['counts'] is not None else {}
    return {v: now[v] for v in _by_value(set(now) - set(was))}


def _new_value_question(conn, view: dict, moved: list[str]) -> str | None:
    """The reason a view needs another look when a code its conditions read has a new value: the question that has to be answered, and what the view does with it now
    (conditions "is not" let it in, an "is" keeps it out), once per column. None when no code its conditions name got a new value in this pass."""
    from ontology_poc_generator.object_views import in_out_text   # object_views reads this module
    content = _content(view)
    said = []
    for column in dict.fromkeys(f['column'] for f in content['filters']):   # several conditions on one column ask one question
        meanings = element_row(conn, enum_id(content['type'], column))
        new = _new_codes(conn, meanings) if meanings and meanings['element_id'] in moved and meanings['anchors_json'] else {}
        if new:
            values = tr('、', ', ').join(new)
            counted = all(f['op'] == 'is_not' for f in content['filters'] if f['column'] == column)   # a value with no meaning yet passes every "is not" and no "is"
            default = tr('会算进来' if counted else '不会算进来', 'they are counted' if counted else 'they are left out')
            said.append(tr(f'它用的{_label(conn, meanings["element_id"])}需要再看（原因见那一组含义）。“{column}”出现了新值 {tr("、", ", ").join(f"{v}（{n} 行）" for v, n in new.items())}：新值 {values} 算不算进来？', f'It uses {_label(conn, meanings["element_id"])}, which needs review (see the reason on that set of meanings). "{column}" has new values {", ".join(f"{v} ({n} rows)" for v, n in new.items())}: should the new values {values} be counted? ') +
                        tr(f'按现在的写法（{in_out_text(conn, content)}），{"它们" if len(new) > 1 else "它"}{default}。请先给新值写含义，再决定', f'As it is written now ({in_out_text(conn, content)}), {default}. Write meanings for the new values first, then decide'))
    return tr('；', '; ').join(said) or None


def _derived_question(conn, row: dict) -> str | None:
    """The question a derived property asks, like a view, when a code its conditions read has a new value (derived_properties.new_value_reason)."""
    from ontology_poc_generator.derived_properties import new_value_reason   # derived_properties reads this module
    return new_value_reason(conn, row)


def _enum_problems(conn, row: dict) -> list[str]:
    """What moved in the values of a code column since its meanings were confirmed: a value the data has now that was not there, or a value with a
    meaning that is not there any more."""
    content, was = _content(row), json.loads(row['anchors_json'])['counts']
    dataset = current_dataset(conn, content['dataset'])
    col = (dataset_columns(conn, dataset['id']) if dataset else {}).get(content['column'])
    if col is None or col['counts'] is None:
        return [tr(f'“{content["column"]}”现在不再是一列只有几个取值的代码列', f'"{content["column"]}" is no longer a code column with only a few values')]
    now = col['counts']
    labels = {e['value']: e['label'] for e in content['values']}
    new = [tr(f'{v}（{now[v]} 行，没有含义）', f'{v} ({now[v]} rows, no meaning)') for v in _by_value(set(now) - set(was))]
    gone = [tr(f'{v}（原来是「{labels[v]}」）', f'{v} (was "{labels[v]}")') for v in _by_value(set(was) - set(now)) if v in labels]
    if not new and not gone:
        return []
    said = [*([tr(f'新出现 {tr("、", ", ").join(new)}', f'new: {", ".join(new)}')] if new else []), *([tr(f'不再出现 {tr("、", ", ").join(gone)}', f'gone: {", ".join(gone)}')] if gone else [])]
    return [tr(f'{dataset["name"]} 第 {dataset["version"]} 版（{dataset["who"] or "未署名"}上传）里，“{content["column"]}”的取值变了：{tr("；", "; ").join(said)}。确认时的取值是 {tr("、", ", ").join(_by_value(was))}', f'In {dataset["name"]} version {dataset["version"]} (uploaded by {dataset["who"] or "unsigned"}) the values of "{content["column"]}" changed: {"; ".join(said)}. The values when it was confirmed: {", ".join(_by_value(was))}')]


def _label(conn, element_id: str) -> str:
    content = _content(element_row(conn, element_id))
    return (tr(f'“{content["name"]}”类型', f'the type "{content["name"]}"') if element_id.startswith(TYPE_PREFIX) else tr(f'“{content["name"]}”关系', f'the relation "{content["name"]}"') if element_id.startswith(RELATION_PREFIX)
            else tr(f'“{content["name"]}”视图', f'the view "{content["name"]}"') if element_id.startswith(VIEW_PREFIX) else tr(f'“{content["name"]}”行为', f'the action "{content["name"]}"') if element_id.startswith(ACTION_PREFIX)
            else tr(f'“{content["name"]}”管道', f'the pipeline "{content["name"]}"') if element_id.startswith(PIPELINE_PREFIX) else tr(f'“{content["name"]}”派生属性', f'the derived property "{content["name"]}"') if element_id.startswith(DERIVED_PREFIX)
            else tr(f'文档《{content["name"]}》', f'the document "{content["name"]}"') if element_id.startswith('document:')   # what a type's cited rules read (cited_rules)
            else tr(f'规则条目 {content.get("clause") or element_id}', f'the rule item {content.get("clause") or element_id}') if element_id.startswith('reqrule:')   # rule_items
            else value_types.label(element_id) if element_id.startswith((VALUE_TYPE_PREFIX, SHARED_PREFIX))   # a shared definition (shared_definitions)
            else tr(f'“{content["name"]}”度量', f'the measure "{content["name"]}"') if element_id.startswith('measure:')   # a confirmed measure (measures)
            else tr(f'“{content["column"]}”的含义', f'the meanings of "{content["column"]}"'))


CAUSE_WORDS = TrMap({'data': ('数据变了', 'Data changed'), 'definition': ('定义改了', 'Definition changed')})   # why something needs another look: what changed at the root
VIA_WORDS = TrMap({'parent': ('上一步过时', 'Upstream'), 'ancestor': ('更上游过时', 'Far upstream')})   # and how far away that root is: its direct parent, or further up


def stale_word(cause: str | None, via: str | None) -> str | None:
    """The one of the four words a needs-another-look element shows: 数据变了 or 定义改了 when the change is at its own input or logic, 上一步过时 when its direct
    parent is out of date, 更上游过时 when an ancestor is."""
    return VIA_WORDS.get(via) or CAUSE_WORDS.get(cause)


_MOVES = contextvars.ContextVar('ontopoc_moves', default=None)   # what has gone back to needs_look in the operation running now (one_telling)
_REFRESHED = contextvars.ContextVar('ontopoc_refreshed', default=None)   # the datasets that got a new version in it (recheck_after_write), for the watchers


@contextlib.contextmanager
def one_telling(conn):
    """One operation (an upload of several files, a pull, a scheduled run, a pipeline run, an edit): everything _flag sends back to needs_look inside it is told once,
    when the outermost of these ends and its writes are done, so each person gets one notice for the whole of it. One inside another adds to the outer one. Then the
    watchers on the datasets that got a new version in it recompute their numbers, once (watches.after_refresh), after what moved has moved."""
    if _MOVES.get() is not None:
        yield
        return
    token, refreshed = _MOVES.set([]), _REFRESHED.set([])
    try:
        yield
    finally:
        moved, names = _MOVES.get(), _REFRESHED.get()
        _MOVES.reset(token)
        _REFRESHED.reset(refreshed)
        tell_safely(conn, moved)
        if names:
            from ontology_poc_generator.watches import after_refresh   # watches reads this module: imported here, where it is used
            after_refresh(conn, names)


def tell_safely(conn, moved: list[str]) -> None:
    """Tell who can confirm what moved (notices.tell_moved), only what still needs another look now (a write rolled back took its move with it). Telling never
    undoes or stops the move: the notices are written under a savepoint of their own, and when writing them fails they are dropped and the service's log says so.
    After the operation's own writes (outside a transaction) the write lock is taken first (BEGIN IMMEDIATE waits on the busy timeout while another connection,
    such as the mail sender's, holds it; a transaction that read first and then asks for the lock is refused at once)."""
    outside = not conn.in_transaction
    try:
        if not moved:
            return
        if outside:
            conn.execute('BEGIN IMMEDIATE')
        wanted = [e for e in dict.fromkeys(moved) if (r := element_row(conn, e)) is not None and r['state'] == 'needs_look']
        if wanted:
            from ontology_poc_generator.notices import tell_moved   # notices reads this module: imported here, where it is used
            conn.execute('SAVEPOINT tell_moved')
            try:
                tell_moved(conn, wanted)
            except BaseException:
                conn.execute('ROLLBACK TO tell_moved')
                conn.execute('RELEASE tell_moved')
                raise
            conn.execute('RELEASE tell_moved')
        if outside:
            conn.execute('COMMIT')
    except BaseException as exc:
        if outside and conn.in_transaction:   # never leave a transaction of ours open behind the operation
            with contextlib.suppress(Exception):
                conn.execute('ROLLBACK')
        if not isinstance(exc, Exception):
            raise
        print(f'notices of definitions that went back were not written: {type(exc).__name__}: {exc}', file=sys.stderr, flush=True)


def _flag_readers(conn, element_id: str, reason: str, moved: list[str], cause: str = 'definition') -> None:
    """What reads this element and is confirmed goes to needs_look with the reason (and so on to what reads it): used when the element itself stopped being
    confirmed (its definition was edited). Inside the caller's transaction, so it is written together with what stopped the confirmation. The readers' cause is
    the edit (定义改了) and their parent is out of date."""
    for (reader,) in conn.execute('SELECT element_id FROM element_dep WHERE depends_on = ?', (element_id,)).fetchall():
        _flag(conn, reader, reason, None, moved, cause, 'parent')


def _flag(conn, element_id: str, reason: str, caused_by: str | None, moved: list[str], cause: str = 'data', via: str = 'self', top: bool = True, cites: tuple[str, str] | None = None) -> None:
    """A confirmed element whose check came out different goes to needs_look with the reason; then the same for what reads it, with its own reason. `cause` is
    what changed at the root (data or definition) and stays the same all the way down; `via` is self for the element whose own input or logic changed, parent
    for what reads it directly, ancestor for the rest. The dataset a pipeline writes is not an element: it passes the flag on to what reads it. Who can confirm
    what moved, and who confirmed it last, are told (tell_safely): inside an operation (one_telling) the move is added to it and told once at its end; outside
    one, a top call tells its own move (`top` is false for the calls this one makes down the line). `cites`: (the document whose citation caused the move, the reason
    that names it), kept in the log line only: the stored reason says nothing of a document, and the log shows the named one to whoever may read the document."""
    row = element_row(conn, element_id)
    if row is None and element_id.startswith('dataset:'):
        for (reader,) in conn.execute('SELECT element_id FROM element_dep WHERE depends_on = ?', (element_id,)).fetchall():
            _flag(conn, reader, reason, caused_by, moved, cause, via, top)
        return
    if row is None or row['state'] != 'confirmed':
        return
    start = len(moved)
    reason = (_new_value_question(conn, row, moved) if element_id.startswith(VIEW_PREFIX) else _derived_question(conn, row) if element_id.startswith(DERIVED_PREFIX) else None) or reason
    conn.execute("UPDATE element_state SET state = 'needs_look', reason = ?, cause = ?, via = ?, version = version + 1 WHERE element_id = ?", (reason, cause, via, element_id))
    log_line(conn, 'system', element_id, 'needs_look',
             before={'state': 'confirmed', 'confirmed_by': row['confirmed_by'], 'confirmed_at': row['confirmed_at']},
             after={'state': 'needs_look', 'reason': reason, 'caused_by': caused_by, 'cause': cause, 'via': via, **({'cites': cites[0], 'cited_reason': cites[1]} if cites else {})}, user_id=None)
    moved.append(element_id)
    pending = _MOVES.get()
    if pending is not None:
        pending.append(element_id)
    for (reader,) in conn.execute('SELECT element_id FROM element_dep WHERE depends_on = ?', (element_id,)).fetchall():
        _flag(conn, reader, tr(f'它用的{_label(conn, element_id)}需要再看（原因见{"那一组含义" if element_id.startswith(ENUM_PREFIX) else "那条管道" if element_id.startswith(PIPELINE_PREFIX) else "那条规则条目" if element_id.startswith("reqrule:") else "那个共享定义" if element_id.startswith((VALUE_TYPE_PREFIX, SHARED_PREFIX)) else "那个对象类型"}）', f'It uses {_label(conn, element_id)}, which needs review (see the reason on {"that set of meanings" if element_id.startswith(ENUM_PREFIX) else "that pipeline" if element_id.startswith(PIPELINE_PREFIX) else "that rule item" if element_id.startswith("reqrule:") else "that shared definition" if element_id.startswith((VALUE_TYPE_PREFIX, SHARED_PREFIX)) else "that object type"})'),
              caused_by, moved, cause, 'parent' if via == 'self' else 'ancestor', False)
    if top and pending is None:
        tell_safely(conn, moved[start:])


def _readers_of_dataset(conn, dataset_name: str) -> set[str]:
    """The elements that read this dataset: what says so in element_dep, and the relations whose two types read it now (a type may have been pointed at
    another dataset since the relation was saved, so a relation's own list is not trusted)."""
    column_prefix = f'column:{dataset_name}.'
    readers = {r[0] for r in conn.execute('SELECT DISTINCT element_id FROM element_dep WHERE depends_on = ? OR substr(depends_on, 1, ?) = ?',
                                          (f'dataset:{dataset_name}', len(column_prefix), column_prefix))}
    for element_id, content in conn.execute("SELECT element_id, content_json FROM element_state WHERE element_id LIKE 'relation:%'").fetchall():
        ends = json.loads(content)
        if any((r := element_row(conn, type_id(ends[e]))) and _content(r)['dataset'] == dataset_name for e in ('from', 'to')):
            readers.add(element_id)
    return readers


def flag_dataset_readers(conn, dataset_name: str, reason: str, caused_by: str | None = None) -> list[str]:
    """Every confirmed element that reads this dataset goes to needs_look with the reason: for when the checks could not be run, so nobody can say they still hold."""
    moved: list[str] = []
    conn.execute('BEGIN IMMEDIATE')
    try:
        for element_id in sorted(_readers_of_dataset(conn, dataset_name)):
            _flag(conn, element_id, reason, caused_by, moved, 'data')
        conn.execute('COMMIT')
    except BaseException:
        conn.execute('ROLLBACK')
        raise
    return moved


def recheck_dependents(conn, dataset_name: str, caused_by: str | None = None) -> list[str]:
    """The dataset has a new current version: run the checks behind every confirmed element that reads it again. One whose result changed is moved to
    needs_look with the reason, together with what reads it. Returns the ids of the elements that moved."""
    readers = _readers_of_dataset(conn, dataset_name)
    moved: list[str] = []
    from ontology_poc_generator.object_relations import relation_problems   # object_relations and object_views read this module: imported here, where they are used
    from ontology_poc_generator.derived_properties import derived_problems
    from ontology_poc_generator.object_views import view_problems
    from ontology_poc_generator.workspace_pipelines import pipeline_problems
    order = lambda e: (0 if e.startswith(ENUM_PREFIX) else 2 if e.startswith((RELATION_PREFIX, VIEW_PREFIX, DERIVED_PREFIX)) else 1, e)   # meanings, then types and pipelines (which move with their meanings), then relations, views and derived properties (which move with their types and relations)
    ahead = _rules_ahead(conn, readers)   # read before the lock: the value rules' pass is the slow part
    conn.execute('BEGIN IMMEDIATE')
    try:
        for element_id in sorted(readers, key=order):
            row = element_row(conn, element_id)
            if row is None or row['state'] != 'confirmed':
                continue
            problems = (_enum_problems(conn, row) if element_id.startswith(ENUM_PREFIX) else relation_problems(conn, row) if element_id.startswith(RELATION_PREFIX)
                        else view_problems(conn, row) if element_id.startswith(VIEW_PREFIX) else pipeline_problems(conn, row) if element_id.startswith(PIPELINE_PREFIX)
                        else derived_problems(conn, row) if element_id.startswith(DERIVED_PREFIX)
                        else _type_problems(conn, _content(row), ahead=ahead.get(element_id))[0])
            if problems:
                _flag(conn, element_id, tr('；', '; ').join(problems), caused_by, moved, 'data')
        conn.execute('COMMIT')
    except BaseException:
        conn.execute('ROLLBACK')
        raise
    return moved


def recheck_after_write(conn, name: str, signer: str) -> str | None:
    """What was confirmed on the version before is checked against the new one (an upload, or an approved action). When the check itself fails, nothing can be said
    to still hold: everything confirmed that reads the dataset goes to needs_look saying so, and the error is returned for the answer, so a new version is never
    live with its readers silently left confirmed. Who can confirm what moved is told once, at the end (one_telling)."""
    with one_telling(conn):
        _REFRESHED.get().append(name)
        try:
            recheck_dependents(conn, name, signer)
        except Exception as exc:   # whatever went wrong, the readers are flagged and the person is told
            flag_dataset_readers(conn, name, tr(f'“{name}”有了新版本，重新检查出了错（{exc}），没法确认它还成立，请再看一遍', f'"{name}" has a new version and the re-check failed ({exc}), so it cannot be confirmed to still hold. Please look again'), signer)
            return str(exc)
        return None


def dataset_readers_of(conn, name: str, user: dict | None = None, everyone: bool = True) -> list[dict]:
    """The object types and pipelines that read this dataset: all of them for the delete guard (everyone), only the ones this person may see for the "used by"
    shown on a page (the types they may see; the pipelines, unless they are a viewer: a pipeline is a builder's)."""
    readers = [{'kind': '对象类型', 'name': json.loads(content)['name']} for element_id, content in conn.execute(
        "SELECT s.element_id, s.content_json FROM element_dep d JOIN element_state s ON s.element_id = d.element_id "
        "WHERE d.depends_on = ? AND d.element_id LIKE 'objtype:%' ORDER BY d.element_id", (f'dataset:{name}',))
        if everyone or _visible(conn, element_row(conn, element_id), user)]
    if everyone or user is None or user['role'] != 'viewer':
        readers += [{'kind': '管道', 'name': json.loads(content)['name']} for content, in conn.execute(
            "SELECT s.content_json FROM element_dep d JOIN element_state s ON s.element_id = d.element_id "
            "WHERE d.depends_on = ? AND d.element_id LIKE 'pipeline:%' ORDER BY d.element_id", (f'dataset:{name}',))]
    from ontology_poc_generator.object_relations import _relation_visible   # object_relations reads this module
    for element_id, content in conn.execute("SELECT s.element_id, s.content_json FROM element_dep d JOIN element_state s ON s.element_id = d.element_id "
                                            "WHERE d.depends_on = ? AND d.element_id LIKE 'relation:%' ORDER BY d.element_id", (f'dataset:{name}',)).fetchall():
        c = json.loads(content)
        if (c.get('link') or {}).get('dataset') == name:   # a many-to-many relation's link table: its rows are what the relation relates
            shown = everyone or _relation_visible(conn, element_row(conn, element_id), user)
            readers.append({'kind': '关系', 'name': c['name'] if shown else tr('一个你看不到的关系', 'a relation you cannot see')})
    return readers


# --- confirming ---------------------------------------------------------------------------------------------------------------------------------

def _enum_now_problems(conn, content: dict) -> list[str]:
    dataset = current_dataset(conn, content['dataset'])
    if dataset is None:
        return [tr(f'数据集“{content["dataset"]}”已经不在了', f'The dataset "{content["dataset"]}" is gone')]
    col = dataset_columns(conn, dataset['id']).get(content['column'])
    if col is None or col['counts'] is None:
        return [tr(f'“{content["column"]}”现在不再是一列只有几个取值的代码列', f'"{content["column"]}" is no longer a code column with only a few values')]
    return [tr(f'含义里的取值 {e["value"]} 现在的数据里没有', f'The value {e["value"]} in the meanings is not in the data now') for e in content['values'] if e['value'] not in col['counts']]


def seen_of_type(dataset: dict | None) -> dict | None:
    """What a person reads of a type's data on its page, which confirming has to quote: the dataset version and how many objects (rows) it has."""
    return {'dataset_version': dataset['version'], 'rows': dataset['rows_stored']} if dataset else None


def seen_of_meaning(dataset: dict | None, col: dict | None) -> dict | None:
    """What a person reads of a set of meanings: the dataset version and the rows of each value."""
    return {'dataset_version': dataset['version'], 'counts': dict(col['counts'] or {})} if dataset and col else None


def unconfirmed_producers(conn, dataset_name: str) -> list[str]:
    """The names of the pipelines that write this dataset and are not confirmed: a type built on their output cannot be confirmed before they are."""
    return [json.loads(content)['name'] for (content,) in conn.execute(
        "SELECT s.content_json FROM element_dep d JOIN element_state s ON s.element_id = d.depends_on "
        "WHERE d.element_id = ? AND d.depends_on LIKE 'pipeline:%' AND s.state != 'confirmed' ORDER BY d.depends_on", (f'dataset:{dataset_name}',))]


def _unconfirmed_meanings(conn, element_id: str) -> list[str]:
    """The code columns of this type whose meanings are not confirmed (in any state but confirmed)."""
    return [depends_on[len(ENUM_PREFIX):].partition(':')[2] for (depends_on,) in conn.execute(
        "SELECT d.depends_on FROM element_dep d JOIN element_state s ON s.element_id = d.depends_on "
        "WHERE d.element_id = ? AND d.depends_on LIKE 'enum:%' AND s.state != 'confirmed' ORDER BY d.depends_on", (element_id,))]


def confirm_element(conn, payload: dict, who: str | None, user: dict | None = None) -> dict:
    """{id: the type, column?: a code column (confirms its meanings; without it the type itself), version, seen}: confirm what the person has looked at. A
    builder other than the one who put it forward (SelfConfirmation otherwise), and only the version they saw (409 when it has changed). `seen` is what the
    page showed of the data (seen_of_type, seen_of_meaning): when the data moved after they looked, 409. The checks run again on the data as it is now and
    the snapshot of what was confirmed (definition, evidence, dataset versions) is kept. A type is confirmed only once all its meanings are (409 saying
    which); a type that needs another look can be confirmed once they are; meanings that need another look are put forward again instead."""
    row = _type_row(conn, payload.get('id'), user)
    if payload.get('column') is not None:
        row = element_row(conn, enum_id(row['element_id'][len(TYPE_PREFIX):], str(payload.get('column'))))
        if row is None:
            raise TypeRefused(tr('这一列还没有人提出含义', 'Nobody has put forward meanings for this column yet'), 404)
    refuse_if_limited(conn, row, user)
    if payload.get('version') != row['version']:
        raise TypeRefused(tr('确认要带上你看到的那一版；它在你看过之后被改了，请刷新后重新看一遍', 'Confirming needs the version you saw; it was changed after you looked, so refresh and look again'), 409)
    element_id, content, is_type = row['element_id'], _content(row), row['element_id'].startswith(TYPE_PREFIX)
    if row['state'] == 'confirmed':
        raise TypeRefused(tr('已经确认过了', 'Already confirmed'), 409)
    if row['state'] == 'rejected':
        raise TypeRefused(tr('已经被退回了：要先按退回的理由改，再重新提出', 'It was sent back: change it as the reason says, then put it forward again'), 409)
    if row['state'] == 'needs_look' and not is_type:
        raise TypeRefused(tr('这组含义需要再看：请按现在的数据重新提出含义，由另一位确认', 'These meanings need review: put them forward again on the current data, for someone else to confirm'), 409)
    seen = payload.get('seen')
    if not isinstance(seen, dict):
        raise TypeRefused(tr('确认要带上你看到的数据版本和行数（seen）', 'Confirming needs the data version and row count you saw (seen)'))
    dataset = current_dataset(conn, content['dataset'])
    if is_type:
        refuse_ai_columns(conn, content['dataset'], content['key'], tr('主键', 'a key'))
        problems, check_id, rules_check = _type_problems(conn, content)
        cited = _citation_problems(conn, content)   # a cited document that does not stand now: the rule's citation is not what was written
        if cited and not problems:   # not a check on the data: its own words
            raise TypeRefused(tr(f'引用不成立，不能确认：{tr("；", "; ").join(cited)}', f'A citation no longer stands, so it cannot be confirmed: {"; ".join(cited)}'), 409)
        problems += cited
        shared = waiting_uses(conn, content)
        if shared:
            raise TypeRefused(tr(f'它用的{tr("、", ", ").join(value_types.label(u) for u in shared)}还没有确认，要先确认', f'It uses {", ".join(value_types.label(u) for u in shared)}, not confirmed yet. Confirm that first'), 409)
        waiting = _unconfirmed_meanings(conn, element_id)
        if waiting:
            raise TypeRefused(tr(f'它的{tr("、", ", ").join(f"“{c}”" for c in waiting)}的含义还没有确认，要先确认含义', f'The meanings of {", ".join(waiting)} are not confirmed yet. Confirm the meanings first'), 409)
        unsettled = unconfirmed_producers(conn, content['dataset'])
        if unsettled:
            raise TypeRefused(tr(f'“{content["dataset"]}”是管道{tr("、", ", ").join(f"“{n}”" for n in unsettled)}写出来的数据，管道还没有确认，要先确认管道', f'"{content["dataset"]}" is data written by the pipeline {", ".join(unsettled)}, which is not confirmed yet. Confirm the pipeline first'), 409)
        anchors = {'dataset': dataset['name'], 'version': dataset['version']} if dataset else None
        evidence = f'check_result:{check_id},{f"check_result:{rules_check}," if rules_check else ""}dataset:{dataset["name"]}@v{dataset["version"]}' if check_id else row['evidence_ref']
        now = seen_of_type(dataset)
    else:
        refuse_ai_columns(conn, content['dataset'], [content['column']], tr('已确认的代码含义', 'a confirmed code meaning'))
        problems = _enum_now_problems(conn, content)
        col = dataset_columns(conn, dataset['id']).get(content['column']) if dataset else None
        anchors = {'dataset': dataset['name'], 'version': dataset['version'], 'counts': col['counts']} if not problems else None
        evidence = f'dataset:{dataset["name"]}@v{dataset["version"]}' if dataset else None
        now = seen_of_meaning(dataset, col)
    if problems:
        raise TypeRefused(tr(f'按现在的数据过不了检查，不能确认：{tr("；", "; ").join(problems)}', f'It fails the checks on the current data and cannot be confirmed: {"; ".join(problems)}'), 409)
    if seen != now:
        raise TypeRefused(tr(f'数据在你看过之后变了：{dataset["name"]} 现在是第 {dataset["version"]} 版，和你看到的不一样，请刷新后重新看一遍', f'The data changed after you looked: {dataset["name"]} is now version {dataset["version"]}, not what you saw. Refresh and look again'), 409)
    write_confirmation(conn, element_id, content, evidence, who, anchors, {dataset['name']: dataset['version']}, row['version'])
    if not is_type:
        _refresh_view_reasons(conn, element_id[len(ENUM_PREFIX):].partition(':')[0], content['column'])
    return {'state': 'confirmed'}


def write_confirmation(conn, element_id: str, content: dict, evidence: str | None, who: str | None, anchors: dict | None, dataset_versions: dict,
                       version: int | None = None, reads: list[str] | None = None, snapshot: dict | None = None) -> None:
    """The element becomes confirmed by this person and the snapshot of what they confirmed (definition, evidence, dataset versions) is kept with it;
    all or nothing. SelfConfirmation when it is their own proposal while two-person confirmation is active. `version`: the one the person read, 409 when the
    row has moved since; `reads`: what the element reads now, written with it; `snapshot`: more evidence kept with the confirmation (a pipeline's statistics).
    For the definitions the changed-since rule covers (workspace_store.tracked), nobody who changed it since it was last confirmed confirms it either (may_confirm):
    refused with who did and the ways out (held_note); with two-person confirmation off it is allowed and marked a self-confirmation."""
    withheld('confirm')   # a custom role that withdrew confirming confirms nothing, whichever route reached here
    row = element_row(conn, element_id)
    person = actor_id_for(who)
    if row is not None and person is not None and two_person(conn)['active'] and person in sample_people(conn, element_id):
        raise SelfConfirmation(tr('这批样本是你标注或审核的，要另一位来确认', 'You labelled or reviewed this sample, so someone else must confirm it'))
    if row is not None and tracked(element_id) and not may_confirm(conn, row, person):
        raise SelfConfirmation(held_note(conn, row) or tr('这一条是你自己提的，要另一位来确认', 'You put this forward yourself, so someone else must confirm it'))
    own = row is not None and tracked(element_id) and person is not None and person in barred(conn, row)   # with two-person off: theirs, said so
    try:
        with element_state_writes(conn, [(element_id, 'confirmed', evidence, who, content, anchors, None)], None if version is None else {element_id: version}) as rows:
            kept = rows[element_id]
            conn.execute('INSERT INTO confirmation(element_id, confirmed_by, confirmed_by_user_id, proposed_by, confirmed_at, content_json, evidence_ref, dataset_versions_json, self_confirmed, snapshot_json)'
                         ' VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                         (element_id, kept['confirmed_by'], kept['confirmed_by_user_id'], kept['proposed_by'], kept['confirmed_at'], kept['content_json'], kept['evidence_ref'],
                          json.dumps(dataset_versions, ensure_ascii=False),
                          int(own or (kept['confirmed_by_user_id'] is not None and kept['confirmed_by_user_id'] == kept['proposed_by_user_id'])),
                          None if snapshot is None else json.dumps(snapshot, ensure_ascii=False)))
            if reads is not None:
                _set_deps(conn, element_id, reads)
    except StaleElement:
        raise TypeRefused(stale_note(), 409) from None


# --- what the pages read ------------------------------------------------------------------------------------------------------------------------

def _types_read(row: dict, conn=None) -> list[str]:
    """The ids of the object types an element is about (a type: itself; a relation: its two ends; a meaning, view or action: its type; a derived property: its
    type and every type its path reaches; a shared definition: every type that uses it, directly or through a shared property, which `conn` reads)."""
    if row['element_id'].startswith((VALUE_TYPE_PREFIX, SHARED_PREFIX)):
        return [type_id(t) for t in value_types.using_types(conn, row['element_id'])] if conn is not None else []
    content = _content(row) if row['content_json'] else {}
    if row['element_id'].startswith(DERIVED_PREFIX):
        return [type_id(t) for t in content['types']]
    if row['element_id'].startswith(PROFILE_PREFIX):   # an agent profile (agent_profiles): the types its scope names
        return [type_id(t) for t in content['scope']['types']]
    if row['element_id'].startswith('skill:'):   # a library skill (skill_library): its script reads, per run, what the runner may read; confirming it quotes no count
        return list(dict.fromkeys(type_id(t) for t in _function_types({'inputs': (content.get('script') or {}).get('inputs') or []})))
    if row['element_id'].startswith('function:'):   # a published function (published_functions): the types its inputs read
        return list(dict.fromkeys(type_id(t) for t in _function_types(content)))
    if row['element_id'].startswith('reqrule:'):   # a rule item (rule_items): its vocabulary and its state map
        return [type_id(content['vocabulary']), *([type_id(content['states']['type'])] if content.get('states') else [])]
    if row['element_id'].startswith('measure:') and content.get('type'):   # a measure (measures): every type its number is worked out over (_measure_types)
        return [type_id(t) for t in _measure_types(conn, content)]
    return ([type_id(content[e]) for e in ('from', 'to')] if row['element_id'].startswith(RELATION_PREFIX) else [type_id(content['type'])] if row['element_id'].startswith((ENUM_PREFIX, VIEW_PREFIX, ACTION_PREFIX))
            else [row['element_id']])


def _measure_types(conn, content: dict, seen: set | None = None) -> list[str]:
    """The English names of every type a measure's number is worked out over (read from `conn`; its own type alone without it): its type; the type each
    dimension reaches through a relation; the types its derived property's path walks; its view's type and the types the derived properties of the view's
    conditions walk; and, through every chain, the same of the two measures of a ratio. A row rule on any of them limits a reader of its whole-data value."""
    out = [content['type']]
    if conn is None:
        return out
    seen = set() if seen is None else seen
    def read(element_id):
        if element_id in seen:
            return None
        seen.add(element_id)
        row = element_row(conn, element_id)
        return _content(row) if row is not None and row['content_json'] else None
    def derived(type_english, english):
        found = read(f'{DERIVED_PREFIX}{type_english}:{english}')
        return list(found.get('types') or [found.get('type')]) if found else []
    for d in content.get('by') or []:
        if d.get('via'):
            r = read(f'{RELATION_PREFIX}{d["via"][0]}')
            if r is not None:
                out.append(r['to'] if r['from'] == content['type'] else r['from'])
    if content.get('derived'):
        out += derived(content['type'], content['derived'])
    if content.get('view'):
        view = read(f'{VIEW_PREFIX}{content["view"]}')
        if view is not None:
            out.append(view['type'])
            for d in view.get('derived') or []:
                out += derived(view['type'], d['property'])
    for part in (content.get('ratio') or {}).values():
        found = read(part)
        if found is not None and found.get('type'):
            out += _measure_types(conn, found, seen)
    return [t for t in dict.fromkeys(out) if t]


def _function_types(content: dict) -> list[str]:
    """The English names of the object types a function's inputs name: a type, a meaning's type (a view's type is checked where the function reads it)."""
    return [spec['type'] if 'type' in spec else spec['meanings']['type'] for spec in content.get('inputs') or [] if 'type' in spec or 'meanings' in spec]


def limited_on(conn, row: dict, person: dict | None) -> bool:
    """Whether a row rule limits this person to some of the rows of what the element is about: they do not see all the data, and what confirming a type, its
    meanings, a view or a relation quotes (counts of the whole data) is not theirs to read. An action's definition quotes no counts, nor does an agent profile
    or a function (published_functions: its runs read what each person may read)."""
    return not row['element_id'].startswith((ACTION_PREFIX, PROFILE_PREFIX, 'function:', 'skill:')) and any(restriction(conn, t, person) is not None or hidden_columns(conn, t, person) for t in _types_read(row, conn))   # a column kept from them: not all the data either


def row_ruled_on(conn, person: dict | None, types=(), elements=()) -> bool:
    """Whether a row rule limits this person on one of these object types (English names) or on a type one of these elements reads (_types_read: a derived
    property, every type its path reaches): a number worked out over them is over the person's rows, not the team's."""
    ids = [type_id(t) for t in types if isinstance(t, str) and t]
    for element_id in elements:
        row = element_row(conn, element_id) if isinstance(element_id, str) else None
        if row is not None and row['content_json']:
            ids += _types_read(row, conn)
    return any(restriction(conn, t, person) is not None for t in dict.fromkeys(ids))


def hidden_reason() -> str:
    return tr('原因里有全部数据的统计，你受行规则限制，看不到', 'The reason has statistics over all the data, which a row rule keeps you from seeing')


def reason_for(conn, row: dict, user: dict | None) -> tuple[str | None, str | None]:
    """(the reason an element needs another look or was sent back, as this person may read it; the words that stand in its place). The reason a changed dataset sends an element
    back for quotes counts of the whole data, which a person a row rule limits does not read: they see the cause word without the numbers."""
    if row['state'] not in ('needs_look', 'rejected'):
        return None, None
    if row['state'] == 'needs_look' and row['reason'] and limited_on(conn, row, user):
        return None, hidden_reason()
    return (_settled_since(conn, row) if row['state'] == 'needs_look' and row['reason'] else row['reason']), None


def _settled_since(conn, row: dict) -> str:
    """The reason as it reads now: each "它用的X需要再看（原因见…）" the store wrote when X went to needs_look says, once X has been confirmed again, who confirmed it
    and that this element still waits for its own confirmation. Only the words read on the pages change; the stored reason, the log and the graph's cause
    (which reads the stored sentence) stay as written."""
    reason = row['reason']
    reader = current()
    for (parent,) in conn.execute('SELECT depends_on FROM element_dep WHERE element_id = ? ORDER BY depends_on', (row['element_id'],)).fetchall():
        if not ((held := element_row(conn, parent)) and held['state'] == 'confirmed'):
            continue
        for written in ('zh', 'en'):   # the reason was stored in the language of whoever wrote it
            with speaking(written):
                said = tr(f'它用的{_label(conn, parent)}需要再看', f'It uses {_label(conn, parent)}, which needs review')
                tail = tr(r'(（原因见[^）]*）)?', r'( \(see the reason on [^)]*\))?')
            if said in reason:
                who = conn.execute('SELECT confirmed_by FROM confirmation WHERE element_id = ? ORDER BY id DESC LIMIT 1', (parent,)).fetchone()
                with speaking(reader):
                    now = tr(f'它用的{_label(conn, parent)}已经由 {who[0] if who and who[0] else "另一位"} 重新确认，这一项还要再确认一次',
                             f'It uses {_label(conn, parent)}, which {who[0] if who and who[0] else "someone else"} has confirmed again; this one still needs its own confirmation')
                reason = re.sub(re.escape(said) + tail, lambda _: now, reason)   # a function: names are text, not a replacement pattern
    return reason


def refuse_if_limited(conn, row: dict, user: dict | None) -> None:
    if limited_on(conn, row, user):
        raise TypeRefused(tr('你受行规则或列的限制，看不到全部数据：确认要对着全部数据看过才行，请让不受限制的建设者来确认', 'A row rule or a column limit keeps you from seeing all the data. Confirming needs a look at all of it, so ask a builder without the limit'), 403)


def _who_may_see(conn, row: dict) -> list[tuple[int, str]]:
    """(id, name) of the builders who may see what it is about and all of its data: who could confirm it, were none of them kept out by who they are."""
    types = _types_read(row, conn)
    return [(person, name) for person, name, role in conn.execute("SELECT id, display_name, role FROM user WHERE disabled = 0 AND role IN ('builder', 'admin') ORDER BY display_name")
            if all(can_access(conn, t, {'id': person, 'role': role}) for t in types) and not limited_on(conn, row, {'id': person, 'role': role})]


def confirmer_people(conn, row: dict) -> list[tuple[int, str]]:
    """(id, name) of the builders who may confirm it: while two-person is active, nobody who put it forward or changed it since it was last confirmed
    (workspace_store.may_confirm), and only people who may see what it is about, and all of its data."""
    return [(person, name) for person, name in _who_may_see(conn, row) if may_confirm(conn, row, person)]


def _confirmers(conn, row: dict, user: dict | None) -> tuple[bool, list[str]]:
    """(whether this person may confirm it now, the builders who may). A viewer never; while two-person is active, nobody who put it forward or changed it since it was
    last confirmed (workspace_store.may_confirm)."""
    others = [name for _, name in confirmer_people(conn, row)]
    if user is not None and user['role'] == 'viewer':
        return False, others
    return user is None or may_confirm(conn, row, user.get('id')), others


def held_note(conn, row: dict, free: list[str] | None = None) -> str | None:
    """The sentence a person who may not confirm it reads (refused, or shown no button): who changed it since it was last confirmed (or wrote it, when it never
    was) and the ways out: someone who did not change it confirms it (named, or said to be missing), or what it says is put back to the version last confirmed.
    None when two-person confirmation is not active, when it is not waiting, or when nobody but the one who put it forward is kept out of it (they read, as
    before, that they put it forward themselves and someone else confirms it)."""
    if row['state'] in ('confirmed', 'rejected') or not two_person(conn)['active']:
        return None
    held = barred(conn, row)
    if not held - {row.get('proposed_by_user_id')}:
        return None
    names = dict(conn.execute('SELECT id, display_name FROM user'))
    who = [names.get(p, str(p)) for p in sorted(held, key=lambda p: names.get(p, str(p)))]
    free = [name for _, name in confirmer_people(conn, row)] if free is None else free
    confirmed = conn.execute('SELECT 1 FROM confirmation WHERE element_id = ?', (row['element_id'],)).fetchone() is not None
    listed = tr('、', ', ').join(who)
    one = len(who) == 1
    if confirmed:
        said = tr(f'{listed} 在上次确认之后改过它（或提出了它），{"不能" if one else "都不能"}确认它', f'{listed} changed it since it was last confirmed (or put it forward), so they cannot confirm it')
    else:
        said = tr(f'{listed} 写过或改过它，还没有别人确认过，{"不能" if one else "都不能"}确认它', f'{listed} wrote or changed it and nobody else has confirmed it, so they cannot confirm it')
    other = tr('另一位' if one else '第三位', 'someone else' if one else 'a third person')
    if free:
        out = tr(f'请没有改过它的{other}来确认（可以确认的人：{tr("、", ", ").join(free)}）', f'ask {other} who did not change it to confirm it (who can: {", ".join(free)})')
    else:
        out = tr(f'请没有改过它的{other}来确认（现在没有这样的建设者，管理员可以把另一个人设为建设者）', f'ask {other} who did not change it to confirm it (there is no such builder now; an admin can give another person the builder role)')
    if confirmed and not row['element_id'].startswith(PIPELINE_PREFIX):   # a pipeline has no undo: words or steps put back are another change
        out += tr('，或把它改回上次确认的版本', ', or put back the version that was last confirmed')
    two = confirmed and not row['element_id'].startswith(PIPELINE_PREFIX)
    return tr(f'{said}。出路：{out}。', f'{said}. {"Ways out" if two else "The way out"}: {out}.')


def _state_view(conn, row: dict, user: dict | None, ahead: dict | None = None, saved_only: bool = False) -> dict:
    """The state of one element for a page: who put it forward, whether this person may confirm it, who could, the last confirmation, the reason it needs a look.
    A confirmed type whose value rules are not known to hold is shown as needing another look (presented_row), with nothing to confirm until it is judged."""
    row = presented_row(conn, row)
    waiting = row['state'] in WAITING or (row['state'] == 'needs_look' and row['element_id'].startswith((TYPE_PREFIX, RELATION_PREFIX, VIEW_PREFIX, ACTION_PREFIX, PIPELINE_PREFIX, DERIVED_PREFIX)))
    can, others = _confirmers(conn, row, user)
    meanings = _unconfirmed_meanings(conn, row['element_id']) if row['element_id'].startswith(TYPE_PREFIX) and waiting else []   # a type waits for its meanings first
    producers = unconfirmed_producers(conn, _content(row)['dataset']) if row['element_id'].startswith(TYPE_PREFIX) and waiting else []   # and for the pipeline that writes its data
    adopted = row['element_id'].startswith(TYPE_PREFIX) and bool(uses_of(_content(row)))
    shared = waiting_uses(conn, _content(row)) if adopted and waiting else []   # and for the shared definitions it uses
    if adopted:   # what is named: the uses of the columns this person may see (a column kept from them is not there for them, nor what it uses)
        kept = hidden_columns(conn, row['element_id'], user)
        seen = {**_content(row), 'properties': [p for p in _content(row)['properties'] if p['column'] not in kept]}
        adopted, named = bool(uses_of(seen)), [u for u in (waiting_uses(conn, seen) if waiting else []) if u in shared]
    blocked = meanings or producers or shared or (row['state'] == 'needs_look' and conn.execute(
        "SELECT 1 FROM element_dep d JOIN element_state s ON s.element_id = d.depends_on WHERE d.element_id = ? AND s.state = 'needs_look'", (row['element_id'],)).fetchone())
    last = conn.execute('SELECT confirmed_by, confirmed_at, dataset_versions_json, evidence_ref, self_confirmed FROM confirmation WHERE element_id = ? ORDER BY id DESC LIMIT 1',
                        (row['element_id'],)).fetchone()
    limited = limited_on(conn, row, user)
    problems = [*_type_problems(conn, _content(row), record=False, ahead=ahead, saved_only=saved_only)[0], *_citation_problems(conn, _content(row))] if waiting and can and not blocked and not limited and row['element_id'].startswith(TYPE_PREFIX) else []
    failing = bool(problems)   # confirming would be refused (confirm_element), or (saved_only) its rules are not counted on this version yet: not one to confirm now
    dataset = current_dataset(conn, _content(row)['dataset']) if problems else None
    unchecked = dataset is not None and problems == [unchecked_rules_text(dataset)]   # held out only because its rules wait to be counted
    reason, reason_hidden = reason_for(conn, row, user)
    return {'state': row['state'], 'version': row['version'], 'proposed_by': row['proposed_by'], 'drafted': _content(row).get('drafted'), 'reason': reason, 'reason_hidden': reason_hidden,
            'model_draft': row['state'] == 'proposed' and row['proposed_by'] is None, 'can_confirm': waiting and can and not blocked and not limited and not failing and not row.get('untrusted'), 'limited_by_rule': limited,
            'cause': row['cause'] if row['state'] == 'needs_look' else None, 'via': row['via'] if row['state'] == 'needs_look' else None,
            'stale_word': stale_word(row['cause'], row['via']) if row['state'] == 'needs_look' else None,
            'cause_word': CAUSE_WORDS.get(row['cause']) if row['state'] == 'needs_look' else None, 'pipelines_blocking': producers,
            'confirmers': others if waiting and not blocked else [], **({'shared_blocking': named} if adopted else {}),   # said only by a type that uses one
            'meanings_blocking': [c for c in meanings if c not in kept] if meanings and (kept := hidden_columns(conn, row['element_id'], user)) else meanings,   # a column kept from them is not named
            'confirmed_by': last[0] if last else None, 'confirmed_at': last[1] if last else None,
            'confirmed_on': json.loads(last[2]) if last else None, 'evidence': last[3] if last else None, 'written_at': row['confirmed_at'], **({'rules_unchecked': True} if unchecked else {}),
            **({'self_confirmed': True} if last and last[4] else {}),   # the last confirmation was the proposer's own: the page says so beside who confirmed
            'held': held_note(conn, row, others) if waiting else None}   # who changed it since it was last confirmed and the ways out, for a person who may not confirm it


def _visible(conn, row: dict, user: dict | None) -> bool:
    """A type nobody confirmed is for builders; a type with a list of people is for them (and admins) only (type_access). A viewer reads the state as presented
    (presented_row): a type whose value rules are not known to hold waits."""
    if user is not None and user['role'] == 'viewer' and presented_row(conn, row)['state'] != 'confirmed':
        return False
    return can_access(conn, row['element_id'], user)


def was_confirmed(conn, element_id: str) -> bool:
    return conn.execute('SELECT 1 FROM confirmation WHERE element_id = ?', (element_id,)).fetchone() is not None


def waiting_for_viewer(conn, row: dict | None, user: dict | None) -> bool:
    """A type a viewer is allowed to see that was confirmed once and now needs another look: it is not closed to them, it waits for a confirmer. They are shown
    that it waits and nothing of its definition or data (a type nobody ever confirmed, or one a list of people leaves them out of, is not this)."""
    return (row is not None and user is not None and user['role'] == 'viewer' and presented_row(conn, row)['state'] == 'needs_look' and row['element_id'].startswith(TYPE_PREFIX)
            and can_access(conn, row['element_id'], user) and was_confirmed(conn, row['element_id']))


def waiting_for(conn, row: dict, user: dict | None) -> list[str]:
    """The builders who could confirm it again, by name."""
    return _confirmers(conn, row, user)[1]


def _waiting_line(conn, row: dict, user: dict | None) -> dict:
    """What a viewer is told of a type that waits: its name and who it waits for, no counts, no dataset, no reason (it quotes the data)."""
    content = _content(row)
    return {'id': content['english_name'], 'name': content['name'], 'state': 'needs_look', 'waiting': True, 'waiting_for': waiting_for(conn, row, user)}


def visible_rows(conn, row: dict, dataset: dict, user: dict | None) -> int:
    """How many rows of the type this person sees: all of the dataset's, or the ones a row rule that names them keeps (row_rules)."""
    limit = restriction(conn, row['element_id'], user)
    return dataset['rows_stored'] if limit is None else len(reader_rows.rows(conn, dataset, reader_rows.reader_of(conn, user)))


def list_types(conn, user: dict | None) -> list[dict]:
    """Every object type as the list shows it, by English name. A viewer sees only the confirmed ones."""
    out = []
    for element_id, in conn.execute("SELECT element_id FROM element_state WHERE element_id LIKE 'objtype:%' ORDER BY element_id").fetchall():
        row = element_row(conn, element_id)
        if waiting_for_viewer(conn, row, user):
            out.append({**_waiting_line(conn, row, user), 'dataset': None, 'dataset_version': None, 'rows': None, 'meanings_waiting': 0})
            continue
        if not _visible(conn, row, user):
            continue
        content = _content(row)
        dataset = current_dataset(conn, content['dataset'])
        waiting = conn.execute("SELECT COUNT(*) FROM element_dep d JOIN element_state s ON s.element_id = d.depends_on WHERE d.element_id = ? AND d.depends_on LIKE 'enum:%' "
                               "AND s.state != 'confirmed'", (element_id,)).fetchone()[0]
        out.append({'id': content['english_name'], 'name': content['name'], 'dataset': content['dataset'], 'dataset_version': dataset['version'] if dataset else None,
                    'rows': visible_rows(conn, row, dataset, user) if dataset else None, 'meanings_waiting': waiting, **_state_view(conn, row, user, saved_only=True)})
    return out


def hidden_type_count(conn, user: dict | None) -> int:
    """How many types exist that this person cannot open because a list of people leaves them out (a draft a viewer may not see yet is not counted: it is not out yet;
    one that was confirmed and now needs a look is, since it was theirs to see). Only the number: the names are the list's own business."""
    return sum(1 for (element_id,) in conn.execute("SELECT element_id FROM element_state WHERE element_id LIKE 'objtype:%'").fetchall()
               if not can_access(conn, element_id, user)
               and not (user is not None and user['role'] == 'viewer' and element_row(conn, element_id)['state'] != 'confirmed' and not was_confirmed(conn, element_id)))


def _meaning_view(conn, content: dict, prop: dict, cols: dict, dataset: dict | None, user: dict | None) -> dict:
    """One code column: its values as the data has them now beside the meanings on file and the rows each had when they were confirmed, and the state."""
    row = element_row(conn, enum_id(content['english_name'], prop['column']))
    now = (cols.get(prop['column']) or {}).get('counts') or {}
    labels = {e['value']: e for e in (_content(row)['values'] if row and row['content_json'] else [])}
    was = json.loads(row['anchors_json'])['counts'] if row and row['anchors_json'] else {}
    limited = restriction(conn, type_id(content['english_name']), user) is not None
    if limited:   # no per-value counts and no list of the values the whole data holds: only the meanings on file
        values = [{'value': v, 'label': labels[v]['label'], 'description': labels[v]['description'], 'rows': None, 'rows_at_confirmation': None, 'in_data': True} for v in _by_value(labels)]
    else:
        values = [{'value': v, 'label': labels[v]['label'] if v in labels else '', 'description': labels[v]['description'] if v in labels else '',
                   'rows': now.get(v), 'rows_at_confirmation': was.get(v), 'in_data': v in now} for v in _by_value({*now, *labels})]
    values = [other_names.put(e, other_names.of(labels.get(e['value']))) for e in values]   # a meaning's other names, when it has some
    return {'column': prop['column'], 'values': values, 'seen': None if limited else seen_of_meaning(dataset, cols.get(prop['column'])),
            **({'limited_note': limited_note()} if limited else {}), **(_state_view(conn, row, user) if row else {'state': None, 'can_confirm': False})}


def type_page(conn, english_name: str, user: dict | None) -> dict:
    """What the type's page is sent: a viewer's waiting type says so and nothing more; everything else is type_detail. (The objects, log, views and the rest keep
    asking type_detail, which refuses a type a viewer may not read.)"""
    if element_row(conn, type_id(str(english_name))) is not None:
        settle_rules(conn, [type_id(str(english_name))])   # a confirmed type whose rules were never counted on its data is not shown as holding
    row = element_row(conn, type_id(str(english_name)))
    return _waiting_line(conn, row, user) if waiting_for_viewer(conn, row, user) else type_detail(conn, english_name, user)


def _columns_read(conn, row: dict, dataset: dict | None, cols: dict, user: dict | None) -> dict:
    """The dataset's columns ({name: {'type', 'counts'}}) as this person reads them: the stored profile (every row), or, to a person a row rule limits, the type
    each column reads as and the values it holds worked out over their rows. Whether a column has few enough values to be a code column, or reads as a
    number, depends on every value it holds: one only hidden rows hold would tell them of those rows."""
    limit = restriction(conn, row['element_id'], user)
    if limit is None or dataset is None:
        return cols
    mine = [r for _, r in reader_rows.rows(conn, dataset, reader_rows.reader_of(conn, user))]   # without the columns kept from them, which the page leaves out
    out = {}
    for name in cols:
        said = _describe([r.get(name) for r in mine])
        out[name] = {'type': said['inferred_type'], 'counts': json.loads(said['value_counts_json']) if said['value_counts_json'] else None}
    return out


def type_detail(conn, english_name: str, user: dict | None) -> dict:
    row = _type_row(conn, english_name, user)
    content = _content(row)
    hidden = hidden_columns(conn, row['element_id'], user)   # kept from this person: for them the type has no such property, and the dataset's list leaves it out
    content = {**content, 'properties': [p for p in content['properties'] if p['column'] not in hidden]}
    dataset = current_dataset(conn, content['dataset'])
    cols = dataset_columns(conn, dataset['id']) if dataset else {}
    unsent = hidden_values(conn, row['element_id'])
    fanned = fan_marks(conn, dataset['id'], reader_rows.reader_of(conn, user)) if dataset else set()   # over their rows, when a row rule limits them
    props = [{**p, 'key': p['column'] in content['key'], 'hide_values': p['column'] in unsent, 'fan': fan_note() if p['column'] in fanned else None, 'meanings': _meaning_view(conn, content, p, cols, dataset, user) if p['enum'] else None,
              **({'unit': unit} if (unit := value_types.unit_of(conn, p)) else {})} for p in content['properties']]   # a unit from the value type it uses, only then
    limited = restriction(conn, row['element_id'], user) is not None
    whole = _whole_pass(conn, _content(row), dataset) if not limited and not hidden else None   # one pass serves both what the page lists and whether it can be confirmed
    if whole is not None:
        keep_count(conn, row['element_id'], _content(row), whole)   # so the reads made on every page know it from now on
    rules = rules_readout(conn, row['element_id'], _content(row), dataset, user, whole)   # none on a column kept from them, counted on their rows
    conflicts = _conflicts(conn, row['element_id'], _content(row), user)
    from ontology_poc_generator.derived_properties import limited_reads   # derived_properties reads this module: imported here, where it is used
    return {'id': content['english_name'], 'name': content['name'], **({'other_names': other_names.of(content)} if other_names.of(content) else {}), 'description': content['description'], 'dataset': content['dataset'], 'limited_reads': limited_reads(conn, english_name, user),
            'dataset_version': dataset['version'] if dataset else None, 'rows': visible_rows(conn, row, dataset, user) if dataset else None, 'rows_limited': limited,
            **({'limited_note': limited_note()} if limited else {}), 'seen': None if limited else seen_of_type(dataset), 'key': content['key'],
            'properties': props, 'visible_to': None if user is not None and user['role'] == 'viewer' else visible_to(conn, row['element_id']), **_state_view(conn, row, user, whole),
            'columns': [{'name': n, 'type': c['type'], 'enum_candidate': bool(c['counts']) and c['type'] in CODE_TYPES} for n, c in _columns_read(conn, row, dataset, cols, user).items() if n not in hidden],
            'columns_kept': len(hidden), **({'rules': rules, 'rules_note': rules_note(any(r.get('report_only') for r in rules))} if rules else {}), **({'conflicts': conflicts} if conflicts else {})}


def _conflicts(conn, element_id: str, content: dict, user: dict | None) -> list[dict]:
    """The conflicts among the type's conditional rules as this person may read them (cited_rules.findings); nothing for a type with fewer than two of them."""
    if sum(1 for r in content.get('rules') or [] if r['check'] == 'when') < 2:
        return []
    from ontology_poc_generator.cited_rules import findings   # cited_rules reads this module
    return findings(conn, element_id, content, user)


def _later(read):
    """The rows read() gives, its query run only when the first is asked for: an open read of the table would stop what runs before then (the derived
    properties drop the temporary tables they work in: derived_properties._tables)."""
    yield from read()


def type_objects(conn, english_name: str, page: int | None, user: dict | None, bound=None, detail: dict | None = None) -> dict:
    """The rows of the type's dataset (its current version) as objects: the key and the properties, one page, with how each code column's meanings stand.
    page None: every row this person may read, as one page (a download: downloads.type_file), after `bound` was given their count and did not refuse it;
    'rows' is then read one at a time as the caller goes through it, once, inside the caller's read transaction.
    `detail`: type_detail's, when the caller read it already."""
    detail = detail or type_detail(conn, english_name, user)
    dataset = current_dataset(conn, detail['dataset'])
    if dataset is None:
        raise TypeRefused(tr(f'数据集“{detail["dataset"]}”已经不在了', f'The dataset "{detail["dataset"]}" is gone'), 409)
    present = dataset_columns(conn, dataset['id'])
    gone = [p['column'] for p in detail['properties'] if p['column'] not in present]
    if gone:   # an unknown column in double quotes would be read by SQLite as the text of its name
        raise TypeRefused(tr(f'{dataset["name"]} 第 {dataset["version"]} 版里没有这些列了：{tr("、", ", ").join(gone)}', f'{dataset["name"]} version {dataset["version"]} no longer has these columns: {", ".join(gone)}'), 409)
    limit = restriction(conn, type_id(english_name), user)
    reading = reader_rows.reader_of(conn, user).limit(conn, dataset['name'])   # the rows this person reads (reader_rows), under their marker
    mark = reader_rows.reader_marker(dataset, reading)
    q = lambda name: '"' + name.replace('"', '""') + '"'
    every = page is None
    row = table_row(conn, q(dataset['table_name']))
    select = f'SELECT {row}, {", ".join(q(p["column"]) for p in detail["properties"])} FROM {q(dataset["table_name"])} {mark} ORDER BY {row}'
    if limit is None:
        total = dataset['rows_stored']
        if bound is not None:
            bound(total)
        pages = 1 if every else max(1, -(-total // OBJECT_PAGE))
        page = 1 if every else min(max(page, 1), pages)
        if every:   # read as the file is written, one row at a time: (number, values)
            shown = _later(lambda: ((r[0], r[1:]) for r in conn.execute(select)))
        else:
            shown = [(r[0], r[1:]) for r in conn.execute(select + f' LIMIT {OBJECT_PAGE} OFFSET {(page - 1) * OBJECT_PAGE}')]
    elif every:   # every row the rule keeps: counted in one pass, then read again as the file is written (the same snapshot: downloads.read_once)
        rule, params = reader_rows.where(conn, dataset, reader_rows.reader_of(conn, user), list(present), q)   # by row number, as the derived values are keyed
        total = conn.execute(f'SELECT COUNT(*) FROM {q(dataset["table_name"])} WHERE {rule}', params).fetchone()[0]
        if bound is not None:
            bound(total)
        pages = page = 1
        mine = f'SELECT {row}, {", ".join(q(p["column"]) for p in detail["properties"])} FROM {q(dataset["table_name"])} WHERE {rule} ORDER BY {row}'
        shown = _later(lambda: ((r[0], r[1:]) for r in conn.execute(mine, params)))
    else:   # a row rule names this person (or none does): only the rows it keeps, paged here
        kept = reader_rows.rows(conn, dataset, reader_rows.reader_of(conn, user))
        total = len(kept)
        if bound is not None:
            bound(total)
        pages = max(1, -(-total // OBJECT_PAGE))
        page = min(max(page, 1), pages)
        shown = [(i, [r.get(p['column']) for p in detail['properties']]) for i, r in kept[(page - 1) * OBJECT_PAGE:page * OBJECT_PAGE]]
    from ontology_poc_generator import derived_properties, query_sql   # both read this module: imported here, where they are used
    if every or not query_sql.ON:
        derived = derived_properties.confirmed_columns(conn, english_name, user)   # their values come first, tagged 派生 (those not yet confirmed last, and only for builders), over the rows this person may read
        rows = ([*(d['values'].get(n) for d in derived), *values] for n, values in shown)
    else:   # a page: a per-row formula worked out on the page's rows only, in one statement under the reader's rule (derived_columns, column_sql)
        from ontology_poc_generator.row_sql import inline   # as above
        guard = {}
        rule, params = reader_rows.where(conn, dataset, reader_rows.reader_of(conn, user), list(present), q)   # the rows this person reads, under their marker
        held = lambda: guard.setdefault('sql', (inline(conn, rule, params) or False) if reading.clauses is not None else None)   # once a formula needs it
        derived = derived_properties.derived_columns(conn, english_name, user, held, {p['column'] for p in detail['properties']})
        formulas = [d for d in derived if 'sql' in d]
        worked = {}
        if formulas and shown:
            derived_properties.register_text(conn)
            columns = ', '.join(derived_properties.column_sql(d, guard.get('sql')) for d in formulas)
            for r in conn.execute(f'SELECT {row}, {columns} FROM {q(dataset["table_name"])} WHERE ({rule}) AND {row} IN (SELECT value FROM json_each(?))',
                                  [*params, json.dumps([n for n, _ in shown])]):
                worked[r[0]] = dict(zip((d['id'] for d in formulas), r[1:]))
        rows = [[*((worked.get(n) or {}).get(d['id']) if 'sql' in d else d['values'].get(n) for d in derived), *values] for n, values in shown]
    rows = rows if every else list(rows)   # a download writes the rows as they are read, never holding them all
    enums = {p['column']: {'state': p['meanings']['state'], 'labels': {v['value']: v['label'] for v in p['meanings']['values'] if v['label']}}
             for p in detail['properties'] if p['meanings']}
    model = set(model_written_columns(conn, dataset['id']))   # columns of the dataset that hold what a model wrote: each cell of them is labelled (check D-1)
    return {'columns': [{'column': f'derived:{d["english_name"]}', 'name': d['name'], 'type': d['output_type'], 'key': False, 'derived': True, 'confirmed': d['confirmed'], 'says': d['says'],
                         **({'ai_generated': True, 'model_written': True} if d.get('ai_generated') else {})} for d in derived]
            + [{'column': p['column'], 'name': p['name'], 'type': p['type'], 'key': p['key'], **({'model_written': True} if p['column'] in model else {})} for p in detail['properties']],
            'rows': rows, 'total': total,
            'page': page, 'pages': pages, 'limit': OBJECT_PAGE, 'dataset': detail['dataset'], 'dataset_version': dataset['version'], 'enums': enums, 'rows_limited': limit is not None}


def type_log(conn, english_name: str, user: dict | None) -> list[dict]:
    """What happened to a type, to the meanings of its code columns and to the dataset it reads, newest first: time, who, what, and for a move to
    needs_look the reason and whose upload it was."""
    detail = type_detail(conn, english_name, user)
    only_confirmed = " AND state = 'confirmed'" if user is not None and user['role'] == 'viewer' else ''   # a viewer reads nothing of a view nobody confirmed
    views = [e for (e,) in conn.execute(f"SELECT element_id FROM element_state WHERE element_id LIKE 'objview:%' AND json_extract(content_json, '$.type') = ?{only_confirmed}", (english_name,))]
    actions = [] if user is not None and user['role'] == 'viewer' else [e for (e,) in conn.execute("SELECT element_id FROM element_state WHERE element_id LIKE 'objaction:%' AND json_extract(content_json, '$.type') = ?", (english_name,))]
    derived = [e for (e,) in conn.execute(f"SELECT element_id FROM element_state WHERE element_id LIKE 'derived:%' AND json_extract(content_json, '$.type') = ?{only_confirmed}", (english_name,))]
    entries = log_entries(conn, [type_id(english_name), *(enum_id(english_name, p['column']) for p in detail['properties'] if p['meanings']), *views, *actions, *derived, f'dataset:{detail["dataset"]}'], user)
    if restriction(conn, type_id(english_name), user) is None:
        return entries
    # a row rule limits this person: an import line says which version came in, not how many rows the whole file held (rows they may not see are in that count)
    return [{**e, 'change': e['change'].split(':', 1)[0], 'text': e['text'].split(':', 1)[0]} if e['element'] == 'dataset' and e['change'].startswith('import v') else e for e in entries]


def _action_line_readable(conn, element: str, after: dict, user: dict | None, cache: dict | None = None) -> bool:
    """Whether this person may read a log line of an action: it quotes the object it is about (its key, before and after values, the reason), so a person a row
    rule limits reads it only when the row is one they may read. The row is the record's, or for an attempt with no record the one its key names; a line whose
    row cannot be found is not shown to them."""
    rec = after.get('record')
    if rec is None and (after.get('batch') is not None or after.get('keys') is not None):   # a batch's own line, or a refused batch's: for who reads every object it names
        from ontology_poc_generator.action_batches import line_readable   # it reads this module
        return line_readable(conn, element, after, user)
    if rec is not None:
        found = conn.execute('SELECT type_id, key_json, op, steps_json, state FROM action_record WHERE id = ?', (rec,)).fetchone()
        tid, key = (found[0], json.loads(found[1])) if found else (None, None)
        if found is not None and found[2] == 'chain':   # a chain's lines quote every object its steps reach (a created one, until approved, as it would be)
            from ontology_poc_generator.object_actions import chain_readable   # object_actions reads this module
            if not found[3] or not chain_readable(conn, json.loads(found[3])['steps'], user, found[4] == 'approved'):
                return False
    else:
        action = element_row(conn, element)
        tid, key = (type_id(_content(action)['type']) if action else None), (after.get('attempt') or {}).get('key')
    limit = restriction(conn, tid, user) if tid else None
    if limit is None:
        return True
    t = _content(element_row(conn, tid))
    dataset = current_dataset(conn, t['dataset'])
    if dataset is None or not isinstance(key, dict) or set(key) != set(t['key']) or not all(isinstance(v, (str, int, float)) and not isinstance(v, bool) for v in key.values()):
        return False
    wanted = tuple(_canonical(str(key[c])) for c in t['key'])
    reading = reader_rows.reader_of(conn, user).limit(conn, dataset['name'])   # the rows this person reads (reader_rows), their key columns included
    rows = lambda: each_record(conn, dataset, reader_rows.reader_marker(dataset, reading))
    if cache is None:
        return any(keeps(r, reading.clauses) for r in rows() if _key_of(r, t['key']) == wanted)
    if tid not in cache:   # one read of the reader's rows of the type per listing: the keys they hold
        cache[tid] = {_key_of(r, t['key']) for r in rows() if keeps(r, reading.clauses)}
    return wanted in cache[tid]


def _group_text(before: str | None, after: str | None) -> str:
    """A line of a type's log for a move between groups (type_groups): the group before and after, or none."""
    none = tr('（没有）', '(none)')
    return tr(f'分组：{before or none} → {after or none}', f'Group: {before or none} → {after or none}')


def line_view(conn, line: tuple, user: dict | None, caches: dict) -> dict | None:
    """One log line about an element (time, who, element_id, change, before_json, after_json, via_token) as the element pages show it to `user`, or None when it
    is not theirs to read: a line of an element that reads a column kept from them, a column's access or privacy change on a column hidden from them, an action
    line about a row a row rule keeps from them. A reason that quotes counts of the whole data is swapped for hidden_reason(). The caller has checked that this
    person may read the element (the element pages; audit_log.ELEMENT_READERS). `caches`: one dict per listing, shared by its lines."""
    at, who, element, change, before, after, via_token = line
    limited, kept_from, hidden_of = caches.setdefault('limited', {}), caches.setdefault('kept_from', {}), caches.setdefault('hidden_of', {})
    hidden = lambda element: hidden_of.setdefault(element, hidden_columns(conn, element, user))
    after = json.loads(after) if after else {}
    if after.get('admins_only') and not (user is None or user['role'] == 'admin'):   # an approval held for its submitter (object_actions._held): an admin's to read
        return None
    if element not in kept_from:   # a meaning, view, relation, derived property or action that reads a column kept from this person: none of its lines
        kept_from[element] = element.startswith((ENUM_PREFIX, VIEW_PREFIX, RELATION_PREFIX, DERIVED_PREFIX, ACTION_PREFIX)) and reads_hidden(conn, element, user)
    if kept_from[element] or (change in ('values_privacy_changed', 'column_access_changed') and after.get('column') in hidden(element)):
        return None
    if change == 'needs_look' and after.get('cites'):   # a move a citation caused: the reason that names the document, to whoever may read it
        from ontology_poc_generator.cited_rules import may_read_cited   # cited_rules reads this module
        if may_read_cited(conn, user, after['cites']):
            after = {**after, 'reason': after['cited_reason']}
    if change == 'needs_look' and after.get('reason'):   # a reason that quotes counts of the whole data
        if element not in limited:
            held = element_row(conn, element)
            limited[element] = held is not None and held['content_json'] is not None and limited_on(conn, held, user)
        if limited[element]:
            after = {**after, 'reason': hidden_reason()}
    if change.startswith('action_') and not _action_line_readable(conn, element, after, user, caches.setdefault('actions', {})):
        return None
    if change == 'notify_changed' and after.get('conditions'):   # a condition reading a column or rows kept from this person: the line without it
        from ontology_poc_generator.notices import notify_line_readable   # notices reads this module
        if not notify_line_readable(conn, element, after, user):
            after = {**after, 'summary': tr('改了批准后通知谁和何时通知（有一个你看不到的条件）', "Changed who is notified after approval and when (with a condition you can't see)")}
    kind = ('dataset' if element.startswith('dataset:') else 'meaning' if element.startswith(ENUM_PREFIX) else 'relation' if element.startswith(RELATION_PREFIX)
            else 'view' if element.startswith(VIEW_PREFIX) else 'derived' if element.startswith(DERIVED_PREFIX) else 'action' if element.startswith(ACTION_PREFIX) else 'memory' if element.startswith(('memory:', 'memory_setting:')) else 'pipeline' if element.startswith(PIPELINE_PREFIX) else 'type')
    return {'at': at, 'who': who, 'with_token': via_token, 'element': kind, 'column': element.split(':', 2)[2] if kind == 'meaning' else None, 'change': change,
            'record': after.get('record') if change.startswith('action_') else None,
            'from': (json.loads(before) if before else {}).get('state'), 'to': after.get('state'), 'reason': after.get('reason'),
            'caused_by': after.get('caused_by'), 'self_confirmed': bool(after.get('self_confirmed')),
            'visible_to': after.get('visible_to') if change == 'access_changed' else None,
            'text': after.get('name') if change == 'edited' else (after.get('reverse_name') or tr('（没有）', '(none)')) if change == 'reverse_named' else (after.get('link_default') or tr('（没有）', '(none)')) if change == 'link_default_set' else change if kind == 'dataset' else tr('、', ', ').join(c for c in after['columns'] if c not in hidden(element)) or tr('你看不到的列', 'columns you cannot see') if change == 'meanings_retired'
            else after.get('text') if change.startswith('action_') or change == 'confirmed_together' else after.get('summary') if change in ('row_rules_changed', 'notify_changed', 'notify_resend', 'notify_test')
            else tr(f'{after["column"]}：{"不再" if after["hide_values"] else "重新"}把取值发给模型', f'{after["column"]}: values are {"no longer" if after["hide_values"] else "again"} sent to the model') if change == 'values_privacy_changed'
            else tr(f'{after["column"]}：{"所有人都能看" if after["visible_to"] == "everyone" else "只给 " + tr("、", ", ").join(after["visible_to"]) + " 看（还有管理员）" if after["visible_to"] else "只有管理员能看"}', f'{after["column"]}: {"everyone can see it" if after["visible_to"] == "everyone" else "only " + ", ".join(after["visible_to"]) + " (and admins) can see it" if after["visible_to"] else "only admins can see it"}') if change == 'column_access_changed'
            else tr(f'第 {after["run"]} 次运行，写了 {tr("、", ", ").join(after["outputs"]) or "没有数据集"}', f'Run {after["run"]} wrote {", ".join(after["outputs"]) or "no datasets"}') if change == 'run'
            else tr(f'第 {after["run"]} 次运行失败：{after["error"]}', f'Run {after["run"]} failed: {after["error"]}') if change == 'run_failed'
            else _group_text((json.loads(before) if before else {}).get('group'), after.get('group')) if change == 'group_changed' else None}


def log_entries(conn, ids: list[str], user: dict | None = None) -> list[dict]:
    """The log lines about these elements, newest first (the caller has checked that this person may read them), each as line_view shows it; a line it leaves
    out is not there. `with_token` is the label of the token a line was written with ('' for one without a label), None when a person did it."""
    caches = {}
    out = (line_view(conn, line, user, caches) for line in conn.execute(
        f'SELECT time, who, element_id, change, before_json, after_json, via_token FROM log WHERE element_id IN ({",".join("?" * len(ids))}) ORDER BY time DESC, rowid DESC', ids))
    return [line for line in out if line is not None]
