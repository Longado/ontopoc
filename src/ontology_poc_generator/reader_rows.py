"""Rows as one reader sees them: the one checked place for what a person a row rule limits learns from rows (card row-rule-checkpoint, D40).

Whatever reaches a response, a notice, an e-mail, a model prompt or an outside tool's input is worked out from the rows of the person it goes to, read here,
or from a stored fact about every row that whole_rows / whole_data say that person may be told. A read of every row happens only through everything(), for
one of PURPOSES, at a site tests/reader_probe.WHOLE_DATA_SITES lists with its reason. The interface, all of it:

    reader_of(conn, user, profile=None) -> Reader
        The person's limit on each dataset, read when first needed and kept for the Reader's life (one request): the row rule (row_rules.restriction, which
        already joins every row-ruled type reading the dataset) and the columns kept from them (type_access.hidden_columns). With an agent profile it is
        narrowed by the profile's scope, never widened: a dataset no type of the scope reads has no rows, and a "don't send values" column is removed too.
        reader.limit(conn, dataset_name) -> Limit(clauses, removed, key)
    rows(conn, dataset, reader) -> [(row number, record)]
        The rows the reader may read, the removed columns dropped, in one read transaction. The rule is applied in SQL (where; row_sql.rule_sql keeps as
        row_rules.keeps does), so no cell of a row kept from the reader is read, not even to fail on (a stored value that is not UTF-8). A row is named by its own
        row number (sql_names: rowid or its other name), never by its place among the rows: once a table has a gap (a row taken out, a VACUUM) the place of
        a row is the number of another one, perhaps one the reader may not read. Derived values, a view's kept rows and every copy are keyed by number.
    where(conn, dataset, reader, columns, quote) -> (sql, params)
        The same limit as an SQL condition (row_sql.rule_sql on the table's stored `columns`), headed by the marker /*reader:<key[:16]>:ds_N*/. A statement
        that reads ds_N for a reader puts it in its WHERE; columns in reader.limit(...).removed stay out of what it selects. reader_marker(dataset, limit)
        is the marker alone, for a table a reader reads in full (limit.clauses is None) under its own name.
    unmarked(sql) -> sql
        The SQL text without the markers, for a query that is kept or shown (a check's recorded query).
    everything(conn, dataset, purpose) -> [(row number, record)]
        Every row, for a write, an integrity check whose verdict sets a team state, or an admins-only route; the statement carries /*whole:<purpose>:ds_N*/.
        whole_marker(dataset, purpose) is that marker for a statement written in SQL.
    whole_rows(conn, person, types=(), elements=()) / whole_data(conn, row, person) -> bool
        May this person be told a stored fact about every row of these types (no row rule limits them on one) / about every row and column of what the
        element reads (no row rule and no column kept from them)?

The marker, and every cache keyed on it (query_sql.KEY_CHECKS), stands for the limit applied, never for the person: row_rules.without_rules(user) keeps the
person's id and drops their rule, so it gets the key of every row. Two people with the same rule share a key; two different limits never do. KNOWN keeps
each key with the limit it stands for, so the probe (tests/reader_probe.py) can check that a marker is at least as narrow as the limit of the person whose
work it is; it is cleared past KNOWN_MAX entries.

Whose work it is: acting_as(user) around work done for a person, whatever starts it (the HTTP gate for each request, a schedule run for its maker, a build
for its starter). It is a context variable, so it follows the request into the threads it starts with lang.carry, and it stays set after the response is
written (work after the response is that person's too). Outside any of it, nobody's work: a read of a dataset there carries a whole marker.

row_rules.restriction, keeps and row_sql.rule_sql stay the definitions: this module wraps them and copies none of them (tests.test_store_queries proves
rule_sql against keeps)."""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
import hashlib
import json
import re
import threading

PURPOSES = ('write', 'integrity', 'admin')
# write:     building a version of a dataset (an upload, an approval, a refresh), including carry_model_marks, which runs inside one
# integrity: a check whose verdict sets a team state (a definition's state, a record's state, a key taken)
# admin:     a route open to admins only (type_access.dataset_hidden)
KNOWN_MAX = 1000
KNOWN: dict[str, tuple] = {}   # key -> (clauses, removed): what a marker's key stands for
_KNOWN = threading.Lock()
_NOBODY = object()
_ACTING: ContextVar = ContextVar('ontopoc_reader_acting', default=_NOBODY)


@dataclass(frozen=True)
class Limit:
    """One reader's limit on one dataset: `clauses` as row_rules.restriction gives them (None: every row; a clause holding no pair: no row), `removed` the
    columns kept from them, `key` the sha256 of both."""
    clauses: tuple | None
    removed: frozenset
    key: str


def _canonical_limit(clauses, removed) -> tuple:
    norm = None if clauses is None else tuple(sorted(tuple(sorted({(str(c), str(v)) for c, v in clause})) for clause in clauses))
    return norm, frozenset(removed)


def limit_key(clauses, removed) -> str:
    """The key of a limit: the same for every person under it, and different for every other limit."""
    norm, gone = _canonical_limit(clauses, removed)
    text = json.dumps({'clauses': None if norm is None else [[list(p) for p in clause] for clause in norm], 'removed': sorted(gone)},
                      ensure_ascii=False, separators=(',', ':'))
    key = hashlib.sha256(text.encode()).hexdigest()
    with _KNOWN:
        if key not in KNOWN:
            if len(KNOWN) >= KNOWN_MAX:
                KNOWN.clear()
            KNOWN[key] = (norm, gone)
    return key


def known(short_key: str) -> tuple | None:
    """(clauses, removed) of the key a marker names by its first 16 characters, or None when it is not known."""
    with _KNOWN:
        for key, limit in KNOWN.items():
            if key.startswith(short_key):
                return limit
    return None


