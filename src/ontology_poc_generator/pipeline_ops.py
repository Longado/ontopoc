"""The operators of a transform step. An operator is plain data ({"op": "filter", "where": {...}}); compile_op checks it against the columns it reads
(OpError, in plain Chinese, names the operator and the column that is wrong) and returns what the engine runs: the columns it leaves, one SELECT over the
table before it with its bound parameters, and `measure`, which after the run says what the operator did to the rows (rows affected, rows dropped and why,
values that could not be converted). Nothing is silently lost: a row dropped because a condition was empty is counted apart from one dropped because it
was false, a value that cannot be converted is counted and listed, a code that no label was written for is counted.

A column is {'name', 'type'} with, where it has them, 'origin' ("dataset.column", which is how a code column is recognised after a join), 'badge' ('new' or
'replaced' in the transform that made it), 'hidden' (the row-identity columns a join adds so that a later sum can say what it counted twice; no person writes them
and no output carries them) and 'fan' (the hidden columns that identify the source row of this column's value). Two more say whether a figure was copied onto
several rows: 'rep', the join sides (the names of their hidden columns, or UPSTREAM:<pipeline> for a column an earlier pipeline marked) whose rows this value was
copied from, which every column made from it inherits (carry); and 'key_of', on a column that holds a side's join key, [side, which pair of the join's `on`, how
many pairs]. Whether a side's rows are still copied is measured, not inferred from the kind of step: while its hidden row column is there, the run counts it again
(pipelines._repeated); an aggregate, which loses it, turns each side into a side of its own (`<side>@<table>><column>`) whose state the run settles as the
aggregate runs (`resolve`): copied, unless no row of the side was copied in its input, or it is grouped by exactly that side's join key, measured unique on that
side, with min, max or count distinct.
"""
from __future__ import annotations

from datetime import datetime, timezone
import difflib
import json
import re

from ontology_poc_generator.pipeline_expr import COLUMN_TYPE, EXPR_TYPE, NUMBER_TYPES, TYPE_WORD, WordMap, compile_expression, error_condition
from ontology_poc_generator.pipeline_funcs import format_regex, json_path, split_cell
from ontology_poc_generator.lang import tr
from ontology_poc_generator.sql_names import free_name, row_name, table_row

MAX_OPERATORS = 30
MAX_GROUP_DEPTH, MAX_CONDITIONS, MAX_LIST = 5, 50, 500
EXAMPLES = 20
NAME_LIMIT = 60
CMPS = {'eq': '=', 'ne': '<>', 'gt': '>', 'lt': '<', 'ge': '>=', 'le': '<='}
AGGREGATIONS = WordMap({'sum': ('求和', 'Sum'), 'count': ('计数', 'Count'), 'count_distinct': ('去重计数', 'Count distinct'), 'avg': ('平均', 'Average'), 'min': ('最小', 'Min'), 'max': ('最大', 'Max'), 'median': ('中位数', 'Median'),
                        'p25': ('P25', 'P25'), 'p75': ('P75', 'P75')})
NUMERIC_ONLY = ('sum', 'avg', 'median', 'p25', 'p75')
PERCENTILE = {'median': 0.5, 'p25': 0.25, 'p75': 0.75}
CAST_TYPES = WordMap({'date': ('日期', 'Date'), 'datetime': ('日期时间', 'Date and time'), 'decimal': ('小数', 'Decimal'), 'integer': ('整数', 'Whole number'), 'boolean': ('是否', 'Yes/no')})
_CATALOG = [   # what the operator picker lists: id, name, category, what it does (each as (中文, English))
    ('filter', ('数据过滤', 'Filter'), ('常用', 'Common'), ('按条件留下行；条件为假和条件为空删掉的行分开数', 'Keep the rows that meet a condition; rows dropped because the condition was false and because it was empty are counted apart')),
    ('fill_null', ('空值替换', 'Fill empty values'), ('清洗', 'Clean'), ('把空值换成常量、另一列或表达式算出的值', 'Replace empty values with a constant, another column or the result of an expression')),
    ('text_clean', ('文本清理', 'Clean text'), ('文本', 'Text'), ('去空格、合并空白、替换文字、统一大小写', 'Trim spaces, merge whitespace, replace text, unify case')),
    ('cast', ('字段转换', 'Convert type'), ('类型', 'Type'), ('转成日期、时间、小数、整数、是否；转不了的行数和清单都给出', 'Convert to date, date and time, decimal, whole number or yes/no; the count and list of rows that cannot be converted are given')),
    ('calc', ('计算列', 'Calculated column'), ('数值', 'Numbers'), ('用表达式加一列，或替换一列；可以先试算', 'Add a column with an expression, or replace one; you can try it first')),
    ('aggregate', ('分组统计', 'Group and calculate'), ('汇总', 'Summarize'), ('按几列分组，求和、计数、平均、中位数等，空值不计入', 'Group by some columns and take sums, counts, averages, medians and so on; empty values are not counted')),
    ('dedupe', ('排重', 'Remove duplicates'), ('清洗', 'Clean'), ('按主键去重，保留第一条或最后一条（要指定排序的列）', 'Remove duplicates by key, keeping the first or last row (name the column to order by)')),
    ('label', ('打标签', 'Add labels'), ('常用', 'Common'), ('把代码换成含义（读已确认的含义，或自己写对照表）', 'Replace codes with meanings (read the confirmed meanings, or write your own mapping)')),
    ('extract', ('拆分取段', 'Extract part'), ('文本', 'Text'), ('按原样的分隔符把文本拆开，取其中一段放进新列；没有分隔符的行留空，并数出来', 'Split text on a separator taken literally and put one part into a new column; rows without the separator are left empty and counted')),
    ('split_rows', ('拆成多行', 'Split into rows'), ('文本', 'Text'), ('一格里有几个值时，按原样的分隔符拆开，每个值一行，别的列照抄；多出的行数和拆开的格数都数出来', 'Split a cell that holds several values on a separator taken literally, one row per value, the other columns copied; the rows added and the cells split are counted')),
    ('latest', ('每组最新一行', 'Latest row per group'), ('清洗', 'Clean'), ('按几列分组，每组留排序列最大的一行；并列时留表里后面的一行，并列的组和行都数出来', 'Group by some columns and keep the row with the greatest value of the order column; a tie keeps the row later in the table, and the tied groups and rows are counted')),
    ('split_columns', ('拆成多列', 'Split into columns'), ('文本', 'Text'), ('按原样的分隔符或固定宽度把文本拆成几列；段数太少或太多的行都数出来并列出', 'Split text into several columns on a separator taken literally or at fixed widths; rows with too few or too many parts are counted and listed')),
    ('select_columns', ('选列改名', 'Choose and rename columns'), ('常用', 'Common'), ('留下哪些列、按什么顺序、叫什么名字；没留下的列之后的步骤读不到', 'Which columns to keep, in what order and under what names; a column not kept cannot be read by later steps')),
    ('json_extract', ('取 JSON 字段', 'Extract a JSON field'), ('文本', 'Text'), ('按路径（例如 $.a.b）从 JSON 文本里取一个值放进新列；不是 JSON 的单元格和找不到路径的行都数出来并列出', 'Take one value from JSON text by a path (such as $.a.b) into a new column; cells that are not JSON and rows where the path finds nothing are counted and listed')),
    ('json_explode', ('JSON 数组拆成多行', 'JSON array into rows'), ('文本', 'Text'), ('把 JSON 数组的每一项拆成一行，别的列照抄；多出的行、不是 JSON 的单元格、空数组都数出来', 'One row per item of a JSON array, the other columns copied; the rows added, the cells that are not JSON and the empty arrays are counted')),
    ('constant', ('插入常量', 'Insert a constant'), ('常用', 'Common'), ('加一列运行的时间（每次运行都不同，记下是哪次运行）或行号', 'Add a column holding the time of the run (different on every run; which run is recorded) or a row number'))]


class _Catalog:
    """CATALOG iterates as (id, name, category, what it does) in the language of the request."""
    def __iter__(self):
        for key, name, category, what in _CATALOG:
            yield key, tr(*name), tr(*category), tr(*what)


CATALOG = _Catalog()


class OpError(ValueError):
    """An operator that cannot be run, in the words the person reads."""


def _q(name: str) -> str:
    return '"' + str(name).replace('"', '""') + '"'


def new_context(meanings: dict | None = None, codes=frozenset(), unsent=frozenset(), ai=frozenset(), fan=frozenset()) -> dict:
    """What the operators may ask the workspace: meanings {"dataset.column": {label: [codes]}} (confirmed ones only), codes {"dataset.column"} (columns that are
    code lists, confirmed or not), unsent {"dataset.column"} (columns whose values a builder keeps from the model, or that a pipeline wrote from such columns), ai
    {"dataset.column"} (columns a pipeline wrote from what a model answered), fan {"dataset.column": the pipeline whose join repeated it} (columns of the current version
of a dataset a pipeline wrote from a figure a join repeated), and `used`, which the operators fill with the meanings they read."""
    return {'meanings': meanings or {}, 'codes': set(codes), 'unsent': set(unsent), 'ai': set(ai), 'fan': dict(fan) if isinstance(fan, dict) else dict.fromkeys(fan),
            'used': set()}


FLAGS = ('unsent', 'ai')   # what a column made from other columns inherits: not to be sent to the model, written by the model


UPSTREAM = '__upstream'   # in `fan_agg`: the column was already worked out over a repeated join in the pipeline that wrote its dataset; in `rep`, UPSTREAM:<that pipeline>
SURVIVE_REPEATS = ('min', 'max', 'count_distinct')   # what a copy of a row does not change, inside one group


def carry(*sources: dict) -> dict:
    """The marks a column made from these columns inherits: the flags of FLAGS, `fan_agg`, the names of the aggregations (over a column a join repeated) it comes from
    (which of them really counted a row twice is known only once the run has measured it), and `rep`, the join sides whose rows its value was copied from."""
    aggs = sorted({n for c in sources for n in c.get('fan_agg', ())})
    reps = sorted({t for c in sources for t in c.get('rep', ())})
    return {**{k: True for k in FLAGS if any(c.get(k) for c in sources)}, **({'fan_agg': aggs} if aggs else {}), **({'rep': reps} if reps else {})}


def exact_key(group_cols: list[dict], side: str) -> bool:
    """Whether these columns are exactly that side's join key: every pair of its `on`, and nothing else."""
    pairs = {(pair, n) for c in group_cols for s_, pair, n in c.get('key_of', ()) if s_ == side}
    n = next(iter(pairs))[1] if pairs else 0
    return bool(pairs) and len(group_cols) == n and {pair for pair, _ in pairs} == set(range(n)) and all(any(s_ == side for s_, _, _ in c.get('key_of', ())) for c in group_cols)


def live(side: str) -> bool:
    """A side measured on its hidden row column (not an aggregate's settled side, not a mark from an earlier pipeline)."""
    return '@' not in side and not side.startswith(f'{UPSTREAM}:')


def visible(columns: list[dict]) -> list[dict]:
    return [c for c in columns if not c.get('hidden')]


def _by_name(columns: list[dict]) -> dict[str, dict]:
    return {c['name']: c for c in visible(columns)}


def _col(columns: list[dict], name, label: str, what: str | None = None) -> dict:
    what = what or tr('列', 'column')
    found = _by_name(columns).get(name) if isinstance(name, str) else None
    if found is None:
        if name in (None, ''):
            raise OpError(tr(f'{label}：没选{what}', f'{label}: {what} not chosen'))
        near = difflib.get_close_matches(str(name), list(_by_name(columns)), n=3, cutoff=0.5)
        raise OpError(tr(f'{label}：没有{what}「{name}」', f'{label}: no {what} "{name}"') + (tr(f'，是不是{"、".join(f"「{n}」" for n in near)}？', f'. Did you mean {", ".join(chr(34) + n + chr(34) for n in near)}?') if near else ''))
    return found


