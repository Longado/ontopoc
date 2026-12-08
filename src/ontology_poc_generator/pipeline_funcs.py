"""The small functions a pipeline's SQL calls, registered on the SQLite connection that runs it: type conversion (字段转换), text clean-up (文本清理) and the exact
percentile. They are fixed code written here; nothing a person types is ever run. A conversion that cannot read a value returns null, and the operator that
asked for it counts those rows and lists them (a null here is never the end of the story: see pipeline_ops.cast)."""
from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from functools import lru_cache
import json
import math
import re

from ontology_poc_generator import pipeline_regex
from ontology_poc_generator.lang import tr

_DECIMAL = re.compile(r'[+-]?(\d+(\.\d*)?|\.\d+)')
_INTEGER = re.compile(r'[+-]?\d+')
_ISO_DATE = re.compile(r'(\d{4})-(\d{2})-(\d{2})')
_ISO_DATETIME = re.compile(r'(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})(?::(\d{2})(?:\.\d+)?)?')
MAX_DIGITS = 40   # a longer number is read as text, not converted (Python refuses to turn a very long digit string into an int)
TRUE_WORDS ={'true', 'y', 'yes', '是', 't', '1'}
FALSE_WORDS = {'false', 'n', 'no', '否', 'f', '0'}
DATE_FORMAT_TOKENS = (('YYYY', r'(?P<Y>\d{4})'), ('YY', r'(?P<y>\d{2})'), ('MM', r'(?P<m>\d{2})'), ('DD', r'(?P<d>\d{2})'), ('HH', r'(?P<H>\d{2})'),
                      ('mm', r'(?P<M>\d{2})'), ('ss', r'(?P<S>\d{2})'), ('M', r'(?P<m>\d{1,2})'), ('D', r'(?P<d>\d{1,2})'), ('H', r'(?P<H>\d{1,2})'))
GUESS_FORMATS = ('YYYY-MM-DD', 'YYYY/MM/DD', 'YYYY/M/D', 'YYYY.MM.DD', 'YYYYMMDD', 'MM/DD/YYYY', 'M/D/YYYY', 'DD/MM/YYYY', 'D/M/YYYY', 'YYYY年M月D日',
                 'YYYY-MM-DD HH:mm:ss', 'YYYY-MM-DD HH:mm', 'YYYY/MM/DD HH:mm:ss')


def _text(value) -> str | None:
    if value is None:
        return None
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return str(value).strip()


def number_text(value) -> str | None:
    """A number as the text a dataset keeps it as: 12.0 is 12, 0.1 + 0.2 is 0.3, no exponent."""
    if value is None:
        return None
    if isinstance(value, bool):
        return '1' if value else '0'
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if not math.isfinite(value):
            return None
        if value.is_integer() and abs(value) < 1e15:
            return str(int(value))
        return format(Decimal(repr(round(value, 10))), 'f')
    return str(value)


def to_bool(value) -> int | None:
    text = _text(value)
    if text is None:
        return None
    return 1 if text.lower() in TRUE_WORDS else 0 if text.lower() in FALSE_WORDS else None


def to_decimal(value, thousands=0) -> float | None:
    text = _text(value)
    if not text:
        return None
    if thousands:
        text = text.replace(',', '')
    return float(text) if len(text) <= MAX_DIGITS and _DECIMAL.fullmatch(text) else None


def to_integer(value, thousands=0) -> int | None:
    text = _text(value)
    if not text:
        return None
    if thousands:
        text = text.replace(',', '')
    return int(text) if len(text) <= MAX_DIGITS and _INTEGER.fullmatch(text) else None


