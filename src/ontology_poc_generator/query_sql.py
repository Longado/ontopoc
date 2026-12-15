"""OntoPoc Query and the Q&A plan's queries worked out where the workspace's rows are stored, in SQLite, instead of reading whole tables into Python and
building the object graph of every row (G6, step 2b).

The Python engine (ontology_questions.run_query on public_ontology.build_graph) stays the definition and the fallback. A query is worked out here only when
every object it reads is one row: each type involved is read from one dataset table by its key, its key is unique among the rows this person may read, and
every walk goes from a row to the one object its columns name (many-to-one). Anything else, a construct this module does not write as SQL (a range of dates, a
month or year group, a derived property, a view, a many-to-many walk, a value no object has), goes back to the Python engine: the reason is logged and counted
in FALLBACKS, never silent. tests.test_query_sql asks both engines the same generated queries over generated data, as every role, and they must give the same
bytes.

What each Python reading is in SQL, in tables whose columns are all declared TEXT (a TEXT column may still hold a BLOB: row_sql._odd):
    a key part (public_ontology.workspace_key)       row_sql.canonical_sql, non-empty (a value with a NUL, or not text, is read by Python)
    a code a type confirmed (code_spelling)          row_sql.row_text; a value with a NUL, or not text, is read by Python
    any other value a filter compares (normalize_value)  upper(trim(v, ' ')) on printable ASCII with no double space; anything else by Python
    a number (derived_measures.to_number)            SQLite's reading of a plain decimal far from the bound (row_sql.MARGIN); anything else by Python
Sums and averages are added up in Python, in the order the Python engine adds them, from the values SQLite hands over as one JSON list per group (ordered by
row): Python's sum() and SQLite's sum() round differently on some Python versions, and SQLite's text-to-number reading may differ from float() in the last bit.

The SQL is built from our own constants and quoted names (workspace_store._quote); a value a person or the model wrote is always a parameter. Every query runs
in one read transaction."""
from __future__ import annotations

from contextlib import contextmanager
import copy
import hashlib
import json
import logging
import math
import sqlite3
import threading
import time

from ontology_poc_generator.code_meanings import code_spelling, shown
from ontology_poc_generator.derived_measures import to_number
from ontology_poc_generator.lang import tr
from ontology_poc_generator.public_ontology import CATEGORY_LIMIT, normalize_proposal, normalize_value
from ontology_poc_generator import reader_rows
from ontology_poc_generator.row_sql import MARGIN, _odd, canonical_sql, inline, once, register as register_row_sql, row_text
from ontology_poc_generator.sql_names import table_row
from ontology_poc_generator.workspace_store import _quote

LOG = logging.getLogger(__name__)
TO_NUMBER, NORMAL, SPELLING, CARRIES, HOLDS = 'onto_to_number', 'onto_normal', 'onto_spelling', 'onto_carries', 'onto_formula_holds'
SIGNS = {'more_than': '>', 'at_least': '>=', 'less_than': '<', 'at_most': '<='}
FORMULA_SIGNS = {'equals': '=', **SIGNS}   # object_views.FORMULA_OPS

ON = True   # off: every answer is worked out by the Python engine (the tests' oracle); nothing is counted then
ORDERED = sqlite3.sqlite_version_info >= (3, 44, 0)   # SQLite takes ORDER BY inside an aggregate (json_group_array(x ORDER BY r)) from 3.44; before it, each
# value goes out with its row (json_array(r, x)) and Python puts them in the rows' order (_in_order, _ordered): the same values in the same order either way
WARN_EVERY = 100   # a fallback is logged as a warning the first time for its reason, then every WARN_EVERY-th time (each is counted: counts())
FALLBACKS: dict[tuple[str, str], int] = {}   # (what was asked, why it went back to Python) -> how many times, since the process started
REFUSED: dict[tuple[str, str], int] = {}   # (what was asked, why the question was refused here) -> how many times: no engine answered it
IN_SQL: dict[str, int] = {}   # what was asked -> how many times it was worked out here
KEY_CHECKS: dict[tuple, tuple[bool, bool]] = {}   # (workspace file, dataset version, table, its last row, key, the limit's key, readable key columns) -> (each key
# on one row, every row keyed). A dataset version's table is never changed once imported (an import makes a new version), so the answer holds while the version
# does. Keyed on the limit (reader_rows.Limit.key), not the person: shared by everyone under one rule, never between two limits
# key_check keeps other such facts in it the same way (a shared key's pair count under one limit: object_relations.shared_pairs)
_COUNTS = threading.Lock()
STATEMENT_SECONDS = 60   # the longest one reading's statements may run here (SQLite's progress handler): past it, the question is refused, counted
PROGRESS_STEPS = 1000   # SQLite's steps between two looks at the clock


def key_check(conn, cache: tuple, work):
    """KEY_CHECKS[(the workspace file, *cache)], worked out by work() the first time: for a fact about a dataset version under one reader's limit kept by
    another module (object_relations.shared_pairs). `cache` must name each version (id, file sha, imported_at, table) and the limit's key. Never kept for a
    database in memory."""
    where = next((f for _, n, f in conn.execute('PRAGMA database_list') if n == 'main'), '') or ''
    if not where:
        return work()
    key = (where, *cache)
    with _COUNTS:
        known = KEY_CHECKS.get(key)
    if known is None:
        known = work()
        with _COUNTS:
            if len(KEY_CHECKS) > 1000:
                KEY_CHECKS.clear()
            KEY_CHECKS[key] = known
    return known


def fell_back(what: str, why: str) -> None:
    with _COUNTS:
        n = FALLBACKS[(what, why)] = FALLBACKS.get((what, why), 0) + 1
    if n == 1 or n % WARN_EVERY == 0:
        LOG.warning('query_sql: %s worked out in Python (%d times since start): %s', what, n, why)


def _refused(what: str, why: str) -> None:
    with _COUNTS:
        n = REFUSED[(what, why)] = REFUSED.get((what, why), 0) + 1
    if n == 1 or n % WARN_EVERY == 0:
        LOG.warning('query_sql: %s refused (%d times since start): %s', what, n, why)


def _ran(what: str) -> None:
    with _COUNTS:
        IN_SQL[what] = IN_SQL.get(what, 0) + 1


def time_limit_words() -> str:
    """What a reading stopped at STATEMENT_SECONDS is refused with (409), in Query and in the explorer alike: what to narrow, never how many rows."""
    return tr(f'这道题在数据库里算了超过 {STATEMENT_SECONDS} 秒，已经停下。把问题问窄一些（少分几组、多加一个筛选条件），或者请管理员帮忙',
              f'This question ran for more than {STATEMENT_SECONDS} seconds in the database and was stopped. Ask a narrower question (fewer '
              f'groups, one more filter), or ask an admin for help')


@contextmanager
def statement_deadline(conn):
    """Every statement inside runs until STATEMENT_SECONDS from now (SQLite's progress handler on this connection, taken off after); SQLite then stops it
    ('interrupted'). Inside the deadline of a pipelines.deadline block, that one holds instead (yields its Lease), and its handler is left as it is."""
    from ontology_poc_generator.pipelines import _LEASE   # pipelines reads the workspace's modules this one is read by
    outer = _LEASE.get()
    if outer is not None:
        yield outer
        return
    end = time.monotonic() + STATEMENT_SECONDS
    conn.set_progress_handler(lambda: 1 if time.monotonic() > end else 0, PROGRESS_STEPS)
    try:
        yield None
    finally:
        conn.set_progress_handler(None, 0)


def counts() -> dict:
    """{'in_sql': {...}, 'fallbacks': {'what: why': n}, 'refused': {'what: why': n}}: a copy, for a test or a status line."""
    with _COUNTS:
        return {'in_sql': dict(IN_SQL), 'fallbacks': {f'{w}: {y}': n for (w, y), n in FALLBACKS.items()},
                'refused': {f'{w}: {y}': n for (w, y), n in REFUSED.items()}}


def status() -> dict:
    """What an admin reads on the readiness answer: the SQLite version, whether it orders inside an aggregate (ORDERED), and the counts since start."""
    return {'sqlite': sqlite3.sqlite_version, 'ordered_aggregates': ORDERED, 'on': ON, **counts()}


def _in_order(e: str, r: str) -> str:
    """The SQL of a JSON array of `e` in the order of `r` (an aggregate; read back with _ordered)."""
    return f'json_group_array({e} ORDER BY {r})' if ORDERED else f'json_group_array(json_array({r}, {e}))'