def _cols(columns: list[dict], names, label: str) -> list[dict]:
    if not isinstance(names, list) or not names or len(set(map(str, names))) != len(names):
        raise OpError(tr(f'{label}：要选一列或几列，不能重复', f'{label}: choose one or more columns, without repeating any'))
    return [_col(columns, n, label) for n in names]


def _new_name(columns: list[dict], name, label: str, replacing: str | None = None) -> str:
    if not isinstance(name, str) or not name.strip() or len(name) > NAME_LIMIT or '\n' in name or name.startswith('__'):
        raise OpError(tr(f'{label}：新列的名字要写 1 到 {NAME_LIMIT} 个字，不能换行，不能用 __ 开头', f'{label}: a new column name must be 1 to {NAME_LIMIT} characters, with no line break and not starting with __'))
    if name in _by_name(columns) and name != replacing:
        raise OpError(tr(f'{label}：已经有叫「{name}」的列', f'{label}: a column called "{name}" already exists'))
    return name


def _ref(col: dict) -> str:
    """A column as SQL reads it: a number as a number (the table keeps text), a yes/no as 1 or 0."""
    if col['type'] in NUMBER_TYPES:
        return f'CAST({_q(col["name"])} AS REAL)'
    return f'pl_bool({_q(col["name"])})' if col['type'] == 'boolean' else _q(col['name'])


def _blank(name: str, empty: bool = True) -> str:
    column = _q(name)
    return f"({column} IS NULL OR TRIM(CAST({column} AS TEXT)) = '')" if empty else f'({column} IS NULL)'


def _count(conn, table: str) -> int:
    return conn.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0]


def _value(col: dict, raw, label: str, whole: bool = False):
    """A value written in a condition or a replacement, in the type of the column it meets. `whole`: an integer column takes only a whole number."""
    kind = col['type']
    if isinstance(raw, (dict, list)) or raw is None:
        raise OpError(tr(f'{label}：「{col["name"]}」要比较的值没有写', f'{label}: the value to compare "{col["name"]}" with is missing'))
    if kind in NUMBER_TYPES:
        try:
            number = float(str(raw).strip().replace(',', ''))
        except ValueError:
            raise OpError(tr(f'{label}：「{col["name"]}」是数字列，「{raw}」不是数字', f'{label}: "{col["name"]}" is a number column and "{raw}" is not a number')) from None
        if number != number or number in (float('inf'), float('-inf')):
            raise OpError(tr(f'{label}：「{raw}」不是一个数', f'{label}: "{raw}" is not a number'))
        if kind == 'integer' and whole and not number.is_integer():
            raise OpError(tr(f'{label}：「{col["name"]}」是整数列，不能填小数 {raw}', f'{label}: "{col["name"]}" is a whole-number column, so it cannot take the decimal {raw}'))
        return number
    if kind in ('date', 'datetime'):
        if not re.fullmatch(r'\d{4}-\d{2}-\d{2}' + ('' if kind == 'date' else r'( \d{2}:\d{2}(:\d{2})?)?'), str(raw)):
            raise OpError(tr(f'{label}：「{col["name"]}」是{TYPE_WORD[EXPR_TYPE[kind]]}列，「{raw}」要写成 {"2026-05-03" if kind == "date" else "2026-05-03 或 2026-05-03 14:30:00"} 这样', f'{label}: "{col["name"]}" is a {TYPE_WORD[EXPR_TYPE[kind]]} column, so "{raw}" must be written like {"2026-05-03" if kind == "date" else "2026-05-03 or 2026-05-03 14:30:00"}'))
        return str(raw)
    if kind == 'boolean':
        text = str(raw).strip().lower()
        if text in ('true', '是', 'yes', 'y', '1'):
            return 1
        if text in ('false', '否', 'no', 'n', '0'):
            return 0
        raise OpError(tr(f'{label}：「{col["name"]}」是是否列，值要写 是 或 否', f'{label}: "{col["name"]}" is a yes/no column, so the value must be yes or no'))
    return str(raw)


# --- filter -------------------------------------------------------------------------------------------------------------------------------------------

def _meaning_codes(col: dict, wanted, ctx: dict, label: str) -> list[str]:
    known = ctx['meanings'].get(col.get('origin'))
    if not known:
        raise OpError(tr(f'{label}：「{col["name"]}」还没有已确认的含义，不能按含义选；先给这一列写含义并确认，或直接写代码值', f'{label}: "{col["name"]}" has no confirmed meanings, so you cannot choose by meaning. Write and confirm meanings for this column first, or write the code values directly'))
    codes = []
    for name in ([wanted] if isinstance(wanted, str) else wanted if isinstance(wanted, list) else []):
        if not isinstance(name, str) or name not in known:
            raise OpError(tr(f'{label}：「{col["name"]}」已确认的含义里没有「{name}」，有：{"、".join(known)}', f'{label}: "{col["name"]}" has no confirmed meaning "{name}". It has: {", ".join(known)}'))
        codes += known[name]
    if not codes:
        raise OpError(tr(f'{label}：要写含义的名字', f'{label}: write the name of the meaning'))
    ctx['used'].add(col['origin'])
    return codes


def _condition(node, columns, ctx, label) -> tuple[str, list]:
    col = _col(columns, node.get('column'), label)
    cmp = node.get('cmp')
    if not isinstance(cmp, str):
        raise OpError(tr(f'{label}：条件里的比较方式（cmp）要写成文字', f'{label}: the comparison in a condition (cmp) must be written as text'))
    ref = _ref(col)
    if cmp in ('is_null', 'not_null'):
        sql = _blank(col['name'])
        return (sql if cmp == 'is_null' else f'(NOT {sql})'), []
    if 'meaning' in node or 'meanings' in node:
        if cmp not in ('eq', 'ne', 'in'):
            raise OpError(tr(f'{label}：按含义选只能用 等于、不等于、属于', f'{label}: choosing by meaning only works with equals, does not equal and is one of'))
        codes = [_value(col, c, label) for c in _meaning_codes(col, node.get('meaning', node.get('meanings')), ctx, label)]
        marks = ', '.join('?' * len(codes))
        return (f'({ref} NOT IN ({marks}))' if cmp == 'ne' else f'({ref} IN ({marks}))'), codes
    if cmp in CMPS:
        return f'({ref} {CMPS[cmp]} ?)', [_value(col, node.get('value'), label)]
    if cmp == 'in':
        values = node.get('values')
        if not isinstance(values, list) or not values or len(values) > MAX_LIST:
            raise OpError(tr(f'{label}：属于要写一组值（最多 {MAX_LIST} 个）', f'{label}: "is one of" needs a list of values (at most {MAX_LIST})'))
        return f'({ref} IN ({", ".join("?" * len(values))}))', [_value(col, v, label) for v in values]
    if cmp == 'between':
        low, high = _value(col, node.get('low'), label), _value(col, node.get('high'), label)
        return f'({ref} BETWEEN ? AND ?)', [low, high]
    raise OpError(tr(f'{label}：条件「{cmp}」不认识，可用：{"、".join([*CMPS, "in", "between", "is_null", "not_null"])}', f'{label}: the condition "{cmp}" is not recognised. You can use: {", ".join([*CMPS, "in", "between", "is_null", "not_null"])}'))


def _where(node, columns, ctx, label, depth=0, counter=None) -> tuple[str, list]:
    counter = counter if counter is not None else [0]
    if not isinstance(node, dict):
        raise OpError(tr(f'{label}：条件要写成 {{"column": …, "cmp": …, "value": …}} 或 {{"all": […]}} / {{"any": […]}}', f'{label}: write the condition as {{"column": ..., "cmp": ..., "value": ...}} or {{"all": [...]}} / {{"any": [...]}}'))
    if 'all' in node or 'any' in node:
        mode = 'all' if 'all' in node else 'any'
        items = node[mode]
        if depth >= MAX_GROUP_DEPTH or not isinstance(items, list) or not items:
            raise OpError(tr(f'{label}：条件组里要有条件，最多套 {MAX_GROUP_DEPTH} 层', f'{label}: a condition group needs conditions and can nest at most {MAX_GROUP_DEPTH} levels'))
        parts = [_where(item, columns, ctx, label, depth + 1, counter) for item in items]
        return '(' + (' AND ' if mode == 'all' else ' OR ').join(s for s, _ in parts) + ')', [x for _, p in parts for x in p]
    counter[0] += 1
    if counter[0] > MAX_CONDITIONS:
        raise OpError(tr(f'{label}：一个过滤最多 {MAX_CONDITIONS} 个条件', f'{label}: a filter can have at most {MAX_CONDITIONS} conditions'))
    return _condition(node, columns, ctx, label)


def _filter(op, src, columns, ctx, label):
    cond, params = _where(op.get('where'), columns, ctx, label)
    select = f'SELECT {", ".join(_q(c["name"]) for c in columns)} FROM {src} WHERE {cond}'

    def measure(conn, src, out):
        nulls, false = conn.execute(f'SELECT COALESCE(SUM(({cond}) IS NULL), 0), COALESCE(SUM(({cond}) = 0), 0) FROM {src}', params + params).fetchone()
        return {'dropped_false': false, 'dropped_null': nulls, 'affected': false + nulls,
                'text': tr(f'条件为假删掉 {false} 行；条件为空删掉 {nulls} 行', f'{false} rows dropped because the condition was false; {nulls} rows dropped because it was empty') + (tr('（这些行的条件字段是空的，不是不满足）', ' (the condition column is empty in these rows, which is not the same as not meeting it)') if nulls else '')}
    return {'columns': columns, 'select': select, 'params': params, 'measure': measure}


# --- fill_null, text_clean ----------------------------------------------------------------------------------------------------------------------------

def _fill_null(op, src, columns, ctx, label):
    chosen = _cols(columns, op.get('columns'), label)
    how = op.get('with')
    if not isinstance(how, dict) or sum(k in how for k in ('constant', 'column', 'expression')) != 1:
        raise OpError(tr(f'{label}：要写用什么替换：{{"constant": 值}}、{{"column": 另一列}} 或 {{"expression": 表达式}} 三选一', f'{label}: say what to replace with, choosing one of {{"constant": value}}, {{"column": another column}} or {{"expression": expression}}'))
    empty = bool(op.get('empty_as_null'))
    patterns = []   # the regexp_extract calls of the expressions, on the rows they fill
    replaced, read = {}, {}   # what each chosen column is filled with, and the columns that value is read from (its marks go with it)
    for col in chosen:
        if 'constant' in how:
            replaced[col['name']] = ('?', [_value(col, how['constant'], label, whole=True)])
        elif 'column' in how:
            other = _col(columns, how['column'], label)
            if EXPR_TYPE[other['type']] != EXPR_TYPE[col['type']]:
                raise OpError(tr(f'{label}：「{col["name"]}」是{TYPE_WORD[EXPR_TYPE[col["type"]]]}，「{other["name"]}」是{TYPE_WORD[EXPR_TYPE[other["type"]]]}，不能互相替换', f'{label}: "{col["name"]}" is {TYPE_WORD[EXPR_TYPE[col["type"]]]} and "{other["name"]}" is {TYPE_WORD[EXPR_TYPE[other["type"]]]}, so one cannot replace the other'))
            replaced[col['name']] = (_q(other['name']), [])
            read[col['name']] = [other]
        else:
            result = compile_expression(how['expression'], [{'name': c['name'], 'type': c['type']} for c in visible(columns)], EXPR_TYPE[col['type']])
            if not result['ok']:
                raise OpError(tr(f'{label}：表达式不对：{result["errors"][0]["message"]}', f'{label}: the expression is wrong: {result["errors"][0]["message"]}'))
            replaced[col['name']] = (result['sql'], result['params'])
            patterns += [(f'CASE WHEN {_blank(col["name"], empty)} THEN {sql} END', p, pattern, group) for sql, p, pattern, group in result.get('patterns', ())]
            read[col['name']] = [_by_name(columns)[f] for f in result['fields']]
    selects, params, out_columns = [], [], []
    for c in columns:
        if c['name'] in replaced:
            sql, p = replaced[c['name']]
            selects.append(f'CASE WHEN {_blank(c["name"], empty)} THEN {sql} ELSE {_q(c["name"])} END AS {_q(c["name"])}')
            params += p
            out_columns.append({**c, 'badge': 'replaced', **carry(c, *read.get(c['name'], []))})   # the rows that were empty now hold a value read from those columns
        else:
            selects.append(_q(c['name']))
            out_columns.append(c)

    def measure(conn, src, out):
        sums = ', '.join(f'COALESCE(SUM({_blank(c["name"], empty)}), 0)' for c in chosen)
        row = conn.execute(f'SELECT {sums}, COALESCE(SUM({" OR ".join(_blank(c["name"], empty) for c in chosen)}), 0) FROM {src}').fetchone()
        return {'by_column': {c['name']: n for c, n in zip(chosen, row)}, 'affected': row[-1], 'text': tr(f'{row[-1]} 行里至少有一列被替换', f'{row[-1]} rows had at least one column replaced')}
    return {'columns': out_columns, 'select': f'SELECT {", ".join(selects)} FROM {src}', 'params': params, 'measure': measure, 'patterns': patterns}