def format_regex(fmt: str) -> re.Pattern:
    """A date format written as YYYY-MM-DD, M/D/YYYY, YYYY年M月D日, YYYY-MM-DD HH:mm:ss, as a pattern with the parts named. ValueError when it has no year,
    month and day, or repeats a part."""
    pattern, i, seen = '', 0, []
    while i < len(fmt):
        for token, regex in DATE_FORMAT_TOKENS:
            if fmt.startswith(token, i):
                seen.append(regex[regex.index('<') + 1])
                pattern += regex
                i += len(token)
                break
        else:
            pattern += re.escape(fmt[i])
            i += 1
    if len(set(seen)) != len(seen):
        raise ValueError(tr('格式里同一个部分写了两次', 'The format uses the same part twice'))
    if not ({'Y', 'm', 'd'} <= set(seen) or {'y', 'm', 'd'} <= set(seen)):
        raise ValueError(tr('格式里要有年、月、日：YYYY（或 YY）、MM（或 M）、DD（或 D）', 'The format needs a year, a month and a day: YYYY (or YY), MM (or M), DD (or D)'))
    return re.compile(pattern)


def _parse_with(text: str, pattern: re.Pattern) -> datetime | None:
    m = pattern.fullmatch(text)
    if not m:
        return None
    g = m.groupdict()
    year = int(g['Y']) if g.get('Y') else 2000 + int(g['y'])
    try:
        return datetime(year, int(g['m']), int(g['d']), int(g.get('H') or 0), int(g.get('M') or 0), int(g.get('S') or 0))
    except ValueError:
        return None


def _iso(text: str) -> datetime | None:
    for pattern in (_ISO_DATETIME, _ISO_DATE):
        m = pattern.fullmatch(text)
        if m:
            parts = [int(p) for p in m.groups() if p is not None]
            try:
                return datetime(*parts)
            except ValueError:
                return None
    return None


@lru_cache(maxsize=64)   # a bounded cache: one compiled pattern per format in use, not one per format ever seen
def _pattern(fmt: str) -> re.Pattern:
    return format_regex(fmt)


def _read_date(value, fmt) -> datetime | None:
    text = _text(value)
    if not text:
        return None
    if fmt is None:
        return _iso(text)
    return _parse_with(text, _pattern(fmt))


def to_date(value, fmt=None) -> str | None:
    moment = _read_date(value, fmt)
    return None if moment is None else moment.date().isoformat()


def to_datetime(value, fmt=None) -> str | None:
    moment = _read_date(value, fmt)
    return None if moment is None else moment.strftime('%Y-%m-%d %H:%M:%S')


def guess_formats(examples: list[str]) -> list[dict]:
    """For each known date format, how many of the examples it reads: [{'format', 'parsed', 'of', 'failed': [the first few it could not read]}], best first."""
    examples = [e for e in examples if isinstance(e, str) and e.strip()]
    out = []
    for fmt in GUESS_FORMATS:
        pattern = format_regex(fmt)
        failed = [e for e in examples if _parse_with(e.strip(), pattern) is None]
        out.append({'format': fmt, 'parsed': len(examples) - len(failed), 'of': len(examples), 'failed': failed[:5]})
    return sorted(out, key=lambda r: (-r['parsed'], GUESS_FORMATS.index(r['format'])))


class Percentile:
    """The exact percentile of the numbers in a group, by linear interpolation between the two nearest ranks (the median of 1, 2, 3, 4 is 2.5). Nulls are
    skipped by SQL before they get here; a group of only nulls has no value."""

    def __init__(self):
        self.values: list[float] = []
        self.p = None

    def step(self, value, p):
        if value is not None:
            self.values.append(float(value))
        self.p = p

    def finalize(self):
        if not self.values:
            return None
        ordered = sorted(self.values)
        at = (len(ordered) - 1) * self.p
        low, high = math.floor(at), math.ceil(at)
        return ordered[low] + (ordered[high] - ordered[low]) * (at - low)


def _clean_whitespace(value):
    return None if value is None else re.sub(r'\s+', ' ', str(value)).strip()


def _replace(value, find, with_):
    return None if value is None else str(value).replace(find, with_)


