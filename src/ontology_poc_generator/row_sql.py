"""The row-level readings of a stored dataset as SQL, so a page can count, filter, group and page rows in SQLite instead of loading the whole table into Python.

Each function here gives the SQL form of one Python reading, and gives exactly what the Python reading gives on every value a dataset table can hold (TEXT or
NULL: workspace_store.import_records declares every column TEXT, and a pull turns every cell into text first; a value SQLite's text functions read otherwise
than Python, one holding a NUL (GLOB, substr, unicode and trim stop there) or one that is not text, is read by the Python reading itself, see _odd):

    row_text(e)        explorer._row_text: the text trimmed of whitespace as Python's str.strip() reads it, None (NULL) when nothing is left
    canonical_sql(e)   workspace_store._canonical: a key or a code as every surface resolves it (D-4, one key resolver); NULL for NULL
    rule_sql(...)      row_rules.keeps: the rows a row rule lets this person read
    number_cmp(...)    explorer._number compared with a bound: SQLite's own number reading where it agrees with Python's float() whatever the last bit,
                       Python's (number_of) on the few values near the bound or in a form SQLite reads otherwise
    contains(...)      `wanted.casefold() in value.casefold()`: SQLite's lower() on ASCII text, Python's casefold() (folded_in) on anything else

The Python readings stay the definition: tests.test_store_queries runs each of these against it on every key spelling of the D-4 table and on generated text.
The SQL is built from our own constants and quoted names (workspace_store._quote); a value a person wrote is always a parameter.

Only the fallbacks (number_of, folded_in, name_is) are Python functions SQLite calls back. They are registered by register() and called on few rows: a
function SQLite calls on every row takes Python's lock once per row, and with many requests at once that is what made every request slow (G6.1)."""
from __future__ import annotations

import math
import re

WHITESPACE = ''.join(chr(i) for i in range(0x110000) if chr(i).isspace())   # what str.strip() removes
_CODES = '(' + ', '.join(str(ord(c)) for c in WHITESPACE) + ')'
_CHARS = 'char(' + ', '.join(str(ord(c)) for c in WHITESPACE) + ')'
_NOT_ASCII = "('*[^' || char(1) || '-' || char(127) || ']*')"   # a GLOB pattern: any character outside ASCII
MARGIN = 1e-9   # relative: SQLite's reading of a plain decimal is within far less than this of Python's
NUMBER_OF, FOLDED_IN, NAME_IS, ROW_TEXT, CANONICAL = 'onto_number_of', 'onto_folded_in', 'onto_name_is', 'onto_row_text', 'onto_canonical'


def _odd(e: str) -> str:
    """A value the SQL readings below would read otherwise than Python: one holding a NUL, which SQLite's text functions take as its end, or one that is not
    text (a BLOB, which Python reads as bytes). Such a value is handed to the Python reading. NULL is not odd."""
    return f"(typeof({e}) NOT IN ('text', 'null') OR instr({e}, char(0)) > 0)"   # instr reads a text to its full length, past a NUL


def _nul(t: str) -> str:
    """_odd for what row_text gave: always text or NULL, so only the NUL is asked about."""
    return f'instr({t}, char(0)) > 0'


def _edge_space(e: str) -> str:
    return f'(unicode({e}) IN {_CODES} OR unicode(substr({e}, -1)) IN {_CODES})'


def trimmed(e: str) -> str:
    """str(value).strip() for a TEXT value; NULL stays NULL. Most values have no whitespace at either end and are read as they are."""
    return f'(CASE WHEN {_edge_space(e)} THEN trim({e}, {_CHARS}) ELSE {e} END)'


def row_text(e: str) -> str:
    """explorer._row_text."""
    return f"(CASE WHEN {_odd(e)} THEN {ROW_TEXT}({e}) ELSE NULLIF({trimmed(e)}, '') END)"