CLEAN_FUNCTION = {'trim': 'pl_trim', 'whitespace': 'pl_ws', 'upper': 'pl_upper', 'lower': 'pl_lower'}


def _clean_steps(steps, label) -> list[tuple[str, list]]:
    if not isinstance(steps, list) or not steps or len(steps) > 10:
        raise OpError(tr(f'{label}：要写 1 到 10 个清理动作', f'{label}: write 1 to 10 clean-up actions'))
    out = []
    for step in steps:
        what = step.get('do') if isinstance(step, dict) else None
        if not isinstance(what, str):
            raise OpError(tr(f'{label}：清理动作只有 trim、whitespace、replace、upper、lower', f'{label}: the clean-up actions are trim, whitespace, replace, upper and lower'))
        if what in CLEAN_FUNCTION:
            out.append((f'{CLEAN_FUNCTION[what]}(%s)', []))
        elif what == 'replace':
            find, with_ = step.get('find'), step.get('with', '')
            if not isinstance(find, str) or not find or not isinstance(with_, str):
                raise OpError(tr(f'{label}：替换要写要找的文字（find）和换成什么（with，可以是空）', f'{label}: a replace needs the text to find (find) and what to put instead (with, which can be empty)'))
            if step.get('regex'):
                raise OpError(tr(f'{label}：替换只按原样的文字找，不支持正则', f'{label}: replace finds the text exactly as written and does not support regular expressions'))
            out.append(('pl_replace(%s, ?, ?)', [find, with_]))   # the find text is literal: a person's pattern never runs (a backtracking regex cannot be interrupted)
        else:
            raise OpError(tr(f'{label}：清理动作只有 trim、whitespace、replace、upper、lower', f'{label}: the clean-up actions are trim, whitespace, replace, upper and lower'))
    return out


def _text_clean(op, src, columns, ctx, label):
    chosen = _cols(columns, op.get('columns'), label)
    for c in chosen:
        if c['type'] not in ('text', 'month'):
            raise OpError(tr(f'{label}：「{c["name"]}」是{TYPE_WORD[EXPR_TYPE[c["type"]]]}列，文本清理只用在文本列上', f'{label}: "{c["name"]}" is a {TYPE_WORD[EXPR_TYPE[c["type"]]]} column, and text clean-up only works on text columns'))
    steps = _clean_steps(op.get('steps'), label)
    rewritten = {}
    for c in chosen:
        sql, params = _q(c['name']), []
        for template, p in steps:
            sql, params = template % sql, params + p   # the inner expression's parameters come first: they stand first in the text
        rewritten[c['name']] = (sql, params)
    selects, params, out_columns = [], [], []
    for c in columns:
        if c['name'] in rewritten:
            selects.append(f'{rewritten[c["name"]][0]} AS {_q(c["name"])}')
            params += rewritten[c['name']][1]
            out_columns.append({**c, 'badge': 'replaced'})
        else:
            selects.append(_q(c['name']))
            out_columns.append(c)

    def measure(conn, src, out):
        changed = [f'({sql}) IS NOT {_q(name)}' for name, (sql, _) in rewritten.items()]
        every = [x for _, p in rewritten.values() for x in p]
        row = conn.execute(f'SELECT {", ".join(f"COALESCE(SUM({c}), 0)" for c in changed)}, COALESCE(SUM({" OR ".join(changed)}), 0) FROM {src}', every * 2).fetchone()
        return {'by_column': dict(zip(rewritten, row)), 'affected': row[-1], 'text': tr(f'{row[-1]} 行有文字被改', f'{row[-1]} rows had text changed')}
    return {'columns': out_columns, 'select': f'SELECT {", ".join(selects)} FROM {src}', 'params': params, 'measure': measure}


# --- cast ---------------------------------------------------------------------------------------------------------------------------------------------

def _cast(op, src, columns, ctx, label):
    col = _col(columns, op.get('column'), label)
    to = op.get('to')
    if not isinstance(to, str) or to not in CAST_TYPES:
        raise OpError(tr(f'{label}：转成什么类型要写 {"、".join(CAST_TYPES)} 之一', f'{label}: say which type to convert to, one of {", ".join(CAST_TYPES)}'))
    fmt, thousands = op.get('format'), bool(op.get('thousands'))
    if fmt is not None:
        if to not in ('date', 'datetime') or not isinstance(fmt, str):
            raise OpError(tr(f'{label}：格式只用在转日期和日期时间上，写成 YYYY-MM-DD 这样', f'{label}: a format only applies when converting to date or date and time, written like YYYY-MM-DD'))
        try:
            format_regex(fmt)
        except ValueError as exc:
            raise OpError(tr(f'{label}：日期格式「{fmt}」不对：{exc}', f'{label}: the date format "{fmt}" is wrong: {exc}')) from None
    if thousands and to not in ('decimal', 'integer'):
        raise OpError(tr(f'{label}：千分位只用在转小数和整数上', f'{label}: a thousands separator only applies when converting to decimal or whole number'))
    target = _new_name(columns, op.get('as', col['name']), label, replacing=col['name'])
    ref = _q(col['name'])
    sql, params = {'decimal': ('pl_to_decimal(%s, ?)', [int(thousands)]), 'integer': ('pl_to_integer(%s, ?)', [int(thousands)]), 'boolean': ('pl_to_boolean(%s)', []),
                   'date': ('pl_to_date(%s, ?)', [fmt]), 'datetime': ('pl_to_datetime(%s, ?)', [fmt])}[to]
    convert = sql % ref
    new = {'name': target, 'type': to, 'badge': 'replaced' if target == col['name'] else 'new', **carry(col)}
    out_columns = [new if c['name'] == col['name'] and target == col['name'] else c for c in columns] + ([] if target == col['name'] else [new])
    selects, select_params = [], []
    for c in out_columns:
        if c is new:
            selects.append(f'{convert} AS {_q(target)}')
            select_params += params
        else:
            selects.append(_q(c['name']))
    stop = op.get('on_failure') == 'stop'
    bad = f"{ref} IS NOT NULL AND TRIM(CAST({ref} AS TEXT)) <> '' AND ({convert}) IS NULL"

    def measure(conn, src, out):
        failures = conn.execute(f'SELECT COUNT(*) FROM {src} WHERE {bad}', params).fetchone()[0]
        row = table_row(conn, src)   # rowid, or another name for it when a column is called rowid (sql_names)
        failed = [{'row': r, 'value': v} for r, v in conn.execute(f'SELECT {row}, {ref} FROM {src} WHERE {bad} ORDER BY {row} LIMIT {EXAMPLES}', params)]
        filled = conn.execute(f"SELECT COUNT(*) FROM {src} WHERE {ref} IS NOT NULL AND TRIM(CAST({ref} AS TEXT)) <> ''").fetchone()[0]
        text = tr(f'{failures} 行无法转成{CAST_TYPES[to]}，这些行的「{target}」是空的', f'{failures} rows could not be converted to {CAST_TYPES[to]}, and "{target}" is empty in those rows') if failures else tr(f'{filled} 行都转成了{CAST_TYPES[to]}', f'{filled} rows were all converted to {CAST_TYPES[to]}')
        return {'failures': failures, 'failed': failed, 'affected': filled - failures, 'text': text,
                **({'halt': tr(f'{label}：{failures} 行无法转成{CAST_TYPES[to]}，按要求停下来了', f'{label}: {failures} rows could not be converted to {CAST_TYPES[to]}, so it stopped as asked')} if stop and failures else {})}
    return {'columns': out_columns, 'select': f'SELECT {", ".join(selects)} FROM {src}', 'params': select_params, 'measure': measure}


# --- calc ---------------------------------------------------------------------------------------------------------------------------------------------

def shift_notices(conn, src: str, result_sql: str, params: list, fields: list[dict], truncates: bool) -> list[dict]:
    """A date made from another date, set against its source: every row early or late by the same days, or (for a week or month start) later than the source."""
    notices = []
    for f in fields[:3]:
        source = _q(f['name'])
        diff = (f"(CAST(strftime('%s', {result_sql}) AS INTEGER) - CAST(strftime('%s', {source}) AS INTEGER)) / 86400.0")
        n, low, high, later = conn.execute(f'SELECT COUNT(*), MIN(d), MAX(d), COALESCE(SUM(d > 0), 0) FROM (SELECT {diff} AS d FROM {src} '
                                           f'WHERE ({result_sql}) IS NOT NULL AND {source} IS NOT NULL)', params + params).fetchone()
        if n and low == high and round(low, 4) != 0:
            days = int(round(abs(low)))
            notices.append({'kind': 'date_shift', 'field': f['name'], 'days': round(low), 'rows': n,
                            'text': tr(f'每行都比来源「{f["name"]}」{"晚" if low > 0 else "早"} {days} 天（共 {n} 行）：如果不是有意移的，检查表达式', f'Every row is {days} days {"later" if low > 0 else "earlier"} than the source "{f["name"]}" ({n} rows in all): if that is not intended, check the expression')})
        elif truncates and later:
            notices.append({'kind': 'later_than_source', 'field': f['name'], 'rows': later,
                            'text': tr(f'{later} 行取出来的周（月）起始日比来源「{f["name"]}」还晚：起始日不可能晚于原日期，表达式可能移错了', f'For {later} rows the start of the week (month) it gives is later than the source "{f["name"]}": a start date cannot be later than the original date, so the expression may be shifted wrongly')})
    return notices


def lpad_notices(conn, src: str, result: dict) -> list[dict]:
    """For each lpad of an expression, the rows whose text was already longer than the width: kept whole, never cut, and said here."""
    notices = []
    for sql, params in result.get('longer', ()):
        rows = conn.execute(f'SELECT COUNT(*) FROM {src} WHERE {sql}', params).fetchone()[0]
        if rows:
            notices.append({'kind': 'lpad_longer', 'rows': rows, 'text': tr(f'{rows} 行的文字本来就比 lpad 要补到的长度长：原样保留，没有截短',
                                                                           f'{rows} rows already had a text longer than lpad pads to: kept whole, not cut')})
    return notices