def extract_part(value, separator, part):
    """One part of a text split on a separator taken exactly as written (str.split, never a pattern): `part` counts from 1, and -1 is the last part. None when the
    value is empty, holds no separator, or has fewer parts than asked; nothing is guessed (pipeline_ops._extract counts each of these rows)."""
    if value is None or not separator:
        return None
    text = number_text(value) if isinstance(value, (int, float)) else str(value)
    if separator not in text:
        return None
    pieces = text.split(separator)
    if part == -1:
        return pieces[-1]
    return pieces[part - 1] if 1 <= part <= len(pieces) else None


def split_cell(value, separator, trim=False, drop_empty=False) -> tuple[list, int]:
    """(the values one cell gives, the empty parts dropped) for a text split on a separator taken exactly as written (str.split, never a pattern). An empty cell (no
    value, or only spaces) gives itself, untouched: one row. Otherwise each part, trimmed when asked; with drop_empty the empty parts go, and a cell left with no part
    gives one empty value, so a row is never lost (pipeline_ops._split_rows counts each of these)."""
    if value is None:
        return [None], 0
    text = number_text(value) if isinstance(value, (int, float)) else str(value)
    if not text.strip() or not separator:
        return [text], 0
    parts = text.split(separator)
    if trim:
        parts = [p.strip() for p in parts]
    if not drop_empty:
        return parts, 0
    kept = [p for p in parts if p != '']
    return kept or [None], len(parts) - len(kept)


def _split_json(value, separator, trim, drop_empty) -> str:
    """split_cell's values as a JSON array, for json_each to make one row of each."""
    return json.dumps(split_cell(value, separator, bool(trim), bool(drop_empty))[0], ensure_ascii=False)


# --- the expression functions added with the operators of pipeline_ops (ceil ... date_format), and the operators' own helpers ----------------------------

MAX_PAD = 1000          # the longest text lpad makes
MAX_REGEX_TEXT = 1000   # the longest text regexp_extract reads: a longer one gives no result, and the calculation counts that row
MAX_JSON_TEXT = 1_000_000


def _number(value) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _whole(value) -> int | float | None:
    """A float that is a whole number as an int (what SQLite then keeps as an integer); None for what is not a finite number."""
    if value is None or not math.isfinite(value):
        return None
    return int(value) if float(value).is_integer() and abs(value) < 1e15 else value


def ceil_of(value):
    """Rounded up; a whole number past 1e15 stays a float (SQLite cannot hold an integer past 2**63), and a value that is not a finite number gives None (counted)."""
    number = _number(value)
    return None if number is None else _whole(float(math.ceil(number)))


def floor_of(value):
    number = _number(value)
    return None if number is None else _whole(float(math.floor(number)))


def mod_of(a, b):
    """a mod b with the sign of a, as SQL's MOD (math.fmod): None for a divisor of 0, which the calculation counts as a row with no result."""
    x, y = _number(a), _number(b)
    if x is None or y is None or y == 0:
        return None
    return _whole(math.fmod(x, y))


def power_of(a, b):
    """a to the power b; None when there is no real result (a negative number to a fraction, 0 to a negative power) or it is too large."""
    x, y = _number(a), _number(b)
    if x is None or y is None:
        return None
    try:
        result = x ** y
    except (OverflowError, ZeroDivisionError):
        return None
    return None if isinstance(result, complex) else _whole(result)