def _types_reading(conn, dataset_name: str) -> list[str]:
    return [e for (e,) in conn.execute("SELECT element_id FROM element_state WHERE element_id LIKE 'objtype:%' AND json_extract(content_json, '$.dataset') = ? "
                                       'ORDER BY element_id', (dataset_name,))]


def own_limit(conn, dataset_name: str, user: dict | None) -> tuple:
    """(clauses, removed) of this person on this dataset, from the definitions alone: what a marker for their work must be at least as narrow as."""
    from ontology_poc_generator.row_rules import restriction
    from ontology_poc_generator.type_access import hidden_columns
    types = _types_reading(conn, dataset_name)
    if not types:
        return None, frozenset()
    return restriction(conn, types[0], user), frozenset(hidden_columns(conn, types[0], user))


class Reader:
    """One person (and the agent profile they read through, if any) as a reader of rows. Made for one request or one piece of work; its limits are read
    when first needed, inside the read transaction that needs them, and kept."""

    __slots__ = ('user', 'profile', '_limits')

    def __init__(self, user: dict | None, profile: dict | None = None):
        self.user, self.profile, self._limits = user, profile, {}

    def limit(self, conn, dataset_name: str) -> Limit:
        found = self._limits.get(dataset_name)
        if found is None:
            clauses, removed = own_limit(conn, dataset_name, self.user)
            if self.profile is not None:
                from ontology_poc_generator.type_access import hidden_values
                scope = set((self.profile.get('scope') or {}).get('types') or ())
                types = _types_reading(conn, dataset_name)
                if not any(t.partition(':')[2] in scope for t in types):   # a dataset no type of the profile's scope reads: no row
                    clauses = [*(clauses or ()), []]
                removed = removed | {c for t in types for c in hidden_values(conn, t)}
            canonical, gone = _canonical_limit(clauses, removed)
            found = self._limits[dataset_name] = Limit(canonical, gone, limit_key(canonical, gone))
        return found


def reader_of(conn, user: dict | None, profile: dict | None = None) -> Reader:
    return Reader(user, profile)


def _table(dataset: dict) -> str:
    return dataset['table_name']


def reader_marker(dataset: dict, limit: Limit) -> str:
    return f'/*reader:{limit.key[:16]}:{_table(dataset)}*/'


def unmarked(sql: str) -> str:
    """An SQL text as it is kept or shown (a check's recorded query): without the markers this module puts in it, which are for the probe only."""
    return _MARKS.sub('', sql)


_MARKS = re.compile(r' ?/\*(?:reader|whole):[^*]*\*/')


def whole_marker(dataset: dict, purpose: str) -> str:
    if purpose not in PURPOSES:
        raise ValueError(f'not a purpose of a whole read: {purpose!r}')
    return f'/*whole:{purpose}:{_table(dataset)}*/'


@contextmanager
def _reading(conn):
    began = not conn.in_transaction
    if began:
        conn.execute('BEGIN')
    try:
        yield
    finally:
        if began:
            conn.execute('COMMIT')


def rows(conn, dataset: dict, reader: Reader) -> list[tuple[int, dict]]:
    from ontology_poc_generator.workspace_store import _quote, dataset_records
    with _reading(conn):   # the limit and the rows from one snapshot
        limit = reader.limit(conn, dataset['name'])
        if limit.clauses is None:
            records = dataset_records(conn, dataset, mark=reader_marker(dataset, limit), numbered=True)
        else:   # the rule in SQL (row_sql.rule_sql, which keeps as row_rules.keeps does): a row kept from the reader is not read, not even to fail on
            stored = [c[1] for c in conn.execute(f'PRAGMA table_info({_quote(dataset["table_name"])})')]
            records = dataset_records(conn, dataset, numbered=True, where=where(conn, dataset, reader, stored, _quote))
    removed = limit.removed
    return [(n, {c: v for c, v in r.items() if c not in removed} if removed else r) for n, r in records]


def where(conn, dataset: dict, reader: Reader, columns, quote) -> tuple[str, list]:
    from ontology_poc_generator.row_sql import register, rule_sql
    register(conn)   # the readings rule_sql falls back on (a value with a NUL, or not text)
    limit = reader.limit(conn, dataset['name'])
    sql, params = rule_sql(limit.clauses, set(columns), quote)   # a rule may read a column kept from the person: it still limits their rows
    return f'{reader_marker(dataset, limit)} ({sql})', params


def everything(conn, dataset: dict, purpose: str) -> list[tuple[int, dict]]:
    from ontology_poc_generator.workspace_store import dataset_records
    return dataset_records(conn, dataset, mark=whole_marker(dataset, purpose), numbered=True)


def whole_rows(conn, person: dict | None, types=(), elements=()) -> bool:
    from ontology_poc_generator.object_types import row_ruled_on
    return not row_ruled_on(conn, person, types, elements)


def whole_data(conn, row: dict, person: dict | None) -> bool:
    from ontology_poc_generator.object_types import limited_on
    return not limited_on(conn, row, person)


# --- whose work it is ---------------------------------------------------------------------------------------------------------------------------------------

@contextmanager
def acting_as(user: dict | None):
    token = _ACTING.set(user)
    try:
        yield
    finally:
        _ACTING.reset(token)


def act_as(user: dict | None) -> None:
    """acting_as for the rest of this context: the HTTP gate, once per request on the thread serving it (the next request on that thread sets its own)."""
    _ACTING.set(user)


def acting() -> tuple[bool, dict | None]:
    """(whether this is someone's work, whose: None for the local no-sign-in person or a request nobody signed in to)."""
    user = _ACTING.get()
    return (False, None) if user is _NOBODY else (True, user)