def _calc(op, src, columns, ctx, label):
    name = op.get('name')
    existing = _by_name(columns).get(name) if isinstance(name, str) else None
    replacing = bool(op.get('replace'))
    if existing is not None and not replacing:
        raise OpError(tr(f'{label}：已经有叫「{name}」的列；要替换它，写 "replace": true', f'{label}: a column called "{name}" already exists. To replace it, write "replace": true'))
    _new_name(columns, name, label, replacing=name if replacing else None)
    declared = op.get('type')
    if declared is not None and declared not in ('decimal', 'text', 'date', 'datetime', 'boolean'):
        raise OpError(tr(f'{label}：列的类型只能是 decimal、text、date、datetime、boolean（要整数，在表达式里用 round(x, 0)）', f'{label}: the column type can only be decimal, text, date, datetime or boolean (for a whole number, use round(x, 0) in the expression)'))
    if op.get('english_name') is not None and not re.fullmatch(r'[A-Za-z][A-Za-z0-9_]{0,39}', str(op['english_name'])):
        raise OpError(tr(f'{label}：英文名只能用字母、数字和下划线，字母开头', f'{label}: an English name can only use letters, digits and underscores, and must start with a letter'))
    inputs = [{'name': c['name'], 'type': c['type']} for c in visible(columns)]
    result = compile_expression(op.get('expression'), inputs, EXPR_TYPE[declared] if declared else None)
    if not result['ok']:
        raise OpError(tr(f'{label}：表达式不对：{result["errors"][0]["message"]}', f'{label}: the expression is wrong: {result["errors"][0]["message"]}') + (tr(f'（第 {result["errors"][0]["pos"] + 1} 个字符）', f' (character {result["errors"][0]["pos"] + 1})') if result['errors'][0]['pos'] else ''))
    by_name = {c['name']: c for c in inputs}
    sources = [by_name[f] for f in result['fields'] if by_name[f]['type'] in ('date', 'datetime')]
    new = {'name': name, 'type': COLUMN_TYPE[result['type']], 'badge': 'replaced' if existing else 'new', **carry(*(_by_name(columns)[f] for f in result['fields'])),
           **({'english_name': op['english_name']} if op.get('english_name') else {})}
    selects, params, out_columns = [], [], []
    for c in columns:
        if existing is not None and c['name'] == name:
            selects.append(f'{result["sql"]} AS {_q(name)}')
            params += result['params']
            out_columns.append(new)
        else:
            selects.append(_q(c['name']))
            out_columns.append(c)
    if existing is None:
        selects.append(f'{result["sql"]} AS {_q(name)}')
        params += result['params']
        out_columns.append(new)
    failing, failing_params = error_condition(result['sql'], result['params'], result['fields'])

    def measure(conn, src, out):
        errors = conn.execute(f'SELECT COUNT(*) FROM {src} WHERE {failing}', failing_params).fetchone()[0]
        row = table_row(conn, src)
        rows = [r[0] for r in conn.execute(f'SELECT {row} FROM {src} WHERE {failing} ORDER BY {row} LIMIT 5', failing_params)]
        notices = shift_notices(conn, src, result['sql'], result['params'], sources, result['truncates']) if new['type'] in ('date', 'datetime') else []
        notices += lpad_notices(conn, src, result)
        total = _count(conn, src)
        return {'errors': errors, 'error_rows': rows, 'notices': notices, 'affected': total - errors,
                'text': tr(f'{errors} 行算不出结果（字段都有值，结果却是空：除以 0、日期不对）', f'{errors} rows have no result (every input has a value but the result is empty: division by 0, an invalid date)') if errors else tr(f'{total} 行都算出了结果', f'{total} rows all got a result')}
    return {'columns': out_columns, 'select': f'SELECT {", ".join(selects)} FROM {src}', 'params': params, 'measure': measure, 'patterns': result.get('patterns', [])}


# --- aggregate ----------------------------------------------------------------------------------------------------------------------------------------

def aggregation_options(columns: list[dict], codes=frozenset()) -> dict[str, list[str]]:
    """{column: the aggregations it may have}: every column may be counted, counted distinct, and have its min and max; a number is also summed, averaged and
    given a median and quartiles, unless it is a code column, whose values mean something other than an amount."""
    out = {}
    for c in visible(columns):
        numeric = c['type'] in NUMBER_TYPES and c.get('origin') not in codes
        out[c['name']] = [f for f in AGGREGATIONS if numeric or f not in NUMERIC_ONLY]
    return out


def _aggregate_sql(fn: str, col: dict | None) -> tuple[str, list, str]:
    """(SQL, parameters, the type of the result) of one aggregation: nulls are ignored by all of them, a group with only nulls has an empty result except for counts."""
    if col is None:
        return 'COUNT(*)', [], 'integer'
    q = _q(col['name'])
    if fn == 'count':
        return f'COUNT({q})', [], 'integer'
    if fn == 'count_distinct':
        return f'COUNT(DISTINCT {q})', [], 'integer'
    if fn in ('min', 'max'):
        return f'{fn.upper()}({_ref(col)})', [], col['type']
    if fn == 'sum':
        return (f'SUM(CAST({q} AS INTEGER))', [], 'integer') if col['type'] == 'integer' else (f'ROUND(SUM(CAST({q} AS REAL)), 6)', [], 'decimal')
    if fn == 'avg':
        return f'AVG(CAST({q} AS REAL))', [], 'decimal'
    return f'pl_pct(CAST({q} AS REAL), ?)', [PERCENTILE[fn]], 'decimal'


def _aggregate(op, src, columns, ctx, label):
    groups = op.get('group_by') or []
    group_cols = _cols(columns, groups, label) if groups else []
    wanted = op.get('aggregations')
    if not isinstance(wanted, list) or not wanted or len(wanted) > 30:
        raise OpError(tr(f'{label}：要写至少一个统计：{{"fn": "sum", "column": …, "as": …}}', f'{label}: write at least one calculation: {{"fn": "sum", "column": ..., "as": ...}}'))
    options = aggregation_options(columns, ctx['codes'])
    used, aggs = {c['name'] for c in group_cols}, []
    for item in wanted:
        fn = item.get('fn') if isinstance(item, dict) else None
        if not isinstance(fn, str) or fn not in AGGREGATIONS:
            raise OpError(tr(f'{label}：统计方式要是 {"、".join(AGGREGATIONS)} 之一', f'{label}: the calculation must be one of {", ".join(AGGREGATIONS)}'))
        col = _col(columns, item.get('column'), label) if item.get('column') is not None else None
        if col is None and fn != 'count':
            raise OpError(tr(f'{label}：{AGGREGATIONS[fn]}要指定哪一列', f'{label}: {AGGREGATIONS[fn]} needs a column'))
        if col is not None and fn not in options[col['name']]:
            if col.get('origin') in ctx['codes'] and col['type'] in NUMBER_TYPES:
                raise OpError(tr(f'{label}：「{col["name"]}」是代码列，把代码{AGGREGATIONS[fn]}没有意义；可以用计数或去重计数', f'{label}: "{col["name"]}" is a code column, so applying {AGGREGATIONS[fn]} to codes means nothing. Use Count or Count distinct'))
            raise OpError(tr(f'{label}：「{col["name"]}」是{TYPE_WORD[EXPR_TYPE[col["type"]]]}列，不能{AGGREGATIONS[fn]}；可以用：{"、".join(AGGREGATIONS[f] for f in options[col["name"]])}', f'{label}: "{col["name"]}" is a {TYPE_WORD[EXPR_TYPE[col["type"]]]} column and cannot be used with {AGGREGATIONS[fn]}. You can use: {", ".join(AGGREGATIONS[f] for f in options[col["name"]])}'))
        sql, params, kind = _aggregate_sql(fn, col)
        name = _agg_name(item, fn, col, used, label)
        used.add(name)
        aggs.append({'fn': fn, 'col': col, 'name': name, 'sql': sql, 'params': params, 'type': kind})
    selects = [_q(c['name']) for c in group_cols] + [f'{a["sql"]} AS {_q(a["name"])}' for a in aggs]
    params = [p for a in aggs for p in a['params']]
    group_by = f' GROUP BY {", ".join(_q(c["name"]) for c in group_cols)}' if group_cols else ''
    settle = {}   # the sides of the output columns this aggregate settles when it runs: {new side: (side in its input, the function, or None for a group column)}

    def settled(column: dict, fn: str | None) -> dict:
        sides = [] if fn is None and len(group_cols) == 1 else column.get('rep', ())   # grouped by one column alone: each of its values is on one output row
        kept = []
        for t in sides:
            if t.startswith(f'{UPSTREAM}:'):   # an earlier pipeline's mark: nothing here can measure it away
                kept.append(t)
                continue
            new = f'{t}@{src}>{column["name"]}'
            settle[new] = (t, fn)
            kept.append(new)
        return {**{k: v for k, v in column.items() if k != 'rep'}, **({'rep': sorted(set(kept))} if kept else {})}
    out_columns = [settled({'name': c['name'], 'type': c['type'], **({'origin': c['origin']} if c.get('origin') else {}), **carry(c)}, None) for c in group_cols] + \
                  [settled({'name': a['name'], 'type': a['type'], 'badge': 'new', **_fanned(a), 'aggregation': {'fn': a['fn'], 'column': a['col']['name'] if a['col'] else None, 'exact': a['fn'] in PERCENTILE}},
                           a['fn']) for a in aggs]

    def resolve(conn, src, facts):
        """{new side: copied}: copied when its side was copied in the input (measured on the hidden row column while it is there, else as settled before) and
        the grouping does not go back to one row per row of it."""
        out = {}
        for new, (side, fn) in settle.items():
            before = facts['copied'](conn, src, side)
            back = exact_key(group_cols, side) and facts['unique'].get(side) is True and (fn is None or fn in SURVIVE_REPEATS)
            out[new] = before and not back
        return out

    def measure(conn, src, out):
        doubled = [d for a in aggs for d in _double_counted(conn, src, group_cols, a)]
        return {'groups': _count(conn, out), 'double_counted': doubled, 'affected': _count(conn, src),
                'text': tr('空值不计入；一组里全是空值的，结果为空（计数除外）', 'Empty values are not counted; a group with only empty values has an empty result (except Count)') + (tr(f'。有 {len(doubled)} 项统计把同一行算了不止一次', f'. {len(doubled)} calculations count the same row more than once') if doubled else '')}
    return {'columns': out_columns, 'select': f'SELECT {", ".join(selects)} FROM {src}{group_by}', 'params': params, 'measure': measure, 'resolve': resolve}


def _fanned(agg: dict) -> dict:
    """The marks an aggregated column starts with: those of the column it reads (but `ai` only for a min or a max, which is one of the values it reads), and its own
    name in `fan_agg` when it adds, averages or counts a column a join repeated."""
    col = agg['col']
    if col is None:
        return {}
    marks = carry(col)
    if agg['fn'] not in ('min', 'max'):   # a count, a sum, an average, a percentile is code's figure over the model's values, not the model's words (D-1): only min and max pick one of them
        marks.pop('ai', None)
    if agg['fn'] in ('sum', 'avg', 'count') and col.get('fan'):
        marks = {**marks, 'fan_agg': sorted({*marks.get('fan_agg', []), agg['name']})}
    return marks


def _agg_name(item: dict, fn: str, col: dict | None, used: set, label: str) -> str:
    name = item.get('as') or (f'{AGGREGATIONS[fn]}_{col["name"]}' if col else tr('行数', 'row_count'))
    if not isinstance(name, str) or not name.strip() or len(name) > NAME_LIMIT or name.startswith('__') or name in used:
        raise OpError(tr(f'{label}：统计结果的名字「{name}」不能为空、不能重复、不能用 __ 开头', f'{label}: the name "{name}" of a result cannot be empty, repeated or start with __'))
    return name