def lpad(value, length, pad=' '):
    """The text padded on the left with `pad` to `length` characters. A longer text is kept whole, not cut as SQL's LPAD cuts it: cutting would drop characters of a code
    without a word, and the calculation counts these rows instead (pipeline_expr: `lpad` in the result of compile_expression). None for a length that is not a whole
    number from 0 to MAX_PAD or an empty pad."""
    n = _number(length)
    if value is None or n is None or not n.is_integer() or not 0 <= n <= MAX_PAD or pad is None or str(pad) == '':
        return None
    text, n, pad = (number_text(value) if isinstance(value, (int, float)) else str(value)), int(n), str(pad)
    if len(text) >= n:
        return text
    fill = n - len(text)
    return (pad * (fill // len(pad) + 1))[:fill] + text


@lru_cache(maxsize=64)
def _regex(pattern: str) -> re.Pattern:
    return re.compile(pattern)


def regexp_extract(value, pattern, group=0):
    """The first match of a pattern (checked by pipeline_expr.check_pattern before it may be saved) or one of its groups; None when nothing matches, the group took no part,
    or the text is longer than MAX_REGEX_TEXT. Runs in this process: what a pipeline runs is regexp_in_worker."""
    if value is None or pattern is None:
        return None
    text = number_text(value) if isinstance(value, (int, float)) else str(value)
    if len(text) > MAX_REGEX_TEXT:
        return None
    found = _regex(str(pattern)).search(text)
    return None if found is None else found.group(int(group or 0))


def _regex_text(value) -> str | None:
    if value is None:
        return None
    text = number_text(value) if isinstance(value, (int, float)) else str(value)
    return None if len(text) > MAX_REGEX_TEXT else text


def regexp_in_worker(value, pattern, group=0):
    """pl_regexp: regexp_extract with the pattern run in the worker of pipeline_regex, never in this process. The cells a step gives it were matched there in one batch
    (prepare_patterns); a cell that was not (a nested call, a formula of the ontology) is sent on its own, under the same budget. Outside a run it opens a scope of its
    own for the one cell."""
    text = _regex_text(value)
    if text is None or pattern is None:
        return None
    key = (str(pattern), int(group or 0), text)
    scope, opened = pipeline_regex.open_scope()
    try:
        if key not in scope.cache:
            scope.run([(key[0], key[1], [text])])
        return scope.cache[key]
    finally:
        pipeline_regex.close_scope(scope, opened)


def prepare_patterns(conn, source: str, calls: list, params=(), row: str = 'rowid') -> None:
    """Match, in one batch in the worker, every cell `source` (a table, with what follows FROM: `t ORDER BY rowid LIMIT 100`) gives each regexp_extract of an expression
    (`patterns` in the result of pipeline_expr.compile_expression: (SQL of the text, its parameters, pattern, group)), so the SQL that follows only reads the results.
    PatternTooSlow past the budget left in the step, with the row of the cell; PatternFailed when the worker stops or answers wrongly. `row`: the name the table's
    row number is read by (sql_names.row_name)."""
    scope = pipeline_regex.current()
    if scope is None or not calls:
        return
    for text_sql, text_params, pattern, group in calls:   # in order: a regexp_extract inside another one is matched before it
        texts, rows, seen = [], [], set()
        for rowid, value in conn.execute(f'SELECT {row}, {text_sql} FROM {source}', [*text_params, *params]):
            text = _regex_text(value)
            if text is not None and text not in seen and (pattern, group, text) not in scope.cache:
                seen.add(text)
                texts.append(text)
                rows.append(rowid)
        scope.run([(pattern, group, texts)], rows)


def split_index(value, separator, index):
    """Part `index` (from 1) of a text split on a separator taken exactly as written; None when there are fewer parts, the index is not a whole number from 1 or the
    separator is empty. A text without the separator is one part."""
    n = _number(index)
    if value is None or separator is None or str(separator) == '' or n is None or not n.is_integer() or n < 1:
        return None
    parts = (number_text(value) if isinstance(value, (int, float)) else str(value)).split(str(separator))
    return parts[int(n) - 1] if n <= len(parts) else None


DATE_OUT_TOKENS = (('YYYY', '%Y'), ('YY', '%y'), ('MM', '%m'), ('DD', '%d'), ('HH', '%H'), ('mm', '%M'), ('ss', '%S'), ('M', 'M'), ('D', 'D'), ('H', 'H'))


def date_format_parts(fmt: str) -> list[tuple[bool, str]]:
    """A date format written as YYYY-MM-DD, DD/MM/YYYY, YYYY年M月D日, HH:mm as [(is a token, the token or the literal text)]; ValueError when it names no part of a date."""
    out, i = [], 0
    while i < len(fmt):
        for token, _ in DATE_OUT_TOKENS:
            if fmt.startswith(token, i):
                out.append((True, token))
                i += len(token)
                break
        else:
            out.append((False, fmt[i]))
            i += 1
    if not any(token for token, _ in out):
        raise ValueError(tr('格式里要有日期的部分：YYYY、YY、MM、M、DD、D、HH、H、mm、ss', 'The format needs a part of a date: YYYY, YY, MM, M, DD, D, HH, H, mm, ss'))
    return out


def date_format(value, fmt):
    """A date or a date and time written in a format (date_format_parts); None for a value that is not a date (the calculation counts the row)."""
    text = _text(value)
    moment = _iso(text) if text else None
    if moment is None or fmt is None:
        return None
    try:
        parts = date_format_parts(str(fmt))
    except ValueError:
        return None
    single = {'M': str(moment.month), 'D': str(moment.day), 'H': str(moment.hour)}
    return ''.join((single[p] if p in single else moment.strftime(dict(DATE_OUT_TOKENS)[p])) if token else p for token, p in parts)


def split_columns(value, separator, widths_json, index):
    """Part `index` (from 1) of a text for split_columns: split on a separator taken exactly as written, or cut at fixed widths (a JSON list); None past the last part."""
    parts = column_parts(value, separator, widths_json)
    return parts[index - 1] if parts is not None and index <= len(parts) else None


def column_parts(value, separator, widths_json) -> list | None:
    """The parts split_columns makes of one cell; None for an empty cell. By widths, a part past the end of the text is not there (fewer parts)."""
    if value is None:
        return None
    text = number_text(value) if isinstance(value, (int, float)) else str(value)
    if text.strip() == '':
        return None
    if separator is not None:
        return text.split(separator)
    out, at = [], 0
    for width in json.loads(widths_json):
        if at >= len(text):
            break
        out.append(text[at:at + width])
        at += width
    if at < len(text):
        out.append(text[at:])   # what is left past the last width: a part too many
    return out


def column_count(value, separator, widths_json):
    parts = column_parts(value, separator, widths_json)
    return None if parts is None else len(parts)


_PATH_STEP = re.compile(r'\.([^.\[\]"]+)|\[(\d{1,6})\]|\["((?:[^"\\]|\\.)*)"\]')


@lru_cache(maxsize=64)
def json_path(path: str) -> tuple:
    """A path written as $, $.a.b, $.items[0].name, $["a key"] as (key or index, ...); ValueError when it is not one."""
    if not isinstance(path, str) or not path.startswith('$') or len(path) > 200:
        raise ValueError(tr('路径要从 $ 开始，例如 $.a.b 或 $.items[0]，最多 200 个字', 'The path must start with $, like $.a.b or $.items[0], at most 200 characters'))
    out, i = [], 1
    while i < len(path):
        m = _PATH_STEP.match(path, i)
        if not m:
            raise ValueError(tr(f'路径「{path}」第 {i + 1} 个字不对：用 .名字、[序号] 或 ["名字"]', f'The path "{path}" is wrong at character {i + 1}: use .name, [index] or ["name"]'))
        try:
            out.append(m.group(1) if m.group(1) is not None else int(m.group(2)) if m.group(2) is not None else json.loads(f'"{m.group(3)}"'))
        except ValueError:
            raise ValueError(tr(f'路径「{path}」里 ["…"] 的写法不对', f'The path "{path}" has a ["..."] that is not written right')) from None
        i = m.end()
    return tuple(out)


def _no_constant(name):
    raise ValueError(f'{name} is not JSON')


def _finite(text):
    number = float(text)
    if not math.isfinite(number):
        raise ValueError(f'{text} is past what a number can hold')
    return number


def _json_value(value, path):
    """(state, what the path finds): state 'empty' (no text), 'bad' (not JSON: NaN, Infinity and a number too large to hold, such as 1e400, are not JSON either),
    'missing' (the path finds nothing), 'null' (it finds JSON null) or 'ok'."""
    if value is None or str(value).strip() == '':
        return 'empty', None
    text = str(value)
    if len(text) > MAX_JSON_TEXT:
        return 'bad', None
    try:
        found = json.loads(text, parse_constant=_no_constant, parse_float=_finite)
    except (ValueError, RecursionError):
        return 'bad', None
    for step in json_path(path):
        if isinstance(step, int) and isinstance(found, list) and step < len(found):
            found = found[step]
        elif isinstance(step, str) and isinstance(found, dict) and step in found:
            found = found[step]
        else:
            return 'missing', None
    return ('null', None) if found is None else ('ok', found)


def json_text(found) -> str | None:
    """A JSON value as the text a column holds: a string as it is, a number as number_text, true/false, an object or a list as JSON; null as empty."""
    if found is None:
        return None
    if isinstance(found, bool):
        return 'true' if found else 'false'
    if isinstance(found, (int, float)):
        return number_text(found)
    if isinstance(found, str):
        return found
    return json.dumps(found, ensure_ascii=False)


def json_get(value, path):
    state, found = _json_value(value, path)
    return json_text(found) if state == 'ok' else None


def json_state(value, path):
    return _json_value(value, path)[0]


def json_items(value, path) -> str:
    """The values one cell gives for json_explode, as a JSON array for json_each: each item of the array the path finds; one empty value for an empty cell, a cell
    that is not JSON, a path that finds nothing, JSON null or an empty array; the value itself when it is not an array. No row is lost (pipeline_ops._json_explode counts each)."""
    state, found = _json_value(value, path)
    if state != 'ok' or found == []:
        items = [None]
    elif isinstance(found, list):
        items = [json_text(x) for x in found]
    else:
        items = [json_text(found)]
    return json.dumps(items, ensure_ascii=False)


def json_kind(value, path) -> str:
    """What json_items made of a cell: 'empty', 'bad', 'missing', 'null', 'empty_array', 'array' or 'scalar' (one value, kept as one row holding it)."""
    state, found = _json_value(value, path)
    if state != 'ok':
        return state
    return 'empty_array' if found == [] else 'array' if isinstance(found, list) else 'scalar'


def register(conn) -> None:
    """Make the functions known to this connection (a read-only one included: they change nothing)."""
    for name, args, fn in (('pl_bool', 1, to_bool), ('pl_text', 1, number_text), ('pl_to_decimal', 2, to_decimal), ('pl_to_integer', 2, to_integer),
                           ('pl_to_boolean', 1, to_bool), ('pl_to_date', 2, to_date), ('pl_to_datetime', 2, to_datetime),
                           ('pl_trim', 1, lambda v: None if v is None else str(v).strip()), ('pl_ws', 1, _clean_whitespace),
                           ('pl_upper', 1, lambda v: None if v is None else str(v).upper()), ('pl_lower', 1, lambda v: None if v is None else str(v).lower()),
                           ('pl_replace', 3, _replace), ('pl_part', 3, extract_part), ('pl_split', 4, _split_json),
                           ('pl_ceil', 1, ceil_of), ('pl_floor', 1, floor_of), ('pl_mod', 2, mod_of), ('pl_power', 2, power_of), ('pl_lpad', 3, lpad),
                           ('pl_regexp', 3, regexp_in_worker), ('pl_split_index', 3, split_index), ('pl_date_format', 2, date_format),
                           ('pl_cols', 4, split_columns), ('pl_cols_n', 3, column_count), ('pl_json_get', 2, json_get), ('pl_json_state', 2, json_state),
                           ('pl_json_items', 2, json_items), ('pl_json_kind', 2, json_kind)):
        conn.create_function(name, args, fn, deterministic=True)
    conn.create_aggregate('pl_pct', 2, Percentile)