def canonical_sql(e: str) -> str:
    """workspace_store._canonical: the trimmed text, or, when it is a plain ASCII number (-?digits, or -?digits.digits, not 0 followed by a digit), the number in
    its plain form: no zeros at the end of the fraction, no fraction of only zeros, no minus on zero."""
    t = f'trim({e}, {_CHARS})'
    u = f"(CASE WHEN substr({t}, 1, 1) = '-' THEN substr({t}, 2) ELSE {t} END)"
    dot = f"instr({u}, '.')"
    whole = f'(CASE WHEN {dot} > 0 THEN substr({u}, 1, {dot} - 1) ELSE {u} END)'
    fraction = f"(CASE WHEN {dot} > 0 THEN rtrim(substr({u}, {dot} + 1), '0') ELSE '' END)"
    number = f"({u} GLOB '[0-9]*' AND {u} GLOB '*[0-9]' AND {u} NOT GLOB '*[^0-9.]*' AND {u} NOT GLOB '*.*.*' AND {u} NOT GLOB '0[0-9]*')"
    full = (f"(CASE WHEN {number} THEN (CASE WHEN {whole} = '0' AND {fraction} = '' THEN '0' ELSE (CASE WHEN substr({t}, 1, 1) = '-' THEN '-' ELSE '' END) || {whole} "
            f"|| (CASE WHEN {fraction} = '' THEN '' ELSE '.' || {fraction} END) END) ELSE {t} END)")
    # only a value with whitespace at an end, a fraction ending in 0, or a leading -0 can read otherwise than it is written
    return (f"(CASE WHEN {e} IS NULL THEN NULL WHEN {_odd(e)} THEN {CANONICAL}({e}) "
            f"WHEN {_edge_space(e)} OR {e} GLOB '*.*0' OR {e} GLOB '-0*' THEN {full} ELSE {e} END)")


def rule_sql(limit, columns, quote) -> tuple[str, list]:
    """row_rules.keeps as a condition: every clause holds one of its (column, value) pairs, compared in the canonical form. A column the table lacks reads as
    None, as record.get does; an empty clause keeps no row. (`1`, []) when there is no limit."""
    from ontology_poc_generator.workspace_store import _canonical
    if limit is None:
        return '1', []
    parts, params = [], []
    for clause in limit:
        ors = []
        for column, value in clause:
            wanted = _canonical(value)
            if column in columns:
                ors.append(f'{canonical_sql(quote(column))} IS ?')
                params.append(wanted)
            elif wanted is None:   # record.get(column) is None, and so is the value's form: the pair holds
                ors.append('1')
        parts.append(f'({" OR ".join(ors)})' if ors else '0')
    return ' AND '.join(parts) or '1', params


def literal(conn, value) -> str | None:
    """A parameter of our own SQL (a number or a text a formula was written with) as SQL text that SQLite reads as exactly that bound value, for a statement
    whose other parameters are bound in an order this text cannot join: None when there is no such text (the caller works the answer out in Python). A
    text is written as the hex of its UTF-8 bytes, so no character of it is read as SQL, behind a unary + so that, as a bound value, it has no affinity; a
    whole number as itself; a float as Python's repr when SQLite reads that back as the same float, sign of zero included; NULL as NULL."""
    if value is None:
        return 'NULL'
    if isinstance(value, bool):
        value = int(value)
    if isinstance(value, int):   # a negative number in brackets: "-" before it never makes "--", which SQL reads as a comment
        return (str(value) if value >= 0 else f'({value})') if -2 ** 63 <= value < 2 ** 63 else None
    if isinstance(value, float):
        if not math.isfinite(value):
            return None
        text = repr(value) if math.copysign(1, value) > 0 else f'({value!r})'
        got = conn.execute(f'SELECT {text}').fetchone()[0]
        return text if isinstance(got, float) and got == value and math.copysign(1, got) == math.copysign(1, value) else None
    if isinstance(value, str):
        try:
            return f"+CAST(X'{value.encode('utf-8').hex()}' AS TEXT)"
        except UnicodeEncodeError:
            return None
    return None


_QUOTED_OR_MARK = re.compile(r'"[^"]*(?:"|\Z)|\'[^\']*(?:\'|\Z)|`[^`]*(?:`|\Z)|\[[^\]]*(?:\]|\Z)|\?')   # a quoted text or name to its close (or the end), or a ?


def inline(conn, sql: str, params: list) -> str | None:
    """`sql` with each `?` outside a quoted name or text replaced by literal() of its parameter, in order; None when a parameter has no such text.
    A doubled quote closes and opens again: the same."""
    out, at, last = [], 0, 0
    for m in _QUOTED_OR_MARK.finditer(sql):
        if m.group() != '?':
            continue
        if at >= len(params):
            return None
        written = literal(conn, params[at])
        if written is None:
            return None
        out += (sql[last:m.start()], written)
        last, at = m.end(), at + 1
    out.append(sql[last:])
    return ''.join(out) if at == len(params) else None