def _double_counted(conn, src: str, group_cols: list[dict], agg: dict) -> list[dict]:
    """For a sum, average or count of a column that a join repeated (its rows were multiplied by matches on the other side): the groups where the figure
    differs from the one counting each source row once, with both. `fan` on the column names the hidden columns that identify its source rows."""
    col = agg['col']
    if agg['fn'] not in ('sum', 'avg', 'count') or col is None or not col.get('fan'):
        return []
    keys = [_q(c['name']) for c in group_cols]
    tags = [_q(t) for t in col['fan']]
    value = _q(col['name'])
    expr = {'sum': 'ROUND(SUM(CAST(v AS REAL)), 6)', 'avg': 'AVG(CAST(v AS REAL))', 'count': 'COUNT(v)'}[agg['fn']]
    groups = ', '.join(f'{k} AS g{i}' for i, k in enumerate(keys))
    once = f'SELECT {groups + ", " if groups else ""}{", ".join(tags)}, MIN({value}) AS v FROM {src} GROUP BY {", ".join(keys + tags)}'
    every = f'SELECT {groups + ", " if groups else ""}{value} AS v FROM {src}'
    by = ', '.join(f'g{i}' for i in range(len(keys)))
    pick = (by + ', ') if by else ''
    group_by = f' GROUP BY {by}' if by else ''
    joined = ' AND '.join(f'w.g{i} IS t.g{i}' for i in range(len(keys))) or '1 = 1'
    sql = (f'SELECT {", ".join(f"w.g{i}" for i in range(len(keys)))}{", " if keys else ""}w.x, t.x FROM '
           f'(SELECT {pick}{expr} AS x FROM ({every}){group_by}) AS w JOIN '
           f'(SELECT {pick}{expr} AS x FROM ({once}){group_by}) AS t ON {joined} WHERE w.x IS NOT t.x ORDER BY ABS(w.x - t.x) DESC')
    rows = conn.execute(sql).fetchall()
    if not rows:
        return []
    names = [c['name'] for c in group_cols]
    return [{'column': col['name'], 'as': agg['name'], 'fn': agg['fn'], 'groups': len(rows),
             'examples': [{'group': dict(zip(names, r[:len(names)])), 'with': _round(r[-2]), 'true': _round(r[-1])} for r in rows[:EXAMPLES]]}]


def _round(value):
    return None if value is None else int(value) if float(value).is_integer() else round(float(value), 4)


# --- dedupe, label ------------------------------------------------------------------------------------------------------------------------------------

def _dedupe(op, src, columns, ctx, label):
    keys = _cols(columns, op.get('keys'), label) if op.get('keys') else []
    keep = op.get('keep', 'first')
    if keep not in ('first', 'last'):
        raise OpError(tr(f'{label}：保留 first（第一条）还是 last（最后一条）', f'{label}: say whether to keep first or last'))
    names = ', '.join(_q(c['name']) for c in columns)
    if not keys:   # the whole row (the columns a person sees): identical rows are the same row, whichever is kept
        row = row_name(c['name'] for c in columns)   # rowid, or another name for it when a column is called rowid (sql_names)
        select = f'SELECT {names} FROM {src} WHERE {row} IN (SELECT MIN({row}) FROM {src} GROUP BY {", ".join(_q(c["name"]) for c in visible(columns))})'
        measure = lambda conn, src, out: {'dropped': _count(conn, src) - _count(conn, out), 'affected': _count(conn, src) - _count(conn, out), 'text': tr('整行完全一样的只留一行', 'Only one of each fully identical row is kept')}
        return {'columns': columns, 'select': select, 'params': [], 'measure': measure}
    order = _col(columns, op.get('order_by'), label, tr('排序的列', 'order-by column')) if op.get('order_by') else None
    if order is None:
        raise OpError(tr(f'{label}：按主键排重要指定按哪一列排先后（order_by），否则留哪一条是不确定的', f'{label}: removing duplicates by key needs the column to order by (order_by), otherwise which row is kept is not defined'))
    part = ', '.join(_q(c['name']) for c in keys)
    ref = _ref(order)
    direction = '' if keep == 'first' else ' DESC'
    blank = ' OR '.join(_blank(c['name']) for c in keys)
    rn, blanked = (free_name(n, [c['name'] for c in columns]) for n in ('__rn', '__blank'))   # never a column's own name: WHERE would read the column
    row = row_name(c['name'] for c in columns)
    select = (f'SELECT {names} FROM (SELECT {names}, ROW_NUMBER() OVER (PARTITION BY {part} ORDER BY ({ref} IS NULL), {ref}{direction}, {row}{direction}) AS {rn}, '
              f'({blank}) AS {blanked} FROM {src}) WHERE {rn} = 1 OR {blanked}')
    filled = ' AND '.join(f'NOT {_blank(c["name"])}' for c in keys)

    def measure(conn, src, out):
        total, kept = _count(conn, src), _count(conn, out)
        repeated = conn.execute(f'SELECT {part}, COUNT(*) FROM {src} WHERE {filled} GROUP BY {part} HAVING COUNT(*) > 1 ORDER BY COUNT(*) DESC, {part} LIMIT 3').fetchall()   # no alias: HAVING n would read a column called n
        blank_rows = conn.execute(f'SELECT COUNT(*) FROM {src} WHERE {blank}').fetchone()[0]
        return {'dropped': total - kept, 'affected': total - kept, 'blank_key_rows_kept': blank_rows,
                'examples': [{'key': dict(zip([c["name"] for c in keys], r[:-1])), 'rows': r[-1]} for r in repeated],
                'text': tr(f'去掉 {total - kept} 行，每个主键留{"最早" if keep == "first" else "最晚"}的一行（按「{order["name"]}」）', f'Removed {total - kept} rows, keeping the {"earliest" if keep == "first" else "latest"} row of each key (by "{order["name"]}")') + (tr(f'；{blank_rows} 行主键是空的，没有去重', f'; {blank_rows} rows have an empty key and were not deduplicated') if blank_rows else '')}
    return {'columns': columns, 'select': select, 'params': [], 'measure': measure}


def _label(op, src, columns, ctx, label):
    col = _col(columns, op.get('column'), label)
    mapping = {}
    table = op.get('mapping') or []
    if not isinstance(table, list):
        raise OpError(tr(f'{label}：对照表（mapping）要写成一组 {{"value": 代码, "label": 含义}}', f'{label}: the mapping must be a list of {{"value": code, "label": meaning}}'))
    for item in table:
        if not isinstance(item, dict) or not isinstance(item.get('label'), str) or not item['label'].strip() or item.get('value') is None:
            raise OpError(tr(f'{label}：对照表每一行要写 {{"value": 代码, "label": 含义}}', f'{label}: each row of the mapping must be {{"value": code, "label": meaning}}'))
        value = str(item['value'])
        if value in mapping:
            raise OpError(tr(f'{label}：代码 {value} 写了两个含义', f'{label}: the code {value} has two meanings'))
        mapping[value] = item['label']
    if op.get('from_meaning'):
        known = ctx['meanings'].get(col.get('origin'))
        if not known:
            raise OpError(tr(f'{label}：「{col["name"]}」还没有已确认的含义，不能直接读；先给这一列写含义并确认，或自己写对照表', f'{label}: "{col["name"]}" has no confirmed meanings, so they cannot be read directly. Write and confirm meanings for this column first, or write your own mapping'))
        ctx['used'].add(col['origin'])
        for name, codes in known.items():
            for code in codes:
                mapping.setdefault(code, name)
    if not mapping or len(mapping) > MAX_LIST:
        raise OpError(tr(f'{label}：要有对照（mapping）或读已确认的含义（from_meaning），最多 {MAX_LIST} 条', f'{label}: give a mapping or read the confirmed meanings (from_meaning), at most {MAX_LIST} entries'))
    target = _new_name(columns, op.get('as', col['name']), label, replacing=col['name'])
    unmapped = op.get('unmapped', 'null')
    if unmapped not in ('null', 'keep', 'other') or (unmapped == 'other' and not isinstance(op.get('other'), str)):
        raise OpError(tr(f'{label}：对不上的代码怎么办：null（留空）、keep（留原值）或 other（写成 other 指定的文字）', f'{label}: say what to do with codes that match nothing: null (leave empty), keep (keep the original) or other (write the text given in other)'))
    text = f'pl_text({_q(col["name"])})'
    whens = ' '.join('WHEN ? THEN ?' for _ in mapping)
    params = [x for pair in mapping.items() for x in pair]
    otherwise = {'null': ('', []), 'keep': (f' ELSE {text}', []), 'other': (' ELSE ?', [op.get('other')])}[unmapped]
    new = {'name': target, 'type': 'text', 'badge': 'replaced' if target == col['name'] else 'new', **carry(col)}
    selects, select_params, out_columns = [], [], []
    for c in columns:
        if c['name'] == target:
            selects.append(f'CASE {text} {whens}{otherwise[0]} END AS {_q(target)}')
            select_params += params + otherwise[1]
            out_columns.append(new)
        else:
            selects.append(_q(c['name']))
            out_columns.append(c)
    if target != col['name']:
        selects.append(f'CASE {text} {whens}{otherwise[0]} END AS {_q(target)}')
        select_params += params + otherwise[1]
        out_columns.append(new)
    mapped = list(mapping)

    def measure(conn, src, out):
        where = f'{_q(col["name"])} IS NOT NULL AND {text} NOT IN ({", ".join("?" * len(mapped))})'
        rows = conn.execute(f'SELECT {text}, COUNT(*) FROM {src} WHERE {where} GROUP BY {text} ORDER BY 2 DESC, 1 LIMIT {EXAMPLES}', mapped).fetchall()
        count = conn.execute(f'SELECT COUNT(*) FROM {src} WHERE {where}', mapped).fetchone()[0]
        return {'unmapped_rows': count, 'unmapped_values': [{'value': v, 'rows': n} for v, n in rows], 'affected': _count(conn, src) - count,
                'text': tr(f'{count} 行的值没有对应的含义', f'{count} rows have a value with no matching meaning') + ('，' + {'null': tr('这些行的新列是空的', 'the new column is empty in these rows'), 'keep': tr('保留了原值', 'the original value was kept'), 'other': tr(f'写成了「{op.get("other")}」', f'written as "{op.get("other")}"')}[unmapped] if count else '')}
    return {'columns': out_columns, 'select': f'SELECT {", ".join(selects)} FROM {src}', 'params': select_params, 'measure': measure}


# --- extract ------------------------------------------------------------------------------------------------------------------------------------------

MAX_SEPARATOR, MAX_PART = 10, 100