def _ordered(got) -> list:
    """An array _in_order made, as the values in the rows' order."""
    values = json.loads(got or '[]')
    return values if ORDERED else [v for _, v in sorted(values, key=lambda pair: pair[0])]


class _NotHere(Exception):
    """A construct this module does not write as SQL: the Python engine works it out."""

    def __init__(self, why: str):
        super().__init__(why)
        self.why = why


# --- the readings, as SQL ------------------------------------------------------------------------------------------------------------------------------

def _key(e: str) -> str:
    """public_ontology.workspace_key on a stored value: its canonical form (NULL or '' is no key). row_sql.canonical_sql reads a value holding a NUL, or one
    that is not text, by Python's _canonical."""
    return once(e, lambda e: canonical_sql(e))   # a call of the resolver primitive, as tests.test_one_key_resolver reads it


def _spelling(e: str) -> str:
    """code_spelling: the value trimmed, NULL when nothing is left."""
    return once(e, lambda e: f'(CASE WHEN {_odd(e)} THEN {SPELLING}({e}) ELSE {row_text(e)} END)')


def _normal(e: str) -> str:
    """normalize_value: runs of whitespace as one space, trimmed, upper case, NULL when nothing is left. Printable ASCII with no two spaces together is read
    by SQLite (its only whitespace is the space, and upper() is ASCII's); anything else by Python."""
    return once(_bare(e), lambda e: f"(CASE WHEN {_odd(e)} OR {e} GLOB '*[^ -~]*' OR instr({e}, '  ') > 0 THEN {NORMAL}({e}) ELSE NULLIF(upper(trim({e}, ' ')), '') END)")


def _bare(e: str) -> str:
    """The stored column under NULLIF(column, ''): a test that is false for '' and NULL alike reads it directly (one function less on every row)."""
    return e[7:-5] if e.startswith('NULLIF(') and e.endswith(", '')") and e.count('NULLIF(') == 1 else e


def _plain(e: str) -> str:
    """A plain decimal of at most 15 characters stored as text (-?digits, at most one point, a digit at the end; no NUL: SQLite's length() stops at one),
    which SQLite and float() read as the same number to far less than row_sql.MARGIN."""
    return once(_bare(e), lambda e: (f"(typeof({e}) = 'text' AND {e} GLOB '[0-9-]*' AND {e} GLOB '*[0-9]' AND NOT {e} GLOB '?*[^0-9.]*' AND NOT {e} GLOB '*.*.*' "
                                      f"AND length({e}) <= 15 AND length({e}) = length(CAST({e} AS BLOB)))"))


def _compare(e: str, key: str, bound: float) -> tuple[str, list]:
    """to_number(e) <sign> bound, NULL when e is no number."""
    sign, margin = SIGNS[key], MARGIN * max(1.0, abs(bound))
    return once(e, lambda e: (f'(CASE WHEN {_plain(e)} AND abs(CAST({e} AS REAL) - ?) > ? THEN CAST({e} AS REAL) {sign} ? ELSE {TO_NUMBER}({e}) {sign} ? END)',
                              [bound, margin, bound, bound]))


def _unreadable(e: str) -> str:
    """A value that is there and is not a number (to_number), as 1 or 0. CASE: SQLite evaluates both sides of an AND in a value."""
    return once(e, lambda e: f'(CASE WHEN {e} IS NULL THEN 0 WHEN {_plain(e)} THEN 0 WHEN {TO_NUMBER}({e}) IS NULL THEN 1 ELSE 0 END)')


def _numbers(texts) -> tuple[list[float], int]:
    """(the values read as numbers by to_number, in order; how many are not numbers). float() reads a text with no comma as to_number does; one with a comma
    float() refuses, and then every value is read by to_number."""
    texts = [t for t in texts if t is not None]
    try:
        read = list(map(float, texts))
        if all(map(math.isfinite, read)):
            return read, 0
    except (ValueError, TypeError):
        pass
    read = [n for n in map(to_number, texts) if n is not None]
    return read, len(texts) - len(read)


def register(conn) -> None:
    """The Python readings the SQL above falls back on, and those a per-row formula calls (derived_properties.register_text), on this connection (again is
    harmless)."""
    from ontology_poc_generator.derived_properties import register_text   # derived_properties reads the workspace's modules this one is read by
    register_row_sql(conn)
    register_text(conn)
    conn.create_function(TO_NUMBER, 1, lambda v: None if v is None else to_number(v), deterministic=True)
    conn.create_function(NORMAL, 1, normalize_value, deterministic=True)
    conn.create_function(SPELLING, 1, code_spelling, deterministic=True)
    conn.create_function(CARRIES, 2, _carries, deterministic=True)
    conn.create_function(HOLDS, 3, _formula_holds, deterministic=True)


def _formula_holds(value, op, bound) -> int:
    """object_views._formula_holds: a per-row formula's value (its text) compared with a view's bound."""
    from ontology_poc_generator.object_views import _formula_holds as holds   # object_views reads the workspace's modules this one is read by
    return int(holds(value, op, bound))


def _holds(e: str, op: str, bound: float) -> tuple[str, list]:
    """object_views._formula_holds(e, op, bound) as 1 or 0: formula_number of the value (a yes/no as 1 or 0, an empty or unreadable value never kept)
    compared with the bound. A plain decimal further from the bound than MARGIN is compared by SQLite; any other value by Python."""
    sign, margin = FORMULA_SIGNS[op], MARGIN * max(1.0, abs(bound))
    return once(e, lambda e: (f'(CASE WHEN {e} IS NULL THEN 0 WHEN {_plain(e)} AND abs(CAST({e} AS REAL) - ?) > ? THEN CAST({e} AS REAL) {sign} ? '
                              f'ELSE IFNULL({HOLDS}({e}, ?, ?), 0) END)', [bound, margin, bound, op, bound]))


def _carries(value, target) -> int | None:
    """A key that holds `target` in one of its parts between '|' (ontology_questions._found_elsewhere: 4732|GS03F102CA carries GS03F102CA)."""
    return None if value is None else int(target in {normalize_value(part) for part in str(value).split('|')})


# --- the reader --------------------------------------------------------------------------------------------------------------------------------------------

def _int_if_whole(v):
    return int(v) if float(v).is_integer() else v