def number_of(text):
    """explorer._number on a trimmed text: float(), or None."""
    try:
        return float(str(text).strip())
    except ValueError:
        return None


def _plain_decimal(t: str) -> str:
    """A text SQLite and Python read as the same number up to rounding: -?digits(.digits)?, at most 15 digits in all."""
    u = f"(CASE WHEN substr({t}, 1, 1) = '-' THEN substr({t}, 2) ELSE {t} END)"
    return (f"({u} GLOB '[0-9]*' AND {u} GLOB '*[0-9]' AND {u} NOT GLOB '*[^0-9.]*' AND {u} NOT GLOB '*.*.*' "
            f"AND length(replace({u}, '.', '')) <= 15)")


def number_cmp(t: str, op: str, bound: float) -> tuple[str, list]:
    """`_number(t) <op> bound` (gt, ge, lt, le) for a trimmed text t that is not NULL: False when t is no number, as explorer._matches says. A plain decimal
    further from the bound than MARGIN is compared by SQLite; any other value by Python (number_of)."""
    sign = {'gt': '>', 'ge': '>=', 'lt': '<', 'le': '<='}[op]
    slow = f'{NUMBER_OF}({t}) {sign} ?'
    if not math.isfinite(bound):
        return f'({slow})', [bound]
    margin = MARGIN * max(1.0, abs(bound))
    fast = f'CAST({t} AS REAL)'
    return (f'(CASE WHEN NOT {_nul(t)} AND {_plain_decimal(t)} AND abs({fast} - ?) > ? THEN {fast} {sign} ? ELSE {slow} END)', [bound, margin, bound, bound])


def folded_in(wanted, text) -> bool:
    return text is not None and wanted in str(text).casefold()


def contains(t: str, wanted: str) -> tuple[str, list]:
    """`wanted.casefold() in t.casefold()` for a trimmed text t that is not NULL."""
    folded = wanted.casefold()
    if not folded.isascii():
        return f'{FOLDED_IN}(?, {t})', [folded]
    return f'(CASE WHEN {_nul(t)} OR {t} GLOB {_NOT_ASCII} THEN {FOLDED_IN}(?, {t}) ELSE instr(lower({t}), ?) > 0 END)', [folded, folded]


def register(conn) -> None:
    """The Python readings the SQL above falls back on, on this connection (again is harmless)."""
    from ontology_poc_generator.entity_names import matches_name
    from ontology_poc_generator.workspace_store import _canonical
    conn.create_function(ROW_TEXT, 1, lambda value: (None if value is None else str(value).strip()) or None, deterministic=True)   # explorer._row_text
    conn.create_function(CANONICAL, 1, _canonical, deterministic=True)
    conn.create_function(NUMBER_OF, 1, number_of, deterministic=True)
    conn.create_function(FOLDED_IN, 2, folded_in, deterministic=True)
    conn.create_function(NAME_IS, 2, lambda text, wanted: text is not None and matches_name(text, wanted), deterministic=True)


_NAMED = re.compile(r'"(?:[^"]|"")*"|[A-Za-z_][A-Za-z0-9_]*(?:\.(?:"(?:[^"]|"")*"|[A-Za-z_][A-Za-z0-9_]*))?|[0-9]+|NULL')


def once(e: str, body):
    """body(e), with `e` worked out once per row: SQLite works an expression out again at each place it is written, so a reading that names its value several
    times (a NULL test, a type test, a cast, a comparison) works a long expression out that many times on every row, and a reading of a reading multiplies
    it. A stored column (a name, or NULLIF of one) is read as it is; anything else is worked out in a scalar subquery over a MATERIALIZED one-row CTE (which
    SQLite never folds back into the expression) and `body` reads its one column, oN.v (N past every such name inside `e`). `body` may give (sql, params):
    the parameters are its own (e holds none), in the order it writes them."""
    bare = e[7:-5] if e.startswith('NULLIF(') and e.endswith(", '')") else e
    if _NAMED.fullmatch(bare):
        return body(e)
    name = f'o{e.count(" AS MATERIALIZED (SELECT ")}'
    got = body(f'{name}.v')
    sql, params = got if isinstance(got, tuple) else (got, None)
    wrapped = f'(WITH {name}(v) AS MATERIALIZED (SELECT {e}) SELECT {sql} FROM {name})'
    return wrapped if params is None else (wrapped, params)