def _extract(op, src, columns, ctx, label):
    """{column, separator, part, as}: split a text column on the separator, taken exactly as written (never a pattern, for the reason replace takes literal text:
    a person's pattern never runs), and put part `part` (1, 2, ... or "last") into the new text column `as`. A row whose value is empty or holds no separator, and
    a row with fewer parts than asked, gets an empty value, and the report counts each kind; nothing is guessed. The new column carries the marks of its source
    (carry: not to be sent to the model, written by the model, copied by a join) and says where it came from (`extracted`); it has no `origin`, so the source's
    confirmed meanings and code list do not pass to a part of it."""
    col = _col(columns, op.get('column'), label)
    if col['type'] != 'text':
        raise OpError(tr(f'{label}：「{col["name"]}」是{TYPE_WORD[EXPR_TYPE[col["type"]]]}列，拆分取段只用在文本列上', f'{label}: "{col["name"]}" is a {TYPE_WORD[EXPR_TYPE[col["type"]]]} column, and extracting a part only works on text columns'))
    if op.get('regex'):
        raise OpError(tr(f'{label}：分隔符只按原样的文字找，不支持正则', f'{label}: the separator is found exactly as written and regular expressions are not supported'))
    separator = op.get('separator')
    if not isinstance(separator, str) or not 1 <= len(separator) <= MAX_SEPARATOR:
        raise OpError(tr(f'{label}：分隔符要写 1 到 {MAX_SEPARATOR} 个字，按原样的文字拆', f'{label}: the separator must be 1 to {MAX_SEPARATOR} characters, taken exactly as written'))
    part = op.get('part')
    if not (part == 'last' or (isinstance(part, int) and not isinstance(part, bool) and 1 <= part <= MAX_PART)):
        raise OpError(tr(f'{label}：取第几段要写 1 到 {MAX_PART} 的整数，或 "last"（最后一段）', f'{label}: the part to take must be a whole number from 1 to {MAX_PART}, or "last"'))
    target = _new_name(columns, op.get('as'), label)
    at = -1 if part == 'last' else part
    ref = _q(col['name'])
    new = {'name': target, 'type': 'text', 'badge': 'new', **carry(col), 'extracted': {'column': col['name'], 'origin': col.get('origin'), 'separator': separator, 'part': part}}
    selects = [_q(c['name']) for c in columns] + [f'pl_part({ref}, ?, ?) AS {_q(target)}']

    def measure(conn, src, out):
        total, without, blank, short, empty, filled = conn.execute(
            f"SELECT COUNT(*), COALESCE(SUM(pl_part({ref}, ?, 1) IS NULL), 0), COALESCE(SUM({ref} IS NULL OR CAST({ref} AS TEXT) = ''), 0), "
            f'COALESCE(SUM(pl_part({ref}, ?, 1) IS NOT NULL AND pl_part({ref}, ?, ?) IS NULL), 0), COALESCE(SUM(pl_part({ref}, ?, ?) = \'\'), 0), '
            f'COALESCE(SUM(pl_part({ref}, ?, ?) IS NOT NULL), 0) FROM {src}', [separator, separator, separator, at, separator, at, separator, at]).fetchone()
        row = table_row(conn, src)
        examples = [{'row': r, 'value': v} for r, v in conn.execute(f'SELECT {row}, {ref} FROM {src} WHERE pl_part({ref}, ?, 1) IS NULL ORDER BY {row} LIMIT {EXAMPLES}', [separator])]
        which = tr('最后一段', 'the last part') if part == 'last' else tr(f'第 {part} 段', f'part {part}')
        if without:
            text = tr(f'{total} 行里有 {without} 行没有“{separator}”，这些行的「{target}」是空的', f'{without} of {total} rows had no "{separator}", so "{target}" is empty in them') + \
                (tr(f'（其中 {blank} 行原来就是空的）', f' ({blank} of them were empty already)') if blank else '')
        else:
            text = tr(f'{total} 行都有“{separator}”', f'All {total} rows have "{separator}"')
        if short:
            text += tr(f'；{short} 行拆出来不到 {part} 段，「{target}」也是空的', f'; {short} rows have fewer than {part} parts, so "{target}" is empty in them too')
        if empty:
            text += tr(f'；{empty} 行取到的{which}是空文字', f'; in {empty} rows {which} is empty text')
        return {'without_separator': without, 'empty_source': blank, 'short': short, 'empty_part': empty, 'without_examples': examples, 'affected': filled, 'text': text}
    return {'columns': [*columns, new], 'select': f'SELECT {", ".join(selects)} FROM {src}', 'params': [separator, at], 'measure': measure}


# --- split_rows ---------------------------------------------------------------------------------------------------------------------------------------

SPLIT_SIDE = '__split_'   # the hidden column a split_rows adds, `__split_<step id>_<position>` (as a join's `__l_<step id>`): the row each new row came from


def _split_rows(op, src, columns, ctx, label, place=''):
    """{column, separator, trim?, drop_empty?}: one row per value of a text cell that holds several ("a、b、c"), split on the separator taken exactly as written (never a
    pattern, as replace and extract). The other columns are copied onto each row. An empty cell gives one row, untouched; with drop_empty the empty parts go, and a cell
    left with none gives one empty row: no row is lost. The report says the rows in and out and the rows added, the cells split (0 when the separator never occurs), the
    empty cells and the parts dropped.

    The copies are marked as a join marks them: a hidden column (named from `place`, the step and position) holds the row each new row came from, and every other column
    names it in `rep`, so an output says which columns hold a copied value. In `fan`, the hidden columns that identify the source row of a value, a column gets it only
    when it has none yet: one that an earlier split or join copied is still identified by that one, which this split copies along, so after two splits a sum counts
    each source row once. The split column is not a copy (each value is its own): it keeps the marks of its source (carry) but no `fan` (which copies of a value are
    the same cannot be told from rows), says where it came from (`split`) and has no `origin`: the confirmed meanings of the whole cell do not pass to one value of it.
    `before` refuses, before the split runs, one that would make more rows than the run's cap."""
    col = _col(columns, op.get('column'), label)
    if col['type'] != 'text':
        raise OpError(tr(f'{label}：「{col["name"]}」是{TYPE_WORD[EXPR_TYPE[col["type"]]]}列，拆成多行只用在文本列上', f'{label}: "{col["name"]}" is a {TYPE_WORD[EXPR_TYPE[col["type"]]]} column, and splitting into rows only works on text columns'))
    if op.get('regex'):
        raise OpError(tr(f'{label}：分隔符只按原样的文字找，不支持正则', f'{label}: the separator is found exactly as written and regular expressions are not supported'))
    separator = op.get('separator')
    if not isinstance(separator, str) or not 1 <= len(separator) <= MAX_SEPARATOR:
        raise OpError(tr(f'{label}：分隔符要写 1 到 {MAX_SEPARATOR} 个字，按原样的文字拆', f'{label}: the separator must be 1 to {MAX_SEPARATOR} characters, taken exactly as written'))
    for flag in ('trim', 'drop_empty'):
        if not isinstance(op.get(flag, False), bool):
            raise OpError(tr(f'{label}：{flag} 要写 true 或 false', f'{label}: {flag} must be true or false'))
    trim, drop = op.get('trim', False), op.get('drop_empty', False)
    split = {'name': col['name'], 'type': 'text', 'badge': 'replaced', **carry(col), 'split': {'column': col['name'], 'origin': col.get('origin'), 'separator': separator}}
    params = [separator, int(trim), int(drop)]
    out_columns, select, before = _copied_rows(col, columns, src, place, 'pl_split(%s, ?, ?, ?)', params, split, label,
                                               (tr('拆成多行', 'splitting into rows'), tr('通常是分隔符选错了，或一格里的值太多：先换一个分隔符或先过滤',
                                                                                    'Usually the separator is wrong or a cell holds too many values: use another separator or filter first')))

    def measure(conn, src, out):
        rows_in, rows_out = _count(conn, src), _count(conn, out)
        cells = with_separator = empty = dropped = emptied = 0
        for (value,) in conn.execute(f'SELECT {_q(col["name"])} FROM {src}'):
            if value is None or not str(value).strip():
                empty += 1
                continue
            with_separator += separator in str(value)
            parts, gone = split_cell(value, separator, trim, drop)
            cells += len(parts) > 1
            dropped += gone
            emptied += parts == [None]
        added = rows_out - rows_in
        text = tr(f'{rows_in} 行进，{rows_out} 行出（+{added}）；{cells} 个单元格被拆开（按“{separator}”）', f'{rows_in} rows in, {rows_out} out (+{added}); {cells} cells split on "{separator}"')
        if not with_separator:
            text += tr(f'：没有一个单元格有“{separator}”', f': no cell holds "{separator}"')
        if empty:
            text += tr(f'；{empty} 个空单元格各留一行', f'; {empty} empty cells kept as one row each')
        if dropped:
            text += tr(f'；去掉 {dropped} 个空段', f'; {dropped} empty parts dropped') + (tr(f'，其中 {emptied} 个单元格只剩空段，各留一行空值', f', and {emptied} cells held only empty parts and were kept as one empty row each') if emptied else '')
        return {'rows_added': added, 'cells_split': cells, 'with_separator': with_separator, 'empty_cells': empty, 'parts_dropped': dropped, 'emptied_cells': emptied,
                'affected': cells, 'text': text}
    return {'columns': out_columns, 'select': select, 'params': params, 'measure': measure, 'before': before}


# --- latest ---------------------------------------------------------------------------------------------------------------------------------------------

def _latest(op, src, columns, ctx, label):
    """{keys, order_by}: per group of the key columns, the row with the greatest value of the order column: exactly ROW_NUMBER() OVER (PARTITION BY keys ORDER BY order
    DESC, row order DESC) = 1. Ties are broken by row order: of the rows that share the greatest value, the one later in the table (as the rows reach this operator) is
    kept, and the report counts the groups with a tie and the rows that tied with the kept one. An empty order value sorts last (it is the latest only in a group where
    every value is empty), and rows with an empty key are grouped as PARTITION BY groups them (empty text and no value apart); the rows and their groups are counted. The kept rows stay in table order."""
    keys = _cols(columns, op.get('keys'), label)
    order = _col(columns, op.get('order_by'), label, tr('排序的列', 'order-by column'))
    if order['name'] in {c['name'] for c in keys}:
        raise OpError(tr(f'{label}：排序的列「{order["name"]}」不能也是分组的列', f'{label}: the order-by column "{order["name"]}" cannot also be a key column'))
    names = ', '.join(_q(c['name']) for c in columns)
    part = ', '.join(_q(c['name']) for c in keys)
    ref = _ref(order)
    at, rn = (free_name(n, [c['name'] for c in columns]) for n in ('__latest_at', '__latest_rn'))   # never a column's own name: WHERE and ORDER BY would read the column
    row = row_name(c['name'] for c in columns)
    select = (f'SELECT {names} FROM (SELECT {names}, {row} AS {at}, ROW_NUMBER() OVER (PARTITION BY {part} ORDER BY {ref} DESC, {row} DESC) AS {rn} '
              f'FROM {src}) WHERE {rn} = 1 ORDER BY {at}')
    blank_key = ' OR '.join(_blank(c['name']) for c in keys)
    aliased = ', '.join(f'{_q(c["name"])} AS g{i}' for i, c in enumerate(keys))
    groups = ', '.join(f'g{i}' for i in range(len(keys)))

    def measure(conn, src, out):
        total, kept = _count(conn, src), _count(conn, out)
        # the keys as g0, g1… beside the rank r, nothing else: no column of the person's is in the outer query to be read in place of r, and the count is COUNT(*)
        tied = conn.execute(f'SELECT {groups}, COUNT(*) FROM (SELECT {aliased}, RANK() OVER (PARTITION BY {part} ORDER BY {ref} DESC) AS r FROM {src}) '
                            f'WHERE r = 1 GROUP BY {groups} HAVING COUNT(*) > 1 ORDER BY COUNT(*) DESC, {groups}').fetchall()
        empty_order = conn.execute(f'SELECT COUNT(*) FROM {src} WHERE {_blank(order["name"])}').fetchone()[0]
        blank_rows, blank_groups = conn.execute(f'SELECT COALESCE(SUM(n), 0), COUNT(*) FROM (SELECT COUNT(*) AS n FROM {src} WHERE {blank_key} GROUP BY {part})').fetchone()
        tie_groups, tied_rows = len(tied), sum(r[-1] - 1 for r in tied)
        text = tr(f'每组留「{order["name"]}」最大的一行：{total} 行进，{kept} 行出，去掉 {total - kept} 行。并列时留表里后面的一行',
                  f'Kept the row with the greatest "{order["name"]}" in each group: {total} rows in, {kept} out, {total - kept} removed. A tie keeps the row later in the table')
        text += tr(f'：{tie_groups} 组有并列，{tied_rows} 行因此被去掉', f': {tie_groups} groups had a tie, and {tied_rows} rows were removed by it') if tie_groups else tr('；没有并列', '; there were no ties')
        if empty_order:
            text += tr(f'；{empty_order} 行的「{order["name"]}」是空的，排在最后', f'; {empty_order} rows have an empty "{order["name"]}", which sorts last')
        if blank_rows:
            text += tr(f'；{blank_rows} 行至少有一个分组列是空的，分成 {blank_groups} 组（空文字和没有值是不同的组）',
                       f'; {blank_rows} rows have an empty key column, in {blank_groups} groups (empty text and no value are different groups)')
        return {'dropped': total - kept, 'affected': total - kept, 'tie_groups': tie_groups, 'tied_rows': tied_rows, 'empty_order_rows': empty_order, 'blank_key_rows': blank_rows, 'blank_key_groups': blank_groups,
                'tie_examples': [{'key': dict(zip([c['name'] for c in keys], r[:-1])), 'rows': r[-1]} for r in tied[:EXAMPLES]], 'text': text}
    return {'columns': columns, 'select': select, 'params': [], 'measure': measure}