class Rows:
    """The rows of the workspace's datasets as one person may read them (row rules applied, hidden columns absent), read in SQLite. Made by
    workspace_questions._inputs and kept in the engine's bundle (ontology_questions.ROWS_IN_SQL); every method answers as the Python engine would on the same
    rows, or raises _NotHere (caught by the caller, which counts it). The rows are the reader's (sc['reader'], reader_rows.where): every statement on a
    dataset's table carries the reader's marker and limit."""

    def __init__(self, conn, sc: dict, alias: dict, derived_fields=(), formulas: dict | None = None, views: dict | None = None, pairs: dict | None = None):
        self.conn = conn
        self.pairs = pairs or {}   # a many-to-many relation on a shared key -> {'from', 'to', 'from_cols', 'to_cols', 'cap'} (workspace_questions._pair_specs)
        self.derived = set(derived_fields)   # "table.column" of the derived properties: not in the stored table
        self.formulas = formulas or {}   # "table.column" -> derived_properties.sql_of of it: its SQL, or why it is worked out in Python
        self.views = views or {}   # a confirmed view's name -> {'filters', 'labels': {column: {code: label}}, 'formulas': {property: "table.column"}, 'latest'}
        self.refused = None   # why a reader within() views works nothing out here (every answer is then the Python engine's, counted)
        self.chosen = {}   # within(): a view's name -> (its table's alias, its condition, the parameters)
        self.tables = {}   # source alias -> {'name', 'rid', 'columns' (readable), 'stored', 'text', 'rule': (sql, params), 'limit_key', 'limited', 'reader_rule', 'guard' (_guard)}
        reader = sc['reader'] if 'reader' in sc else reader_rows.reader_of(conn, sc['user'])
        self._unique = {}
        self.where = next((f for _, n, f in conn.execute('PRAGMA database_list') if n == 'main'), '') or ''   # the workspace file ('' in memory: never kept)
        by_name = {}
        for t in sc['types'].values():
            by_name.setdefault(t['dataset']['name'], []).append(t)
        for name, held in by_name.items():
            if name not in alias:
                continue
            table = _quote(held[0]['dataset']['table_name'])
            found = conn.execute(f'PRAGMA main.table_info({table})').fetchall()
            stored = [c[1] for c in found]
            hidden = set().union(*(t['hidden'] for t in held))
            made = conn.execute('SELECT id, file_sha256, imported_at FROM dataset WHERE table_name = ?', (held[0]['dataset']['table_name'],)).fetchone()
            self.tables[alias[name]] = {'name': table, 'made': (self.where, *(made or ())), 'rid': table_row(conn, table), 'stored': stored, 'columns': {c for c in stored if c not in hidden},
                                        'text': bool(stored) and all((c[2] or '').upper() == 'TEXT' for c in found),
                                        'rule': reader_rows.where(conn, held[0]['dataset'], reader, stored, _quote),
                                        'limit_key': reader.limit(conn, name).key}
            self.tables[alias[name]]['limited'] = reader.limit(conn, name).clauses is not None   # its guard (_guard) is worked out when a formula on it is read
            self.tables[alias[name]]['reader_rule'] = self.tables[alias[name]]['rule']   # the reader's own rule: within() narrows 'rule' by a view, never this
        register(conn)

    @contextmanager
    def _reading(self):
        """One read transaction for everything one answer reads."""
        began = not self.conn.in_transaction
        if began:
            self.conn.execute('BEGIN')
        try:
            yield
        finally:
            if began:
                self.conn.execute('COMMIT')

    def _ask(self, what: str, work):
        if not ON:
            return None
        if self.refused is not None:
            fell_back(what, self.refused)
            return None
        outer = None
        try:
            with self._reading(), self._deadline() as outer:
                got = work()
        except _NotHere as exc:
            fell_back(what, exc.why)
            return None
        except sqlite3.Error as exc:
            if isinstance(exc, sqlite3.OperationalError) and 'interrupted' in str(exc):
                if outer is not None:   # the deadline of the work this answer is part of (pipelines.deadline): it says so in its own words
                    raise
                _refused(what, 'refused: statement past its time limit')
                # refused, not handed to the Python engine: it has no deadline of its own and would take longer still
                from ontology_poc_generator.workspace_questions import QaRefused   # workspace_questions reads this module
                raise QaRefused(time_limit_words(), 409) from None
            if isinstance(exc, sqlite3.OperationalError) and 'decode to UTF-8' in str(exc):
                fell_back(what, 'a stored value that is not UTF-8 text')   # read into Python, it is refused there as it always was
                return None
            if isinstance(exc, sqlite3.OperationalError) and 'JSON cannot hold BLOB' in str(exc):
                fell_back(what, 'a stored value that is not text')   # a measure's values are handed over as JSON; Python reads the bytes as they are
                return None
            # a statement this module wrote that SQLite refused: the Python engine answers, and the log says so loudly
            LOG.warning('query_sql: %s failed in SQLite, worked out in Python: %s', what, exc)
            fell_back(what, f'SQLite error: {exc}')
            return None
        _ran(what)
        return got

    def _deadline(self):
        """statement_deadline on this reader's connection."""
        return statement_deadline(self.conn)

    # --- views: rows chosen by a condition -------------------------------------------------------------------------------------------------------------

    def within(self, views: list[dict]) -> 'Rows':
        """A reader of the rows these views keep (workspace_questions' engine views: 'name', 'source'), of the rows this one reads: each view's condition
        joins the row rule of its table (a dataset two types read is chosen for both, as choose_rows does). A filter and a derived condition are row-local, so
        "rule and view" keeps what "the readable rows, then kept_positions" keeps. A new reader: this one, which other answers read, is not changed. A view
        whose condition is not written here (latest per key, a column this person cannot read, a formula worked out in Python) makes every answer of the new
        reader the Python engine's, counted by why."""
        other = copy.copy(self)
        other.tables = {k: dict(t) for k, t in self.tables.items()}
        other._unique, other.chosen = {}, {}
        other.base = {k: t['rule'] for k, t in self.tables.items()}
        try:
            for v in views:
                alias, sql, params = self._chooses(v)
                rule, more = other.tables[alias]['rule']
                other.tables[alias]['rule'] = (f'(CASE WHEN ({rule}) THEN ({sql}) ELSE 0 END)', [*more, *params])   # the view read only on the reader's rows
                chosen = hashlib.sha256(json.dumps([sql, params], ensure_ascii=False).encode()).hexdigest()[:16]
                other.tables[alias]['limit_key'] = f'{other.tables[alias]["limit_key"]}+view:{chosen}'   # KEY_CHECKS: the limit and the view's condition
                other.tables[alias].pop('blobs', None)   # asked again over the rows the view keeps, as the Python engine reads them
                other.chosen[v['name']] = (alias, sql, params)
        except _NotHere as exc:
            other.refused = exc.why
        return other

    def _chooses(self, v: dict) -> tuple[str, str, list]:
        """(the alias of the view's table, the SQL true of a row it keeps, the parameters): object_views.kept_positions on one row."""
        spec = self.views.get(v['name'])
        if spec is None:
            raise _NotHere('a view this reader was not given')
        if spec['latest']:   # one row per key: which row is kept depends on the others, so it is no condition on a row
            raise _NotHere('a view with latest per key')
        table = self.tables.get(v['source'])
        if table is None:
            raise _NotHere('a view on a table this reader does not hold')
        parts, params = [], []
        for f in spec['filters']:   # a confirmed code by its spelling: A and a, 1 and 1.0 are two codes
            if f['column'] not in table['columns']:   # never in scope (scope: a meaning of a column this person cannot read is none); refused all the same
                raise _NotHere('a view on a column this person cannot read')
            if spec['labels'].get(f['column']) is None:
                raise _NotHere('a view on a meaning this person cannot read')
            wanted = {code_spelling(c) for c, label in spec['labels'][f['column']].items() if label == f['label']}
            read = _spelling(_quote(f['column']))
            blank = f' OR {read} IS NULL' if None in wanted else ''
            parts.append(f'IFNULL(({read} IN (SELECT value FROM json_each(?)){blank}), 0) = {1 if f["op"] == "is" else 0}')
            params.append(json.dumps(sorted(w for w in wanted if w is not None)))
        for d in spec['derived']:   # a row with no value for the formula is not kept
            field = spec['formulas'].get(d['property'])
            if field is None or field not in self.derived:
                raise _NotHere('a view whose formula is worked out in Python')
            sql, more = _holds(self._formula(table, field), d['op'], float(d['value']))
            parts.append(f'{sql} = 1')
            params += more
        return v['source'], ' AND '.join(parts) or '1', params

    def view_rows(self, name: str):
        """How many of the rows this person may read the view keeps (keyless rows too: named_views.name_views' 'rows', len(positions) in Python), for a
        reader within() it; None when it is worked out in Python."""
        return self._ask('view_rows', lambda: self._view_rows(name))

    def _view_rows(self, name: str) -> int:
        alias, sql, params = self.chosen[name]
        rule, more = self.base[alias]
        return self.conn.execute(f'SELECT COUNT(*) FROM {self.tables[alias]["name"]} WHERE (CASE WHEN ({rule}) THEN ({sql}) ELSE 0 END)', [*more, *params]).fetchone()[0]

    # --- a type as rows ------------------------------------------------------------------------------------------------------------------------------------

    def _type(self, types: dict, key: str) -> dict:
        """{'key', 'source', 'table', 'keys': [(logical, column)] sorted, 'identity': {"table.column": logical}} for a type read by its key from one table."""
        t = types.get(key)
        pops = (t or {}).get('populated_from') or []
        if len(pops) != 1:
            raise _NotHere('a type read from more than one table')
        pop = pops[0]
        if pop.get('where') or pop.get('transform') not in (None, 'none'):
            raise _NotHere('a type with conditions or a key transform')
        table = self.tables.get(pop.get('source'))
        if table is None:
            raise _NotHere('a type read from a table this reader does not hold')
        self._all_text(table)
        ident = pop.get('identity') or {}
        if not ident or any('[].' in str(p) for p in ident.values()):
            raise _NotHere('a key in a list')
        keys = [(k, ident[k]) for k in sorted(ident)]
        return {'key': key, 'source': pop['source'], 'table': table, 'keys': keys, 'identity': {f'{pop["source"]}.{p}': k for k, p in ident.items()}}

    def _all_text(self, table: dict) -> None:
        """Every column declared TEXT and no cell holding a BLOB (a TEXT column keeps one as it is): the readings here are those of text. The Python engine
        reads a BLOB as bytes, and str() of them where it compares values. Kept per dataset version, as KEY_CHECKS is."""
        if not table['text']:
            raise _NotHere('a table with a column not stored as text')
        if 'blobs' not in table:
            rule, params = table['rule']
            last = self.conn.execute(f'SELECT MAX({table["rid"]}) FROM {table["name"]} WHERE ({rule})', params).fetchone()[0]
            cache = ('blobs', *table['made'], table['name'], last, table['limit_key'])
            with _COUNTS:
                known = KEY_CHECKS.get(cache) if self.where else None
            if known is None:   # over the reader's rows: whether a hidden row holds a BLOB says nothing to them, nor which engine answers
                held = ' OR '.join(f"typeof({_quote(c)}) = 'blob'" for c in table['stored'])
                known = bool(self.conn.execute(f'SELECT EXISTS (SELECT 1 FROM {table["name"]} WHERE ({rule}) AND ({held}))', params).fetchone()[0])
                with _COUNTS:
                    KEY_CHECKS[cache] = known
            table['blobs'] = known
        if table['blobs']:
            raise _NotHere('a table holding a value that is not text')

    def _col(self, info: dict, column: str) -> str:
        return _quote(column) if column in info['table']['columns'] else 'NULL'

    def _keyed(self, info: dict) -> str:
        """The row makes an object: every key part has a key (workspace_key is not None)."""
        return ' AND '.join(f"IFNULL({_key(self._col(info, c))} <> '', 0)" for _, c in info['keys'])

    def _key_parts(self, info: dict) -> list[str]:
        return [_key(self._col(info, c)) for _, c in info['keys']]

    def _where(self, info: dict) -> tuple[str, list]:
        """The rows of the type's table that make its objects, as this person may read them. Once _check_unique found every such row keyed, the key test is
        left out (it is the costliest part of the condition)."""
        rule, params = info['table']['rule']
        keyed = self._unique.get(info['key'])
        return (f'({rule})' if keyed and keyed[1] else f'({rule}) AND {self._keyed(info)}'), list(params)

    def _check_unique(self, info: dict) -> None:
        """Each object is one row: no two rows this person may read have one key. Otherwise an object reads the values of several rows, and the Python
        engine works out what that means (_repeats, the merged groups). A stored dataset version is never changed, so the answer is kept per table, its last
        row, the key, the row rule and the key columns this person may read (KEY_CHECKS)."""
        if info['key'] not in self._unique:
            table, (rule, params) = info['table'], info['table']['rule']
            last = self.conn.execute(f'SELECT MAX({table["rid"]}) FROM {table["name"]} WHERE ({rule})', params).fetchone()[0]
            cache = (*table['made'], table['name'], last, tuple(info['keys']), table['limit_key'], tuple(c in table['columns'] for _, c in info['keys']))
            with _COUNTS:
                known = KEY_CHECKS.get(cache) if self.where else None
            if known is None:
                parts, keyed = self._key_parts(info), self._keyed(info)
                distinct = parts[0] if len(parts) == 1 else f'json_array({", ".join(parts)})'
                rows, made, keys = self.conn.execute(f'SELECT COUNT(*), COALESCE(SUM({keyed}), 0), COUNT(DISTINCT CASE WHEN {keyed} THEN {distinct} END) '
                                                     f'FROM {table["name"]} WHERE ({rule})', params).fetchone()
                known = (made == keys, rows == made)
                with _COUNTS:
                    if len(KEY_CHECKS) > 1000:
                        KEY_CHECKS.clear()
                    KEY_CHECKS[cache] = known
            self._unique[info['key']] = known
        if not self._unique[info['key']][0]:
            raise _NotHere('a key that repeats')

    def _elsewhere(self, types: dict, start: str, wanted: list) -> None:
        """ontology_questions._found_elsewhere when it finds nothing: no other kind of object has exactly one object whose key (or a part of it between '|')
        reads as a wanted value. When one has, the Python engine says which and how many start objects it is linked to (_NotHere)."""
        targets = [normalize_value(v) for v in wanted]
        for key in types:
            if key == start:
                continue
            info = self._type(types, key)
            where, params = self._where(info)
            parts = self._key_parts(info)
            distinct = parts[0] if len(parts) == 1 else f'json_array({", ".join(parts)})'
            counts, more = [], []
            for target in targets:
                carries = ' OR '.join(f"{_normal(p)} = ? OR (instr({p}, '|') > 0 AND {CARRIES}({p}, ?))" for p in parts)
                counts.append(f'COUNT(DISTINCT CASE WHEN {carries} THEN {distinct} END)')
                more += [target, target] * len(parts)
            found = self.conn.execute(f'SELECT {", ".join(counts)} FROM {info["table"]["name"]} WHERE {where}', [*more, *params]).fetchone()
            if 1 in found:
                raise _NotHere('a value one object of another kind has')

    def _value(self, info: dict, field: str) -> str:
        """The value an object holds in `field`, as ontology_questions._matcher reads it (values()): its key part for a key field, else the stored text, NULL
        for none (NULL, '' or a column this person may not read)."""
        logical = info['identity'].get(field)
        if logical is not None:
            return _key(self._col(info, dict(info['keys'])[logical]))
        source, _, path = field.partition('.')
        if field in self.derived:
            return 'NULL' if source != info['source'] else self._formula(info['table'], field)
        if '[].' in path:
            raise _NotHere('a value in a list')
        if source != info['source']:
            return 'NULL'
        return f"NULLIF({self._col(info, path)}, '')"

    def _formula(self, table: dict, field: str) -> str:
        """A per-row formula's value on a row of `table`, as the Python engine reads the column _inputs adds for it (the text evaluate gives, NULL for none
        or ''). Its SQL names the table's own columns, unqualified: it is read where the table is the one table of the FROM."""
        from ontology_poc_generator.derived_properties import text_sql   # see register
        d = self.formulas.get(field)
        if not isinstance(d, dict):
            raise _NotHere(d if isinstance(d, str) else 'a derived property')
        if any(c not in table['columns'] for c in d['fields']):   # never in scope (scope: derived_visible); refused all the same
            raise _NotHere('a derived property reading a column this person cannot read')
        guard = self._guard(table)
        if guard is None:   # every row is the reader's
            return f"NULLIF({text_sql(d)}, '')"
        if guard is False:
            raise _NotHere('a row rule SQLite would read otherwise')
        # under the reader's rule, written in: whatever order SQLite reads a WHERE in, a formula is never worked out on a row kept from them
        return f"NULLIF((CASE WHEN {guard} THEN {text_sql(d)} END), '')"

    def _guard(self, table: dict):
        """The reader's own rule on `table` with its values written in (row_sql.inline of 'reader_rule', never of a view's narrowed 'rule'), worked out the
        first time a formula on the table is read and kept for the question: None when a row rule limits none of its rows, False when the rule has no such
        text."""
        if 'guard' not in table:
            table['guard'] = (inline(self.conn, *table['reader_rule']) or False) if table['limited'] else None
        return table['guard']

    def _condition(self, info: dict, w: dict, normalizer) -> tuple[str, list]:
        """has(object, w) of ontology_questions._matcher, without `not`, as 1 or 0."""
        return once(self._value(info, w['field']), lambda e: self._condition_on(info, w, normalizer, e))

    def _condition_on(self, info: dict, w: dict, normalizer, e: str) -> tuple[str, list]:
        if 'range' in w:
            if w.get('kind') != 'number':
                raise _NotHere('a range of dates')
            parts, params = [], []
            for key, raw in w['range'].items():
                sql, more = _compare(e, key, to_number(raw))
                parts.append(sql)
                params += more
            return f'(CASE WHEN {e} IS NULL THEN 0 ELSE IFNULL(({" AND ".join(parts)}), 0) END)', params
        form = normalizer(info['key'], w['field'])
        wanted = {form(c) for c in w.get('codes', [w['equals']])}
        listed = json.dumps(sorted(v for v in wanted if v is not None))
        if form is code_spelling:
            read = _spelling(e)
        elif form is normalize_value:
            read = _normal(e)
        else:   # a key field: the value is its key part already (workspace_key of it is itself)
            read = e
        blank = f' OR {read} IS NULL' if None in wanted else ''
        return f'IFNULL(({e} IS NOT NULL AND ({read} IN (SELECT value FROM json_each(?)){blank})), 0)', [listed]

    # --- run_query ----------------------------------------------------------------------------------------------------------------------------------------

    def run_query(self, ctx: dict):
        return self._ask('run_query', lambda: self._run(ctx))

    def _walk(self, types: dict, relations: dict, here: dict, key: str) -> tuple[dict, list[str]]:
        """(the type reached, the columns of `here`'s table that name its key, in its key order) for one step from a row to the one object it names."""
        r = relations.get(key) or {}
        if r.get('cardinality') == 'many_to_many':
            raise _NotHere('a many-to-many walk')
        bound = [e for e in ('from', 'to') if r.get(f'{e}_identity') is not None]
        if len(bound) != 1:
            raise _NotHere('a relation bound at both ends or neither')
        end = bound[0]
        other = 'to' if end == 'from' else 'from'
        if r[other] != here['key'] or r[end] == here['key'] or r.get('source') != here['source']:
            raise _NotHere('a walk from the one side')
        there = self._type(types, r[end])
        binding = r[f'{end}_identity']
        if sorted(binding) != [k for k, _ in there['keys']] or any('[].' in str(c) for c in binding.values()):
            raise _NotHere('a relation that names another key than its type has')
        return there, [binding[k] for k, _ in there['keys']]

    def _many(self, types: dict, relations: dict, base: dict, dims: list, paths: list) -> dict | None:
        """The walk across a many-to-many relation on a shared key a query takes, or None when it takes none: one group on a field of the other end, or a
        count of the objects reached, from either end. {'there': the other end's type, 'here' / 'other': the columns each end matches on, in pair order,
        'relation'}. Any other walk across a many-to-many relation is worked out in Python (counted), as is one through a link table, over the rows a view
        chose, or past the pairs a question may read (the Python engine refuses that question in its words)."""
        crossing = [k for path in paths for k in path if (relations.get(k) or {}).get('cardinality') == 'many_to_many']
        if not crossing:
            return None
        key = crossing[0]
        if paths != [(key,)] or len(dims) > 1:
            raise _NotHere('a many-to-many walk')
        spec = self.pairs.get(key)
        if spec is None:
            raise _NotHere('a many-to-many walk through a link table')
        if self.chosen:   # the pairs are read over the readable rows, the objects over the rows the view chose: the Python engine joins the two
            raise _NotHere('a many-to-many walk over the rows a view chose')
        end = 'to' if spec['from'] == base['key'] else 'from'
        if spec[end] == base['key'] or base['key'] not in (spec['from'], spec['to']):
            raise _NotHere('a many-to-many walk')
        there = self._type(types, spec[end])
        self._check_unique(base)
        self._check_unique(there)
        here_cols, other_cols = spec[f'{"from" if end == "to" else "to"}_cols'], spec[f'{end}_cols']
        if self._pair_count(base, here_cols, there, other_cols) > spec['cap']:
            raise _NotHere('more pairs than a question may read')
        return {'there': there, 'here': here_cols, 'other': other_cols, 'relation': relations[key]}

    def _pair_count(self, a: dict, a_cols: list, b: dict, b_cols: list) -> int:
        """workspace_questions._shared_pairs' count: the pairs of rows this person may read (keyed or not) whose matching parts read alike as keys, none
        empty. Kept per dataset version, as KEY_CHECKS is."""
        def side(info, columns):
            table, (rule, params) = info['table'], info['table']['rule']
            last = self.conn.execute(f'SELECT MAX({table["rid"]}) FROM {table["name"]} WHERE ({rule})', params).fetchone()[0]
            parts = [f"NULLIF({_key(self._col(info, c))}, '')" for c in columns]
            names = ', '.join(f'p{j}' for j in range(len(parts)))
            sql = (f'(SELECT {names}, COUNT(*) AS n FROM (SELECT {", ".join(f"{p} AS p{j}" for j, p in enumerate(parts))} FROM {table["name"]} WHERE ({rule})) '
                   f'WHERE {" AND ".join(f"p{j} IS NOT NULL" for j in range(len(parts)))} GROUP BY {names})')
            return (*table['made'], table['name'], last, table['limit_key'], tuple(columns), tuple(c in table['columns'] for c in columns)), sql, list(params)
        (ka, sa, pa), (kb, sb, pb) = side(a, a_cols), side(b, b_cols)
        cache = ('pairs', *ka, *kb)
        with _COUNTS:
            known = KEY_CHECKS.get(cache) if self.where else None
        if known is None:
            on = ' AND '.join(f'x.p{j} = y.p{j}' for j in range(len(a_cols)))
            known = self.conn.execute(f'SELECT COALESCE(SUM(x.n * y.n), 0) FROM {sa} x JOIN {sb} y ON {on}', [*pa, *pb]).fetchone()[0]
            with _COUNTS:
                if len(KEY_CHECKS) > 1000:
                    KEY_CHECKS.clear()
                KEY_CHECKS[cache] = known
        return known

    def _many_groups(self, ctx, far, over, match, all_held, keys_sql, proved, measured, starts_measured, path, shown_share, best, lowest) -> dict:
        """The groups of a walk across a many-to-many relation on a shared key, as ontology_questions works them out: a start object is one member of each group
        an object it reaches gives (counted, shared and added up once there, in the order of the rows), one without a value when none gives a group; one in
        several groups is in the overlap, and one that reaches a group through several objects is in that group's merged line."""
        from ontology_poc_generator.ontology_questions import MAX_GROUPS, MAX_MERGED
        dims, measure, share, bundle, label = ctx['dims'], ctx['measure'], ctx['share'], ctx['bundle'], ctx['label']
        there, d = far['there'], dims[0]
        m = bundle.get('meanings_by_type', {}).get(there['key'], ctx['meanings'])
        named = lambda parts: ' · '.join(str(v) for v in parts)
        text = lambda parts: '、'.join(str(v) for v in parts)
        reached = f'FROM s JOIN e ON {match} WHERE {all_held} AND e.f0 IS NOT NULL'
        counts, hits, members, shown_as = {}, {}, {}, {}
        ordered = f', {_in_order("m", "r")}' if measure else ''   # the measure's values of each group's members, in the order of the rows
        rows = over(f'SELECT g, COUNT(*), COALESCE(SUM(sh), 0){ordered} FROM '
                    f'(SELECT DISTINCT e.f0 AS g, s.r AS r, {"s.sh" if share else "0"} AS sh{", s.m AS m" if measure else ""} {reached}) GROUP BY g')
        for got in rows:
            key = shown(m, d['field'], got[0])
            if key in counts:   # two values shown as one group: a start object reaching both is one member of it, which a count by value cannot tell
                raise _NotHere('two values shown as one group')
            shown_as[got[0]] = key
            counts[key], hits[key] = got[1], got[2]
            if measure:
                read, _ = _numbers(_ordered(got[3]))
                members[key] = (read, got[1] - len(read))
        nothing = f'FROM s WHERE {all_held} AND NOT EXISTS (SELECT 1 FROM e WHERE {match} AND e.f0 IS NOT NULL)'
        without = over(f'SELECT COUNT(*) {nothing}')[0][0]
        left_out = [text(g) for g in over(f'SELECT {keys_sql} {nothing} ORDER BY s.r LIMIT 3')] if without else []
        several = f'FROM s WHERE {all_held} AND (SELECT COUNT(DISTINCT e.f0) FROM e WHERE {match}) > 1'
        in_several = over(f'SELECT COUNT(*) {several}')[0][0]
        overlap = {'objects': in_several, 'start': label(ctx['start']), 'relations': [far['relation'].get('label') or far['relation']['key']],
                   'examples': [named(g) for g in over(f'SELECT {keys_sql} {several} ORDER BY s.r LIMIT 3')]} if in_several else None
        parts = ', '.join(f'e.k{i}' for i in range(len(there['keys'])))
        merged = {}   # group -> {start row: how many objects it reaches the group through}, and the objects' keys
        for got in over(f'SELECT g, r, n, {", ".join(f"k{i}" for i in range(len(there["keys"])))} FROM (SELECT e.f0 AS g, s.r AS r, {parts}, '
                        f'COUNT(*) OVER (PARTITION BY e.f0, s.r) AS n {reached}) WHERE n > 1'):
            line = merged.setdefault(shown_as[got[0]], ({}, set()))
            line[0][got[1]] = got[2]
            line[1].add(named(got[3:]))
        evidence = [{'group': key, 'starts': len(per_start), 'objects': max(per_start.values()), 'start': label(ctx['start']), 'reached': label(there['key']),
                     'examples': sorted(objects)[:3]} for key, (per_start, objects) in sorted(merged.items())[:MAX_MERGED]]
        shown_groups = min(best or MAX_GROUPS, MAX_GROUPS)
        unread = []
        if measure:
            per_group = {k: measured(read, skipped) for k, (read, skipped) in members.items()}
            unread = sorted(k for k in counts if per_group[k]['value'] is None)
            ranked = sorted((k for k in counts if per_group[k]['value'] is not None), key=lambda k: (per_group[k]['value'] if lowest else -per_group[k]['value'], k))
            groups = [[k, per_group[k]['value'], per_group[k]['counted']] for k in ranked[:shown_groups]]
            score = lambda k: per_group[k]['value']
        elif share:
            ranked = sorted(counts, key=lambda k: (hits[k] / counts[k] if lowest else -hits[k] / counts[k], -counts[k], k))
            groups = [[k, hits[k], counts[k]] for k in ranked[:shown_groups]]
            score = lambda k: (hits[k] / counts[k], counts[k])
        else:
            ranked = sorted(counts, key=lambda k: (counts[k] if lowest else -counts[k], k))
            groups = [[k, counts[k]] for k in ranked[:shown_groups]]
            score = lambda k: counts[k]
        tied = sum(score(k) == score(ranked[shown_groups - 1]) for k in ranked[shown_groups:]) if best and len(ranked) > shown_groups else 0
        model = set(bundle.get('model_written') or ())
        return proved({'status': 'answered' if ranked else 'no_data', 'path': path,
                       'answer': {'groups': groups, 'total_groups': len(ranked), 'without_value': without,
                                  **({'groups_model_written': True} if d['field'] in model else {}),
                                  **({'without_value_examples': left_out} if left_out else {}), **({'share': shown_share} if share else {}), **({'tied_beyond_top': tied} if tied else {}), **({'order': 'smallest'} if lowest else {}),
                                  **({'unread_groups': {'count': len(unread), 'examples': unread[:3]}} if unread else {}),
                                  **({'measure': starts_measured()} if measure and not ctx['cumulative'] else {})}},
                      merged=evidence, merged_total=len(merged), overlap=overlap)

    def _run(self, ctx: dict):
        from ontology_poc_generator.ontology_questions import _identity_fields, _labels, _path_text, condition_normalizer, link_no_data, link_note, link_path, link_plan, range_text, shown_groups_of
        types, relations, label, start, where = ctx['types'], ctx['relations'], ctx['label'], ctx['start'], ctx['where']
        measure, share, dims, query, meanings, bundle = ctx['measure'], ctx['share'], ctx['dims'], ctx['query'], ctx['meanings'], ctx['bundle']
        cumulative = ctx['cumulative']
        if ctx.get('card'):
            raise _NotHere('a data-meaning card')
        if bundle.get('repeat_rules') or ctx['ontology'].get('value_aliases'):
            raise _NotHere('a repeated-key choice or a value alias')
        if measure and measure.get('derived'):
            raise _NotHere('a derived measure')
        if any(d.get('by') for d in dims):
            raise _NotHere('a month or year group')
        base = self._type(types, start)
        self._check_unique(base)
        normalizer = condition_normalizer(types, bundle)

        # the start rows: their number, key parts, the values read and every condition, as columns of s
        cols, params = [f'{base["table"]["rid"]} AS r'], []
        cols += [f'{p} AS k{i}' for i, p in enumerate(self._key_parts(base))]
        nkeys = len(base['keys'])
        for i, w in enumerate(where):
            sql, more = self._condition(base, w, normalizer)
            cols.append(f'{sql} AS c{i}')
            params += more
            if 'range' in w:
                e = self._value(base, w['field'])
                cols += [f'{_unreadable(e)} AS u{i}', f'{e} AS v{i}']
        if share:
            sql, more = self._condition(base, share, normalizer)
            cols.append(f'{sql} AS sh')
            params += more
        if measure:
            cols.append(f'{self._value(base, measure["field"])} AS m')

        # the objects walked to: one row each (the walk is from a row to the one object its columns name), joined on its key parts
        tree = {(): {'alias': 's', 'type': base, 'fields': {}, 'binds': []}}
        paths = [tuple(d['via']) for d in dims] + ([tuple(query.get('via') or [])] if not dims and query.get('via') else [])
        far = self._many(types, relations, base, dims, paths)   # a walk across a many-to-many relation on a shared key: its own statements, below
        if far is not None:
            paths = []
            cols += [f"NULLIF({_key(self._col(base, c))}, '') AS p{j}" for j, c in enumerate(far['here'])]
        for path in paths:
            for n in range(1, len(path) + 1):
                if path[:n] in tree:
                    continue
                parent = tree[path[:n - 1]]
                there, columns = self._walk(types, relations, parent['type'], path[n - 1])
                self._check_unique(there)
                alias = f'y{len(tree)}'
                tree[path[:n]] = {'alias': alias, 'type': there, 'fields': {}, 'binds': []}
                parent['binds'].append((alias, columns))
        for d in dims if far is None else ():
            node = tree[tuple(d['via'])]
            node['fields'].setdefault(d['field'], len(node['fields']))
        ctes, joins, jparams = [], [], []
        if far is not None:   # e: the objects at the other end, each with its matching parts (as keys are read) and the field grouped on
            there = far['there']
            reads = [f'{p} AS k{i}' for i, p in enumerate(self._key_parts(there))] + [f"NULLIF({_key(self._col(there, c))}, '') AS p{j}" for j, c in enumerate(far['other'])]
            reads += [f'{self._value(there, dims[0]["field"])} AS f0'] if dims else []
            where_e, more = self._where(there)
            ctes.append(f'e AS MATERIALIZED (SELECT {", ".join(reads)} FROM {there["table"]["name"]} WHERE {where_e})')
            jparams += more
        for path, node in tree.items():
            info = node['type']
            reads = [f'{self._value(info, f)} AS f{j}' for f, j in node['fields'].items()]
            reads += [f'{_key(self._col(info, c))} AS b_{child}_{i}' for child, columns in node['binds'] for i, c in enumerate(columns)]
            if not path:
                cols += reads
                continue
            where_y, more = self._where(info)
            inner = [f'{p} AS k{i}' for i, p in enumerate(self._key_parts(info))] + reads
            ctes.append(f'{node["alias"]} AS MATERIALIZED (SELECT {", ".join(inner)} FROM {info["table"]["name"]} WHERE {where_y})')
            jparams += more
            parent = tree[path[:-1]]['alias']
            joins.append(f'LEFT JOIN {node["alias"]} ON ' + ' AND '.join(f'{node["alias"]}.k{i} = {parent}.b_{node["alias"]}_{i}' for i in range(len(info['keys']))))
        joined = ' '.join(joins)
        where_s, wparams = self._where(base)

        def statement(select: str, tail: str = '', once: bool = False, body: str | None = None) -> tuple[str, list]:
            """`once`: s is worked out once into a temporary table (a column of s read several times is otherwise worked out again for each read). `body`:
            a statement of its own over s (and e) in place of SELECT … FROM s."""
            withs = ', '.join([*ctes, f's AS {"MATERIALIZED " if once else ""}(SELECT {", ".join(cols)} FROM {base["table"]["name"]} WHERE {where_s})'])
            return f'WITH {withs} {body if body is not None else f"SELECT {select} FROM s {joined} {tail}"}', [*jparams, *params, *wparams]

        def one(select: str, tail: str = '', once: bool = False):
            return self.conn.execute(*statement(select, tail, once)).fetchone()

        def many(select: str, tail: str = '', once: bool = False):
            return self.conn.execute(*statement(select, tail, once)).fetchall()

        def over(body: str) -> list:
            return self.conn.execute(*statement('', body=body)).fetchall()
        match = ' AND '.join(f's.p{j} = e.p{j}' for j in range(len(far['here']))) if far is not None else ''
        name = lambda field: field.partition('.')[2]
        named = lambda parts: ' · '.join(str(v) for v in parts)
        text = lambda parts: '、'.join(str(v) for v in parts)
        keys_sql = ', '.join(f's.k{i}' for i in range(nkeys))
        held = lambda n: ' AND '.join(_kept(w, i) for i, w in enumerate(where[:n])) or '1'
        all_held = held(len(where))
        plan, by = link_plan(query, relations)   # how each walk treats the start objects with no linked object: the query's choice, or the relations' defaults
        if plan and far is not None:
            raise _NotHere('a treatment of links across a many-to-many relation')
        found = lambda mode: ' AND '.join(f'{tree[w]["alias"]}.k0 IS NOT NULL' for w, m in plan if m == mode) or '1'   # the walks found an object (a row this reader may not read is not one)
        linked_inner, linked_kept = found('inner'), found('kept')
        filtered = all_held   # the objects the filters leave, links or not
        if plan:
            all_held = f'{all_held} AND {linked_inner}'

        # one pass over the start rows: how many objects each filter left, how many values it could not read, the measure's values of the objects each
        # filter removed and of the objects left (in the order of the rows: a sum is added up in that order), the share, the objects walked to
        lookup = _identity_fields(types[start]) if all(len(pop.get('identity') or {}) == 1 for pop in types[start].get('populated_from') or []) else {}
        ranged = [i for i, w in enumerate(where) if 'range' in w]
        removing = [i for i, w in enumerate(where) if measure and not cumulative and w['field'] not in lookup]
        array = lambda condition: f'{_in_order("s.m", "s.r")} FILTER (WHERE {condition} AND s.m IS NOT NULL)'
        select = ['COUNT(*)'] + [f'COALESCE(SUM({held(i + 1)}), 0)' for i in range(len(where))] + [f'COALESCE(SUM({held(i)} AND s.u{i}), 0)' for i in ranged]
        select += [array(f'{held(i)} AND NOT ({_kept(where[i], i)})') for i in removing]
        if measure:
            select.append(array(all_held))
        if share and not dims:
            select.append(f'COALESCE(SUM({all_held} AND s.sh), 0)')
        walked = tree.get(tuple(query.get('via') or [])) if not dims and query.get('via') else None
        if walked is not None:
            parts = [f'{walked["alias"]}.k{i}' for i in range(len(walked['type']['keys']))]
            distinct = parts[0] if len(parts) == 1 else f'json_array({", ".join(parts)})'
            select.append(f'COUNT(DISTINCT CASE WHEN {all_held} AND {parts[0]} IS NOT NULL THEN {distinct} END)')
        if plan:
            select += [f'COALESCE(SUM({filtered} AND {linked_inner}), 0)', f'COALESCE(SUM({filtered} AND {linked_inner} AND {linked_kept}), 0)']
        got = list(one(', '.join(select), once=True))
        linked_after, linked_both = (got.pop(), got.pop())[::-1] if plan else (None, None)   # the objects left once the inner walks are held, and of them those the kept walks also found something for
        everyone, afters = got[0], got[1:1 + len(where)]
        got = got[1 + len(where):]
        odd_counts = dict(zip(ranged, got[:len(ranged)]))
        got = got[len(ranged):]
        removed_texts = dict(zip(removing, got[:len(removing)]))
        got = got[len(removing):]
        texts_left = got.pop(0) if measure else None   # the measure's values of the objects left, in row order
        starts = afters[-1] if where else everyone
        linked_note = None
        if plan:
            linked_note = link_note(plan, by, starts - linked_after, linked_after - linked_both)
            starts = linked_after

        filters = []
        before = everyone
        for i, w in enumerate(where):
            after = afters[i]
            if 'range' in w:
                said = {'range': range_text(name(w['field']), w['range'])}
                if odd_counts[i]:
                    first = [v for (v,) in many(f's.v{i}', f'WHERE {held(i)} AND s.u{i} GROUP BY s.v{i} ORDER BY MIN(s.r) LIMIT 3')]
                    said.update(unreadable=odd_counts[i], unreadable_examples=first)
            else:
                said = {'equals': w['equals'], **({'codes': w['codes']} if 'codes' in w else {}), **({'not': True} if w.get('not') else {}), **_labels(meanings, w)}
            line = {'field': name(w['field']), **said, 'before': before, 'after': after}
            if w['field'] not in lookup:
                gone = f'WHERE {held(i)} AND NOT ({_kept(w, i)})'
                examples = [named(g) for g in many(keys_sql, f'{gone} ORDER BY s.r LIMIT 3')] if after < before else []
                removed = {}
                if i in removed_texts:
                    read = _numbers(_ordered(removed_texts[i]))[0]
                    removed = {'removed_measure': _int_if_whole(sum(read))} if read else {}
                line.update(examples=examples, **removed)
            filters.append(line)
            before = after
        filters = filters if everyone else []

        path, shown_share, best, lowest = _path_text(query, start, where, meanings, dims, ctx['top'], measure, share, label)
        if linked_note:
            path = link_path(path, linked_note)

        def proved(result: dict, elsewhere=(), merged=(), merged_total=0, overlap=None) -> dict:   # ontology_questions' pack, in its order
            if linked_note and isinstance(result.get('answer'), dict):
                result = {**result, 'answer': {**result['answer'], 'links': linked_note}}
            pack = {**({'filters': filters} if filters else {}), **({'overlap': overlap} if overlap else {}), **({'merged': merged} if merged else {}),
                    **({'merged_total': merged_total} if merged_total > len(merged) else {}), **({'found_elsewhere': elsewhere} if elsewhere else {})}
            return {**result, **({'evidence': pack} if pack else {})}

        if not starts and linked_note and linked_note['left_out']:   # the filters left objects, and none of them has a linked object
            return proved(link_no_data(path, linked_note))
        if not starts:
            lacking = [w['equals'] for i, w in enumerate(where)
                       if 'range' not in w and not w.get('not') and normalize_value(w['equals']) and not many('1', f'WHERE s.c{i} = 1 LIMIT 1')]
            if lacking:   # a value no start object has may name another kind of object (_found_elsewhere)
                self._elsewhere(types, start, lacking)
            return proved({'status': 'no_data', 'reason': tr('数据里没有满足筛选条件的对象', 'No object in the data meets the filter'), 'path': path})

        def measured(read: list, skipped: int) -> dict:
            if not read:
                return {'field': name(measure['field']), 'op': measure['op'], 'value': None, 'counted': 0, 'skipped': skipped}
            value = sum(read) if measure['op'] == 'sum' else sum(read) / len(read)
            return {'field': name(measure['field']), 'op': measure['op'], 'value': _int_if_whole(value), 'counted': len(read), 'skipped': skipped}

        def starts_measured() -> dict:
            read, _ = _numbers(_ordered(texts_left))
            return measured(read, starts - len(read))

        if not dims:
            if measure:
                whole = starts_measured()
                if whole['value'] is None:
                    return proved({'status': 'no_data', 'path': path, 'answer': {'total': starts, 'measure': whole},
                                   'reason': tr(f'“{whole["field"]}”里没有一个能读成数字的值（{whole["skipped"]} 个不是数字或为空）', f'No value in "{whole["field"]}" can be read as a number ({whole["skipped"]} are not numbers or are empty)')})
                return proved({'status': 'answered', 'path': path, 'answer': {'total': starts, 'measure': whole}})
            if share:
                return proved({'status': 'answered', 'path': path, 'answer': {'total': starts, 'matched': got[0], 'share': shown_share}})
            found = got[0] if walked is not None else starts
            if far is not None:   # the objects at the other end any start object left reaches, each once
                parts = [f'e.k{i}' for i in range(len(far['there']['keys']))]
                found = over(f'SELECT COUNT(DISTINCT {parts[0] if len(parts) == 1 else f"json_array({chr(44).join(parts)})"}) FROM s JOIN e ON {match} '
                             f'WHERE {all_held}')[0][0]
            return proved({'status': 'answered' if found else 'no_data', 'answer': {'total': found}, 'path': path})

        # groups: each start object has at most one combination of values (one object at the end of each walk, one value in each field)
        if far is not None:
            return self._many_groups(ctx, far, over, match, all_held, keys_sql, proved, measured, starts_measured, path, shown_share, best, lowest)
        dim_sql = [f'{tree[tuple(d["via"])]["alias"]}.f{tree[tuple(d["via"])]["fields"][d["field"]]}' for d in dims]
        dim_meanings = [bundle.get('meanings_by_type', {}).get(tree[tuple(d['via'])]['type']['key'], meanings) for d in dims]
        missing = ' OR '.join(f'{g} IS NULL' for g in dim_sql)
        group_of = lambda values: ' · '.join(shown(m, d['field'], v) for m, d, v in zip(dim_meanings, dims, values))
        counts, hits, without, left_out, members = {}, {}, 0, [], {}
        firsts = {}   # group -> the raw values that gave it: two codes shown alike are one group
        for got in many(f'{", ".join(dim_sql)}, COUNT(*), {"COALESCE(SUM(s.sh), 0)" if share else "0"}' + (f', {_in_order("s.m", "s.r")}' if measure else ''),
                        f'WHERE {all_held} GROUP BY {", ".join(dim_sql)}'):
            values, n, h = got[:len(dims)], got[len(dims)], got[len(dims) + 1]
            if any(x is None for x in values):
                without += n
                continue
            key = group_of(values)
            if measure and key in firsts:   # the members of one group come from two lists, and their sum depends on the order: worked out in Python
                raise _NotHere('two values shown as one group')
            firsts[key] = values
            counts[key] = counts.get(key, 0) + n
            hits[key] = hits.get(key, 0) + h
            if measure:
                read, skipped = _numbers(_ordered(got[len(dims) + 2]))
                members[key] = (read, n - len(read))
        if without:
            left_out = [text(g) for g in many(keys_sql, f'WHERE {all_held} AND ({missing}) ORDER BY s.r LIMIT 3')]
        shown_groups = shown_groups_of(best)
        unread = []
        if measure:
            per_group = {k: measured(read, skipped) for k, (read, skipped) in members.items()}
            unread = sorted(k for k in counts if per_group[k]['value'] is None)
            ranked = sorted((k for k in counts if per_group[k]['value'] is not None), key=lambda k: (per_group[k]['value'] if lowest else -per_group[k]['value'], k))
            groups = [[k, per_group[k]['value'], per_group[k]['counted']] for k in ranked[:shown_groups]]
            score = lambda k: per_group[k]['value']
        elif share:
            ranked = sorted(counts, key=lambda k: (hits[k] / counts[k] if lowest else -hits[k] / counts[k], -counts[k], k))
            groups = [[k, hits[k], counts[k]] for k in ranked[:shown_groups]]
            score = lambda k: (hits[k] / counts[k], counts[k])
        else:
            ranked = sorted(counts, key=lambda k: (counts[k] if lowest else -counts[k], k))
            groups = [[k, counts[k]] for k in ranked[:shown_groups]]
            score = lambda k: counts[k]
        tied = sum(score(k) == score(ranked[shown_groups - 1]) for k in ranked[shown_groups:]) if best and len(ranked) > shown_groups else 0
        model = set(bundle.get('model_written') or ())
        return proved({'status': 'answered' if ranked else 'no_data', 'path': path,
                       'answer': {'groups': groups, 'total_groups': len(ranked), 'without_value': without,
                                  **({'groups_model_written': True} if any(d['field'] in model for d in dims) else {}),
                                  **({'without_value_examples': left_out} if left_out else {}), **({'share': shown_share} if share else {}), **({'tied_beyond_top': tied} if tied else {}), **({'order': 'smallest'} if lowest else {}),
                                  **({'unread_groups': {'count': len(unread), 'examples': unread[:3]}} if unread else {}),
                                  **({'measure': starts_measured()} if measure and not cumulative else {})}})

    # --- what the answer checks and the model's catalog read -------------------------------------------------------------------------------------------

    def held(self, ontology: dict, bundle: dict, meanings: dict | None):
        """answer_checks.column_values: {field: the values its column holds, as its code filters read them, '' for an object with none}."""
        return self._ask('column_values', lambda: self._held(ontology, bundle, meanings))

    def _held(self, ontology: dict, bundle: dict, meanings: dict | None) -> dict:
        from ontology_poc_generator.ontology_questions import _fields, _types
        types = _types(normalize_proposal(ontology))
        out = {}
        for key, t in types.items():
            own = bundle.get('meanings_by_type', {}).get(key, meanings or {})
            fields = set(_fields(t)) & own.keys() & (meanings or {}).keys()
            if not fields:
                continue
            info = self._type(types, key)
            self._check_unique(info)
            where, params = self._where(info)
            for field in sorted(fields):
                exact = meanings[field].get('exact_codes')
                found = [v for (v,) in self.conn.execute(f'SELECT DISTINCT {self._value(info, field)} FROM {info["table"]["name"]} WHERE {where}', params)]
                out.setdefault(field, set()).update({((code_spelling(v) if exact else normalize_value(v)) or '') if v is not None else '' for v in found})
        return out

    def categories(self, ontology: dict, bundle: dict, unlisted=frozenset()):
        """ontology_questions.categorical_values: the fields with at most CATEGORY_LIMIT distinct values that repeat (or are codes), over every row this
        person may read; none of `unlisted`."""
        return self._ask('categorical_values', lambda: self._categories(ontology, bundle, unlisted))

    def _categories(self, ontology: dict, bundle: dict, unlisted=frozenset()) -> dict:
        from ontology_poc_generator.ontology_questions import _fields
        out = {}
        coded = {f for f, m in (bundle.get('meanings') or {}).items() if m.get('labels')}
        for t in normalize_proposal(ontology)['object_types']:
            for field in _fields(t):
                if field in unlisted:
                    continue
                source, _, path = field.partition('.')
                table = self.tables.get(source)
                if table is None:
                    if source in (bundle.get('sources') or {}):
                        raise _NotHere('a table this reader does not hold')
                    continue
                self._all_text(table)
                if field in self.derived:
                    col = self._formula(table, field)   # NULLIF(…, ''): never '' below
                else:
                    if '[].' in path:
                        raise _NotHere('a value in a list')
                    if path not in table['columns']:
                        continue
                    col = _quote(path)
                rule, params = table['rule']
                values = [v for (v,) in self.conn.execute(f"SELECT DISTINCT {col} FROM {table['name']} WHERE ({rule}) AND {col} IS NOT NULL AND {col} <> '' LIMIT {CATEGORY_LIMIT + 1}", params)]
                if not 0 < len(values) <= CATEGORY_LIMIT:
                    continue
                more = len(values) + 1
                filled = self.conn.execute(f"SELECT COUNT(*) FROM (SELECT 1 FROM {table['name']} WHERE ({rule}) AND {col} IS NOT NULL AND {col} <> '' LIMIT {more})", params).fetchone()[0]
                if field in coded or len(values) < filled:
                    out[field] = sorted(values)
        return out

    def picks(self, types: dict, bundle: dict, start: str, where: list, measured: str):
        """answer_checks.picks_objects once the query is read: whether the objects its filter leaves out hold amounts that do not add up to 0."""
        return self._ask('picks_objects', lambda: self._picks(types, bundle, start, where, measured))

    def _picks(self, types: dict, bundle: dict, start: str, where: list, measured: str) -> bool:
        from ontology_poc_generator.ontology_questions import condition_normalizer
        info = self._type(types, start)
        self._check_unique(info)
        normalizer = condition_normalizer(types, bundle)
        kept, params = [], []
        for w in where:
            sql, more = self._condition(info, w, normalizer)
            kept.append(f'({sql}) = {0 if w.get("not") else 1}')
            params += more
        e = self._value(info, measured)
        where_s, wparams = self._where(info)
        out = f'NOT ({" AND ".join(kept) or "1"}) AND {e} IS NOT NULL AND {_spelling(e)} IS NOT NULL'
        rid, name = info['table']['rid'], info['table']['name']
        texts = _ordered(self.conn.execute(f'SELECT {_in_order(e, rid)} FROM {name} WHERE {where_s} AND {out}', [*wparams, *params]).fetchone()[0])
        read, odd = _numbers(texts)
        if odd:
            return True
        return abs(sum(read)) > 1e-9


def _safe(column: str) -> str:
    """A column name as part of one of our aliases: its characters' code points (no quoting needed, never a person's text in the SQL)."""
    return '_'.join(str(ord(c)) for c in str(column))


def _kept(w: dict, i: int) -> str:
    """The object passes condition i (its `not` applied)."""
    return f's.c{i} = 0' if w.get('not') else f's.c{i} = 1'