# --- split_columns ------------------------------------------------------------------------------------------------------------------------------------

MAX_INTO, MAX_WIDTH = 20, 1000


def _split_columns(op, src, columns, ctx, label):
    """{column, separator | widths, into}: a text column cut into the new text columns `into`, on a separator taken exactly as written (as extract) or at fixed widths
    (one per new column). A row with fewer parts than columns leaves the last ones empty, a row with more parts drops what is past the last column: both are counted
    and listed, never passed over. An empty cell leaves them all empty and is counted apart. The new columns carry the marks of their source (carry) and say where
    they came from (`cut`); they have no `origin`."""
    col = _col(columns, op.get('column'), label)
    if col['type'] != 'text':
        raise OpError(tr(f'{label}：「{col["name"]}」是{TYPE_WORD[EXPR_TYPE[col["type"]]]}列，拆成多列只用在文本列上', f'{label}: "{col["name"]}" is a {TYPE_WORD[EXPR_TYPE[col["type"]]]} column, and splitting into columns only works on text columns'))
    if op.get('regex'):
        raise OpError(tr(f'{label}：分隔符只按原样的文字找，不支持正则', f'{label}: the separator is found exactly as written and regular expressions are not supported'))
    into = op.get('into')
    if not isinstance(into, list) or not 2 <= len(into) <= MAX_INTO or len({str(n) for n in into}) != len(into):
        raise OpError(tr(f'{label}：要写 2 到 {MAX_INTO} 个不重复的新列名（into）', f'{label}: write 2 to {MAX_INTO} distinct new column names (into)'))
    names = [_new_name(columns, n, label) for n in into]
    separator, widths = op.get('separator'), op.get('widths')
    if (separator is None) == (widths is None):
        raise OpError(tr(f'{label}：按分隔符（separator）还是按固定宽度（widths）拆，二选一', f'{label}: split on a separator (separator) or at fixed widths (widths), one of the two'))
    if separator is not None and (not isinstance(separator, str) or not 1 <= len(separator) <= MAX_SEPARATOR):
        raise OpError(tr(f'{label}：分隔符要写 1 到 {MAX_SEPARATOR} 个字，按原样的文字拆', f'{label}: the separator must be 1 to {MAX_SEPARATOR} characters, taken exactly as written'))
    if widths is not None and (not isinstance(widths, list) or len(widths) != len(names)
                               or not all(isinstance(w, int) and not isinstance(w, bool) and 1 <= w <= MAX_WIDTH for w in widths)):
        raise OpError(tr(f'{label}：宽度（widths）要写成和新列一样多的整数，每个 1 到 {MAX_WIDTH}', f'{label}: the widths must be as many whole numbers as new columns, each from 1 to {MAX_WIDTH}'))
    how = json.dumps(widths) if widths is not None else None
    ref = _q(col['name'])
    by = {'separator': separator} if separator is not None else {'widths': widths}
    new = [{'name': n, 'type': 'text', 'badge': 'new', **carry(col), 'cut': {'column': col['name'], 'origin': col.get('origin'), **by, 'part': i}} for i, n in enumerate(names, 1)]
    selects = [_q(c['name']) for c in columns] + [f'pl_cols({ref}, ?, ?, {i}) AS {_q(n)}' for i, n in enumerate(names, 1)]
    params = [x for _ in names for x in (separator, how)]
    count = f'pl_cols_n({ref}, ?, ?)'
    wanted = len(names)

    def measure(conn, src, out):
        total, few, many, empty = conn.execute(f'SELECT COUNT(*), COALESCE(SUM(n < {wanted}), 0), COALESCE(SUM(n > {wanted}), 0), COALESCE(SUM(n IS NULL), 0) '
                                               f'FROM (SELECT {count} AS n FROM {src})', [separator, how]).fetchone()
        row = table_row(conn, src)
        listed = lambda cmp: [{'row': r, 'value': v, 'parts': n} for r, v, n in conn.execute(f'SELECT {row}, {ref}, {count} FROM {src} WHERE {count} {cmp} {wanted} ORDER BY {row} LIMIT {EXAMPLES}', [separator, how] * 2)]
        cut = tr(f'按“{separator}”', f'on "{separator}"') if separator is not None else tr(f'按宽度 {"、".join(map(str, widths))}', f'at widths {", ".join(map(str, widths))}')
        text = tr(f'「{col["name"]}」{cut}拆成 {wanted} 列：{total - few - many - empty} 行正好 {wanted} 段', f'"{col["name"]}" split {cut} into {wanted} columns: {total - few - many - empty} rows had exactly {wanted} parts')
        if few:
            text += tr(f'；{few} 行段数不够，后面的列是空的', f'; {few} rows had too few parts, so the last columns are empty')
        if many:
            text += tr(f'；{many} 行段数太多，多出来的没有放进任何一列', f'; {many} rows had too many parts, and what was past the last column went into none')
        if empty:
            text += tr(f'；{empty} 行原来就是空的', f'; {empty} rows were empty already')
        return {'too_few': few, 'too_many': many, 'empty_source': empty, 'too_few_examples': listed('<'), 'too_many_examples': listed('>'), 'affected': total - empty, 'text': text}
    return {'columns': [*columns, *new], 'select': f'SELECT {", ".join(selects)} FROM {src}', 'params': params, 'measure': measure}


# --- select_columns -----------------------------------------------------------------------------------------------------------------------------------

def _select_columns(op, src, columns, ctx, label):
    """{columns: [{column, as?}]}: the columns the step goes on with, in this order, each under its new name when `as` is given; the others are dropped, so a later
    operator or step that reads one is refused when it is saved. A renamed column keeps everything it carried (its origin, so confirmed meanings still apply, and its
    marks); the hidden columns a join or a split added go along unseen. The report names the columns dropped and renamed; the rows are not changed."""
    wanted = op.get('columns')
    shown = visible(columns)
    if not isinstance(wanted, list) or not wanted or len(wanted) > len(shown) or not all(isinstance(w, dict) for w in wanted):
        raise OpError(tr(f'{label}：要写留下的列：[{{"column": 列名, "as": 新名字（可以不写）}}]，至少一列', f'{label}: write the columns to keep: [{{"column": name, "as": new name (optional)}}], at least one'))
    picked, targets, renamed = [], [], {}
    for w in wanted:
        col = _col(columns, w.get('column'), label)
        if col['name'] in {c['name'] for c in picked}:
            raise OpError(tr(f'{label}：「{col["name"]}」写了两次', f'{label}: "{col["name"]}" is listed twice'))
        target = w.get('as') if w.get('as') not in (None, '') else col['name']
        if not isinstance(target, str) or not target.strip() or len(target) > NAME_LIMIT or '\n' in target or target.startswith('__'):
            raise OpError(tr(f'{label}：新名字要写 1 到 {NAME_LIMIT} 个字，不能换行，不能用 __ 开头', f'{label}: a new name must be 1 to {NAME_LIMIT} characters, with no line break and not starting with __'))
        if target in targets:
            raise OpError(tr(f'{label}：两列都叫「{target}」', f'{label}: two columns are called "{target}"'))
        picked.append(col)
        targets.append(target)
        if target != col['name']:
            renamed[col['name']] = target
    hidden = [c for c in columns if c.get('hidden')]
    out_columns = [{**c, 'name': t, 'renamed_from': c['name']} if t != c['name'] else c for c, t in zip(picked, targets)] + hidden
    selects = [f'{_q(c["name"])} AS {_q(t)}' if t != c['name'] else _q(c['name']) for c, t in zip(picked, targets)] + [_q(c['name']) for c in hidden]
    dropped = [c['name'] for c in shown if c['name'] not in {p['name'] for p in picked}]
    kept_order = [c['name'] for c in shown if c['name'] not in dropped]
    moved = kept_order != [c['name'] for c in picked]

    def measure(conn, src, out):
        text = tr(f'留下 {len(picked)} 列', f'Kept {len(picked)} columns')
        if dropped:
            text += tr(f'，去掉 {len(dropped)} 列：{"、".join(dropped)}（之后的步骤读不到）', f', dropped {len(dropped)}: {", ".join(dropped)} (later steps cannot read them)')
        if renamed:
            text += tr(f'；改名：{"、".join(f"{a} → {b}" for a, b in renamed.items())}', f'; renamed: {", ".join(f"{a} → {b}" for a, b in renamed.items())}')
        if moved:
            text += tr('；换了顺序', '; order changed')
        text += tr('；行没有变', '; the rows are unchanged')
        return {'kept_columns': targets, 'dropped_columns': dropped, 'renamed': renamed, 'reordered': moved, 'affected': 0, 'text': text}
    return {'columns': out_columns, 'select': f'SELECT {", ".join(selects)} FROM {src}', 'params': [], 'measure': measure}


# --- json_extract, json_explode -----------------------------------------------------------------------------------------------------------------------

def _json_path(op, label, default=None) -> str:
    path = op.get('path', default)
    try:
        json_path(path)
    except ValueError as exc:
        raise OpError(tr(f'{label}：{exc}', f'{label}: {exc}')) from None
    return path


def _json_column(columns, op, label, what) -> dict:
    col = _col(columns, op.get('column'), label)
    if col['type'] != 'text':
        raise OpError(tr(f'{label}：「{col["name"]}」是{TYPE_WORD[EXPR_TYPE[col["type"]]]}列，{what}只用在文本列上', f'{label}: "{col["name"]}" is a {TYPE_WORD[EXPR_TYPE[col["type"]]]} column, and {what} only works on text columns'))
    return col


def _bad_json(conn, src, ref, path) -> tuple[int, list[dict]]:
    count = conn.execute(f"SELECT COUNT(*) FROM {src} WHERE pl_json_state({ref}, ?) = 'bad'", [path]).fetchone()[0]
    row = table_row(conn, src)
    listed = [{'row': r, 'value': v} for r, v in conn.execute(f"SELECT {row}, {ref} FROM {src} WHERE pl_json_state({ref}, ?) = 'bad' ORDER BY {row} LIMIT {EXAMPLES}", [path])]
    return count, listed


def _json_extract(op, src, columns, ctx, label):
    """{column, path, as, on_failure?}: the value a path ($, $.a.b, $.items[0], $["a key"]) finds in the JSON text of a column, as text in the new column `as` (a string
    as it is, a number as written, an object or a list as JSON). A cell that is not JSON is counted and listed, as a value cast cannot convert is; a row where the path finds
    nothing is counted apart; with "on_failure": "stop" a cell that is not JSON stops the run. The source column is kept as it was."""
    col = _json_column(columns, op, label, tr('取 JSON 字段', 'extracting a JSON field'))
    path = _json_path(op, label)
    target = _new_name(columns, op.get('as'), label)
    if op.get('on_failure') not in (None, 'stop', 'empty'):
        raise OpError(tr(f'{label}：on_failure 只能是 stop（停下）或 empty（留空并数出来，默认）', f'{label}: on_failure must be stop or empty (leave empty and count, the default)'))
    ref = _q(col['name'])
    new = {'name': target, 'type': 'text', 'badge': 'new', **carry(col), 'json': {'column': col['name'], 'origin': col.get('origin'), 'path': path}}
    stop = op.get('on_failure') == 'stop'

    def measure(conn, src, out):
        bad, listed = _bad_json(conn, src, ref, path)
        total, missing, empty, null = conn.execute(f"SELECT COUNT(*), COALESCE(SUM(k = 'missing'), 0), COALESCE(SUM(k = 'empty'), 0), COALESCE(SUM(k = 'null'), 0) "
                                                   f"FROM (SELECT pl_json_state({ref}, ?) AS k FROM {src})", [path]).fetchone()
        found = total - bad - missing - empty - null
        text = tr(f'{found} 行按 {path} 取到了值', f'{found} rows had a value at {path}')
        if bad:
            text += tr(f'；{bad} 个单元格不是有效的 JSON，这些行的「{target}」是空的（见清单）', f'; {bad} cells are not valid JSON, and "{target}" is empty in those rows (see the list)')
        if missing:
            text += tr(f'；{missing} 行按 {path} 找不到值', f'; in {missing} rows {path} finds nothing')
        if null:
            text += tr(f'；{null} 行在 {path} 写的是 JSON 的 null，新列是空的', f'; in {null} rows {path} holds JSON null, so the new column is empty')
        if empty:
            text += tr(f'；{empty} 行原来就是空的', f'; {empty} rows were empty already')
        return {'bad_json': bad, 'bad_json_examples': listed, 'path_missing': missing, 'null_in_source': null, 'empty_source': empty, 'affected': found, 'text': text,
                **({'halt': tr(f'{label}：{bad} 个单元格不是有效的 JSON，按要求停下来了', f'{label}: {bad} cells are not valid JSON, so it stopped as asked')} if stop and bad else {})}
    return {'columns': [*columns, new], 'select': f'SELECT {", ".join(_q(c["name"]) for c in columns)}, pl_json_get({ref}, ?) AS {_q(target)} FROM {src}', 'params': [path], 'measure': measure}


def _copied_rows(col: dict, columns: list[dict], src: str, place: str, items: str, params: list, made: dict, label: str, what: tuple[str, str]):
    """(columns, select, before) of an operator that turns one row into one row per value of `items` (SQL giving a JSON array, with `params`, for the column `col`):
    the copies are marked as split_rows marks them (see there), `made` is the new column in place of `col`, and `before` refuses, before it runs, one that would make
    more rows than the run's cap."""
    side = f'{SPLIT_SIDE}{place or src}'
    out_columns = [made if c is col else c if c.get('hidden') else {**c, 'fan': c.get('fan') or [side], 'rep': [*c.get('rep', []), side]} for c in columns] + \
                  [{'name': side, 'type': 'integer', 'hidden': True}]
    row = row_name(c['name'] for c in columns)
    selects = [f'j.value AS {_q(c["name"])}' if c is col else f's.{_q(c["name"])}' for c in columns] + [f's.{row} AS {_q(side)}']

    def before(conn, src, row_cap):
        rows = conn.execute(f'SELECT COALESCE(SUM(json_array_length({items % _q(col["name"])})), 0) FROM {src}', params).fetchone()[0]
        if rows > row_cap:
            raise OpError(tr(f'{label}：{what[0]}会产生 {rows:,} 行，超过一次最多 {row_cap:,} 行，没有运行。{what[1]}', f'{label}: {what[0]} would produce {rows:,} rows, more than the {row_cap:,} allowed at once, so it did not run. {what[1]}'))
    select = f'SELECT {", ".join(selects)} FROM {src} AS s, json_each({items % ("s." + _q(col["name"]))}) AS j ORDER BY s.{row}, j.key'
    return out_columns, select, before


def _json_explode(op, src, columns, ctx, label, place=''):
    """{column, path?}: one row per item of the JSON array the path (default $, the whole cell) finds, in place of the cell, the other columns copied and marked as
    split_rows marks them. No row is lost: an empty cell, a cell that is not JSON, a path that finds nothing and an empty array each keep one row with an empty value,
    and a value that is not an array keeps one row holding it; each kind is counted, and the cells that are not JSON are listed. An explode that would make more rows
    than the run's cap (ROW_CAP, as a join and a split into rows) is refused before it runs."""
    col = _json_column(columns, op, label, tr('JSON 数组拆成多行', 'a JSON array into rows'))
    path = _json_path(op, label, '$')
    made = {'name': col['name'], 'type': 'text', 'badge': 'replaced', **carry(col), 'json': {'column': col['name'], 'origin': col.get('origin'), 'path': path, 'each': True}}
    out_columns, select, before = _copied_rows(col, columns, src, place, 'pl_json_items(%s, ?)', [path], made, label,
                                               (tr('拆成多行', 'exploding the array'), tr('通常是路径选错了，或数组太长：先换一个路径或先过滤', 'Usually the path is wrong or the arrays are too long: use another path or filter first')))
    ref = _q(col['name'])

    def measure(conn, src, out):
        rows_in, rows_out = _count(conn, src), _count(conn, out)
        kinds = dict(conn.execute(f'SELECT pl_json_kind({ref}, ?), COUNT(*) FROM {src} GROUP BY 1', [path]).fetchall())
        bad, listed = _bad_json(conn, src, ref, path)
        arrays, empty_arrays, scalar, missing, empty, null = (kinds.get(k, 0) for k in ('array', 'empty_array', 'scalar', 'missing', 'empty', 'null'))
        added = rows_out - rows_in
        text = tr(f'{rows_in} 行进，{rows_out} 行出（{"+" if added >= 0 else ""}{added}）；{arrays} 个数组拆开（按 {path}）', f'{rows_in} rows in, {rows_out} out ({"+" if added >= 0 else ""}{added}); {arrays} arrays exploded (at {path})')
        for n, zh, en in ((bad, '个单元格不是有效的 JSON，各留一行空值（见清单）', 'cells are not valid JSON and were kept as one empty row each (see the list)'),
                          (empty_arrays, '个空数组各留一行空值', 'empty arrays kept as one empty row each'), (scalar, '个值不是数组，各留一行原值', 'values are not arrays and were kept as one row each'),
                          (missing, f'行按 {path} 找不到值，各留一行空值', f'rows where {path} finds nothing kept as one empty row each'),
                          (null, f'行在 {path} 写的是 JSON 的 null，各留一行空值', f'rows holding JSON null at {path} kept as one empty row each'), (empty, '个空单元格各留一行', 'empty cells kept as one row each')):
            if n:
                text += tr(f'；{n} {zh}', f'; {n} {en}')
        return {'rows_added': added, 'arrays': arrays, 'empty_arrays': empty_arrays, 'not_array': scalar, 'path_missing': missing, 'null_in_source': null, 'empty_cells': empty, 'bad_json': bad,
                'bad_json_examples': listed, 'affected': arrays, 'text': text}
    return {'columns': out_columns, 'select': select, 'params': [path], 'measure': measure, 'before': before}


# --- constant -----------------------------------------------------------------------------------------------------------------------------------------

CONSTANTS = ('run_time', 'row_number')


def run_moment(ctx: dict) -> dict:
    """The run the operators of this compile belong to: {'id' (the run's id, None for a preview or a trial), 'at' (when it started, ISO, UTC)}. Set once per context,
    so every row and every constant of one run holds the same time."""
    return ctx.setdefault('run', {'id': None, 'at': datetime.now(timezone.utc).isoformat(timespec='seconds')})


def _constant(op, src, columns, ctx, label):
    """{value: run_time | row_number, as}: a new column holding, on every row, the time of the run (date and time, UTC, the moment the run started; the same on every
    row and in every constant of one run, and the run is recorded beside it), or the row's number from 1 in the order the rows reach this operator. The time makes the
    output of a run differ from the last one even when the input has not changed, and the report says so."""
    value = op.get('value')
    if value not in CONSTANTS:
        raise OpError(tr(f'{label}：常量（value）只能是 run_time（运行的时间）或 row_number（行号）', f'{label}: the constant (value) must be run_time (the time of the run) or row_number'))
    target = _new_name(columns, op.get('as'), label)
    names = ', '.join(_q(c['name']) for c in columns)
    if value == 'row_number':
        new = {'name': target, 'type': 'integer', 'badge': 'new', 'constant': 'row_number'}

        def numbered(conn, src, out):
            total = _count(conn, src)
            return {'affected': total, 'text': tr(f'「{target}」按行到这一步的顺序从 1 编到 {total}；输入的顺序变了，编号也会变', f'"{target}" numbers the rows from 1 to {total} in the order they reach this step; if the input order changes, so do the numbers')}
        row = row_name(c['name'] for c in columns)
        return {'columns': [*columns, new], 'select': f'SELECT {names}, ROW_NUMBER() OVER (ORDER BY {row}) AS {_q(target)} FROM {src} ORDER BY {row}', 'params': [], 'measure': numbered}
    run = run_moment(ctx)
    at = run['at'][:19].replace('T', ' ')
    new = {'name': target, 'type': 'datetime', 'badge': 'new', 'constant': 'run_time'}

    def measure(conn, src, out):
        total = _count(conn, src)
        if run['id'] is None:
            text = tr(f'{total} 行的「{target}」都是这次试算的时间 {at}（UTC），不是一次运行；正式运行写的是那次运行开始的时间，每次都不同',
                      f'"{target}" holds the time of this trial, {at} (UTC), on all {total} rows; this is not a run. A run writes the time it started, which differs on every run')
        else:
            text = tr(f'{total} 行的「{target}」都是第 {run["id"]} 次运行开始的时间 {at}（UTC）；输入不变再运行一次，这一列也会变，输出就和这次不同',
                      f'"{target}" holds the time run {run["id"]} started, {at} (UTC), on all {total} rows; run again on unchanged input and this column changes, so the output differs from this run')
        return {'run': run['id'], 'run_time': at, 'affected': total, 'text': text}
    return {'columns': [*columns, new], 'select': f'SELECT {names}, ? AS {_q(target)} FROM {src}', 'params': [at], 'measure': measure}


OPERATORS = {'filter': _filter, 'fill_null': _fill_null, 'text_clean': _text_clean, 'cast': _cast, 'calc': _calc, 'aggregate': _aggregate, 'dedupe': _dedupe, 'label': _label, 'extract': _extract,
             'split_rows': _split_rows, 'latest': _latest, 'split_columns': _split_columns, 'select_columns': _select_columns, 'json_extract': _json_extract,
             'json_explode': _json_explode, 'constant': _constant}
PLACED = ('split_rows', 'json_explode')   # the operators that add a hidden column named from their place


def compile_op(op, src: str, columns: list[dict], ctx: dict, label: str, place: str = '') -> dict:
    """{'columns', 'select', 'params', 'measure'} for one operator reading the table `src` of `columns`; OpError says what is wrong."""
    if not isinstance(op, dict) or not isinstance(op.get('op'), str) or op['op'] not in OPERATORS:
        raise OpError(tr(f'{label}：操作类型要是 {"、".join(OPERATORS)} 之一', f'{label}: the operator must be one of {", ".join(OPERATORS)}'))
    return OPERATORS[op['op']](op, src, columns, ctx, label, **({'place': place} if op['op'] in PLACED else {}))
