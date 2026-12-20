"""The workspace: one SQLite file holding every imported table row, the types read from them, and every check run.

Import never loses a row quietly: rows are stored as real SQL tables (one per dataset version, every value kept as the
text it was read as), the count written is checked against the count received, and rows the file reader dropped
(blank lines, title lines) are counted with their reason, so rows in the file = rows stored + rows dropped. A check records the query it ran
and how many rows it looked at, so a later stage can show the evidence behind a definition.
"""
from __future__ import annotations

from ontology_poc_generator import heavy_work, log_chain, model_ledger, schema_version
from ontology_poc_generator.lang import tr
from ontology_poc_generator.model_text import normal, noted_runs, sentences, text_runs
from ontology_poc_generator.name_text import resolve_name
from ontology_poc_generator.sql_names import ROW_NAMES, row_name, table_row
from collections import Counter
from contextlib import contextmanager
from datetime import date, datetime, timezone
from decimal import Decimal
import hashlib
import json
import os
import re
import sqlite3
from pathlib import Path

from ontology_poc_generator.accounts import SCHEMA as ACCOUNTS_SCHEMA, two_person
from ontology_poc_generator.rights import SCHEMA as RIGHTS_SCHEMA, withheld
from ontology_poc_generator.actor import actor_id_for, current_actor
from ontology_poc_generator.public_ontology import normalize_proposal

VALUE_COUNT_LIMIT = 20   # a column with more distinct values than this keeps no value counts
SAMPLE_LIMIT = 5
_BOOLEAN_PAIRS = ({'true', 'false'}, {'是', '否'}, {'y', 'n'}, {'yes', 'no'})
_INTEGER = re.compile(r'-?\d+', re.ASCII)   # ASCII only: fullwidth and Arabic-Indic digits are text, a later cast would fail
_DECIMAL = re.compile(r'-?\d+\.\d+', re.ASCII)
_LEADING_ZERO = re.compile(r'-?0\d', re.ASCII)   # 007 is a code, not a number
_MONTH = re.compile(r'\d{4}-(0[1-9]|1[0-2])', re.ASCII)
_ISO_DATE = re.compile(r'\d{4}-\d{2}-\d{2}', re.ASCII)
_ISO_DATETIME = re.compile(r'\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(:\d{2})?', re.ASCII)

SCHEMA = '''
CREATE TABLE IF NOT EXISTS dataset (
    id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, version INTEGER NOT NULL, origin TEXT, file_sha256 TEXT NOT NULL,
    rows_in INTEGER NOT NULL, rows_stored INTEGER NOT NULL, table_name TEXT NOT NULL, imported_at TEXT NOT NULL,
    dropped_json TEXT, who TEXT, mode TEXT, changes_json TEXT, UNIQUE (name, version));
CREATE TABLE IF NOT EXISTS current_dataset (name TEXT PRIMARY KEY, dataset_id INTEGER NOT NULL REFERENCES dataset(id));
CREATE TABLE IF NOT EXISTS "column" (
    dataset_id INTEGER NOT NULL REFERENCES dataset(id), name TEXT NOT NULL, position INTEGER NOT NULL,
    inferred_type TEXT NOT NULL, distinct_count INTEGER NOT NULL, missing_count INTEGER NOT NULL,
    value_counts_json TEXT, PRIMARY KEY (dataset_id, name));
CREATE TABLE IF NOT EXISTS element_state (
    element_id TEXT PRIMARY KEY,
    state TEXT NOT NULL CHECK (state IN ('proposed', 'checked', 'confirmed', 'needs_look', 'rejected')),
    evidence_ref TEXT, confirmed_by TEXT, confirmed_at TEXT, version INTEGER NOT NULL, content_json TEXT, anchors_json TEXT);
CREATE TABLE IF NOT EXISTS element_dep (
    element_id TEXT NOT NULL, depends_on TEXT NOT NULL, PRIMARY KEY (element_id, depends_on));
CREATE TABLE IF NOT EXISTS confirmation (
    id INTEGER PRIMARY KEY AUTOINCREMENT, element_id TEXT NOT NULL, confirmed_by TEXT, confirmed_by_user_id INTEGER, proposed_by TEXT,
    confirmed_at TEXT NOT NULL, content_json TEXT, evidence_ref TEXT, dataset_versions_json TEXT, self_confirmed INTEGER NOT NULL DEFAULT 0, snapshot_json TEXT);
CREATE TABLE IF NOT EXISTS type_access (
    type_id TEXT PRIMARY KEY, user_ids_json TEXT NOT NULL);
-- who an action tells when one of its changes is approved (notices.py), and what each person was told
CREATE TABLE IF NOT EXISTS action_notify (action_id TEXT PRIMARY KEY, spec_json TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS notice (
    id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, at TEXT NOT NULL, action_name TEXT NOT NULL, record_id INTEGER, text TEXT NOT NULL, read_at TEXT);
CREATE INDEX IF NOT EXISTS notice_user ON notice(user_id, id);
-- a property only the people listed (and admins) may see: for anyone else the type is the type without it (type_access.hidden_columns)
CREATE TABLE IF NOT EXISTS column_access (
    type_id TEXT NOT NULL, column_name TEXT NOT NULL, user_ids_json TEXT NOT NULL, PRIMARY KEY (type_id, column_name));
CREATE TABLE IF NOT EXISTS value_privacy (
    type_id TEXT NOT NULL, column_name TEXT NOT NULL, PRIMARY KEY (type_id, column_name));
-- what a pipeline's output column was made from, kept with the dataset it wrote: 'unsent' (made from a column kept from the model), 'ai' (made from a model's answer)
CREATE TABLE IF NOT EXISTS column_mark (
    dataset_id INTEGER NOT NULL REFERENCES dataset(id), column_name TEXT NOT NULL, mark TEXT NOT NULL CHECK (mark IN ('unsent', 'ai')), PRIMARY KEY (dataset_id, column_name, mark));
-- an output column of a pipeline whose value a join copied onto several rows (directly, or through what was made from it): FAN_NOTE says so; origin is the pipeline
-- whose join copied it (NULL in a file written before it was kept: the pipeline that wrote the version)
CREATE TABLE IF NOT EXISTS column_fan (
    dataset_id INTEGER NOT NULL REFERENCES dataset(id), column_name TEXT NOT NULL, origin TEXT, PRIMARY KEY (dataset_id, column_name));
-- a version a pipeline wrote whose copies were measured (column_fan holds what was copied). A version a pipeline with a join wrote that is not here was written
-- before copies were measured, or from an input that was: not_measured refuses what copies would change on it. A file from before has none: it can only refuse more
CREATE TABLE IF NOT EXISTS column_fan_measured (dataset_id INTEGER PRIMARY KEY REFERENCES dataset(id));
-- what a marked column's mark is over some of its rows (fan_origins with a reader): the join sides that copied it (measured 1: measured row by row, in
-- fan_copy; 0: its mark stands over any rows), and for a side measured row by row, the rows (by row number) whose source row is on more than one of them.
-- A marked column of a version with no side here (written before they were kept) stands over any rows too
CREATE TABLE IF NOT EXISTS column_fan_side (
    dataset_id INTEGER NOT NULL REFERENCES dataset(id), column_name TEXT NOT NULL, side TEXT NOT NULL, measured INTEGER NOT NULL, PRIMARY KEY (dataset_id, column_name, side));
CREATE TABLE IF NOT EXISTS fan_copy (
    dataset_id INTEGER NOT NULL REFERENCES dataset(id), side TEXT NOT NULL, n INTEGER NOT NULL, source TEXT NOT NULL, PRIMARY KEY (dataset_id, side, n));
CREATE TABLE IF NOT EXISTS row_rule (
    id INTEGER PRIMARY KEY AUTOINCREMENT, type_id TEXT NOT NULL, column_name TEXT NOT NULL, value TEXT NOT NULL, user_ids_json TEXT NOT NULL, user_attr TEXT);
CREATE TABLE IF NOT EXISTS action_record (
    id INTEGER PRIMARY KEY AUTOINCREMENT, action_id TEXT NOT NULL, action_version INTEGER NOT NULL, type_id TEXT NOT NULL, dataset TEXT NOT NULL, dataset_version INTEGER NOT NULL,
    key_json TEXT NOT NULL, before_json TEXT NOT NULL, after_json TEXT NOT NULL, reason TEXT,
    state TEXT NOT NULL CHECK (state IN ('pending', 'approved', 'rejected', 'withdrawn', 'expired', 'needs_look')),
    submitted_by TEXT, submitted_by_user_id INTEGER, submitted_at TEXT NOT NULL, decided_by TEXT, decided_by_user_id INTEGER, decided_at TEXT, note TEXT, why TEXT, new_version INTEGER,
    undo_of INTEGER, op TEXT, steps_json TEXT);   -- op: edit (or NULL, before R12a), create, delete or chain; steps_json: a chain's params and planned steps
-- one edit or delete action over an object set (action_batches): the set frozen at the submit, one child action_record per object (action_record.batch_id)
CREATE TABLE IF NOT EXISTS action_batch (
    id INTEGER PRIMARY KEY AUTOINCREMENT, action_id TEXT NOT NULL, action_version INTEGER NOT NULL, type_id TEXT NOT NULL, op TEXT NOT NULL, mode TEXT NOT NULL CHECK (mode IN ('all', 'each')),
    set_json TEXT NOT NULL, set_versions_json TEXT NOT NULL, dataset TEXT NOT NULL, dataset_version INTEGER NOT NULL, params_json TEXT NOT NULL, reason TEXT, count INTEGER NOT NULL,
    skipped_json TEXT NOT NULL, state TEXT NOT NULL CHECK (state IN ('pending', 'approved', 'rejected', 'withdrawn', 'expired', 'needs_look')),
    submitted_by TEXT, submitted_by_user_id INTEGER, submitted_at TEXT NOT NULL, token_id INTEGER, decided_by TEXT, decided_by_user_id INTEGER, decided_at TEXT, note TEXT, why TEXT,
    new_version INTEGER, undo_of INTEGER, idempotency_key TEXT, request_hash TEXT);
CREATE UNIQUE INDEX IF NOT EXISTS action_batch_key ON action_batch(COALESCE(submitted_by_user_id, 0), COALESCE(token_id, 0), idempotency_key) WHERE idempotency_key IS NOT NULL;
CREATE TABLE IF NOT EXISTS pipeline_version (
    pipeline_id TEXT NOT NULL, version INTEGER NOT NULL, definition_json TEXT NOT NULL, saved_by TEXT, saved_by_user_id INTEGER, saved_at TEXT NOT NULL,
    PRIMARY KEY (pipeline_id, version));
CREATE TABLE IF NOT EXISTS pipeline_run (
    id INTEGER PRIMARY KEY AUTOINCREMENT, pipeline_id TEXT NOT NULL, definition_version INTEGER NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('running', 'success', 'failed', 'cancelled')), who TEXT, who_user_id INTEGER, started_at TEXT NOT NULL, finished_at TEXT,
    duration_ms INTEGER, input_versions_json TEXT, nodes_json TEXT, failures_json TEXT, outputs_json TEXT, error TEXT);
-- the model's part of a pipeline (pipeline_llm): answers kept per node, the answers a person expects for rows, the last count against them
CREATE TABLE IF NOT EXISTS llm_cache (
    pipeline_id TEXT NOT NULL, step_id TEXT NOT NULL, key_hash TEXT NOT NULL, contract TEXT NOT NULL, value_json TEXT NOT NULL, raw_json TEXT, model TEXT, at TEXT NOT NULL,
    PRIMARY KEY (pipeline_id, step_id, key_hash));
CREATE TABLE IF NOT EXISTS llm_label (
    pipeline_id TEXT NOT NULL, step_id TEXT NOT NULL, row_hash TEXT NOT NULL, fields_json TEXT NOT NULL, expected_json TEXT NOT NULL, who TEXT, who_user_id INTEGER, at TEXT NOT NULL,
    PRIMARY KEY (pipeline_id, step_id, row_hash));
CREATE TABLE IF NOT EXISTS llm_review (
    pipeline_id TEXT NOT NULL, step_id TEXT NOT NULL, contract TEXT NOT NULL, total INTEGER NOT NULL, matched INTEGER NOT NULL, min_match INTEGER, who TEXT, who_user_id INTEGER, at TEXT NOT NULL,
    distinct_rows INTEGER, detail_json TEXT,   -- how many different rows the step had to ask about then, and what each labelled row came back as
    PRIMARY KEY (pipeline_id, step_id));
CREATE TABLE IF NOT EXISTS qa_question (
    id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, asked_by TEXT, question TEXT NOT NULL, asked_at TEXT NOT NULL, status TEXT NOT NULL,
    answer_json TEXT NOT NULL, definitions_json TEXT NOT NULL, dataset_versions_json TEXT NOT NULL, types_json TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS assistant_turn (
    id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, mode TEXT NOT NULL, message TEXT NOT NULL, scope_json TEXT NOT NULL, at TEXT NOT NULL,
    card_json TEXT NOT NULL, named_json TEXT NOT NULL, outcome_json TEXT);
CREATE TABLE IF NOT EXISTS check_result (
    id INTEGER PRIMARY KEY AUTOINCREMENT, element_id TEXT NOT NULL, check_type TEXT NOT NULL, query TEXT NOT NULL,
    rows_checked INTEGER, violations INTEGER, samples_json TEXT, dataset_id INTEGER, null_key_rows INTEGER,
    status TEXT NOT NULL CHECK (status IN ('passed', 'failed', 'error', 'skipped')),
    checked_at TEXT NOT NULL DEFAULT '');
-- live sources (workspace_sources): a database connection or a REST endpoint (the password or token sealed, see source_vault; a REST source's settings in
-- rest_json), the tables read as datasets, and every pull
CREATE TABLE IF NOT EXISTS data_source (
    id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL UNIQUE, kind TEXT NOT NULL CHECK (kind IN ('postgresql', 'mysql', 'rest', 'sqlserver')),
    host TEXT NOT NULL, port INTEGER NOT NULL, database TEXT NOT NULL, username TEXT NOT NULL, secret TEXT NOT NULL,
    tls TEXT NOT NULL DEFAULT 'required', ca_pem TEXT, status TEXT NOT NULL DEFAULT 'untested' CHECK (status IN ('untested', 'ok', 'failed')), status_at TEXT, status_note TEXT, can_write INTEGER, write_note TEXT,
    created_by TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL, rest_json TEXT);
CREATE TABLE IF NOT EXISTS source_table (
    id INTEGER PRIMARY KEY AUTOINCREMENT, source_id INTEGER NOT NULL REFERENCES data_source(id), table_name TEXT NOT NULL, dataset TEXT NOT NULL UNIQUE,
    mode TEXT NOT NULL, key_json TEXT, UNIQUE (source_id, table_name));
-- schedules (workspace_schedules) and the log of what a pull or a scheduled run did
CREATE TABLE IF NOT EXISTS schedule (
    id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL UNIQUE, kind TEXT NOT NULL CHECK (kind IN ('source', 'pipeline')), target TEXT NOT NULL, scope_json TEXT,
    cadence TEXT NOT NULL CHECK (cadence IN ('hourly', 'daily', 'weekly', 'upstream')), minute INTEGER, hour INTEGER, weekday INTEGER, tz TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1, last_slot TEXT, upstream_seen_json TEXT, created_by TEXT, created_by_user_id INTEGER, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS refresh_run (
    id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, target TEXT NOT NULL, item TEXT NOT NULL DEFAULT '', schedule_id INTEGER,
    reason TEXT NOT NULL CHECK (reason IN ('manual', 'schedule', 'upstream')), who TEXT, status TEXT NOT NULL CHECK (status IN ('running', 'success', 'failed', 'skipped')),
    started_at TEXT NOT NULL, finished_at TEXT, rows INTEGER, dataset TEXT, version INTEGER, changed INTEGER, error TEXT, error_public TEXT, detail_json TEXT);
CREATE INDEX IF NOT EXISTS refresh_run_schedule ON refresh_run(schedule_id, id);
CREATE INDEX IF NOT EXISTS refresh_run_schedule_changed ON refresh_run(schedule_id, id) WHERE changed = 1;
CREATE TABLE IF NOT EXISTS log (
    time TEXT NOT NULL, who TEXT NOT NULL, element_id TEXT, change TEXT NOT NULL, before_json TEXT, after_json TEXT);
-- numbers the team has checked (checked_numbers): a board card or a saved answer, the value the team trusts, what OntoPoc computed then and on what; the latest row of each is the check
CREATE TABLE IF NOT EXISTS checked_number (
    id INTEGER PRIMARY KEY AUTOINCREMENT, dashboard_id INTEGER, component_id TEXT, component_json TEXT, question_id INTEGER,
    trusted REAL NOT NULL, computed REAL NOT NULL, note TEXT NOT NULL, by_user_id INTEGER, by_name TEXT NOT NULL, at TEXT NOT NULL,
    datasets_json TEXT NOT NULL, definitions_json TEXT NOT NULL);
-- questions we need (needed_questions): the team's list of questions, each with what it should give (a number, or that it must be refused), proposed by one person and
-- confirmed by another; every run of the list (who, how many asks, how many model calls) and what each question came back as in it
CREATE TABLE IF NOT EXISTS needed_question (
    id INTEGER PRIMARY KEY AUTOINCREMENT, question TEXT NOT NULL, expect_kind TEXT CHECK (expect_kind IN ('number', 'refused')), expect_value REAL, expect_blocker TEXT, expect_version INTEGER NOT NULL DEFAULT 1, note TEXT,
    state TEXT NOT NULL CHECK (state IN ('none', 'proposed', 'confirmed', 'needs_look')), version INTEGER NOT NULL,
    written_by TEXT, written_by_user_id INTEGER, written_at TEXT NOT NULL, confirmed_by TEXT, confirmed_by_user_id INTEGER, confirmed_at TEXT, self_confirmed INTEGER NOT NULL DEFAULT 0,
    basis_json TEXT, look_json TEXT);
CREATE TABLE IF NOT EXISTS needed_run (
    id INTEGER PRIMARY KEY AUTOINCREMENT, by_name TEXT NOT NULL, by_user_id INTEGER, started_at TEXT NOT NULL, finished_at TEXT,
    status TEXT NOT NULL CHECK (status IN ('running', 'done', 'stopped')), repeats INTEGER NOT NULL, planned INTEGER NOT NULL, calls INTEGER NOT NULL DEFAULT 0,
    model TEXT, prompt_version TEXT, note TEXT, owner TEXT);   -- owner: the token of the service running it; a running row no service runs was cut off
CREATE TABLE IF NOT EXISTS needed_result (
    run_id INTEGER NOT NULL, question_id INTEGER NOT NULL, question TEXT NOT NULL, outcome TEXT NOT NULL, result_json TEXT NOT NULL, PRIMARY KEY (run_id, question_id));
'''


class SelfConfirmation(ValueError):
    """A definition cannot be confirmed by the person who proposed it while two-person confirmation is on; the message is shown to the person."""


class StaleElement(ValueError):
    """An element changed after the version the writer read, so their write would have overwritten someone else's."""


class RowCountMismatch(RuntimeError):
    """The rows written are not the rows received; the message names the table and is shown to the person."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


now_text = _now   # for the modules that write log lines of their own


def _quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


BUSY_TIMEOUT = 30   # seconds a connection waits for the write lock


def open_workspace(path, *, untrusted: bool = False) -> sqlite3.Connection:
    """Open (creating if needed) the workspace file; ':memory:' for a throwaway one. Transactions are explicit. The file's schema version (schema_version) is
    read first: one PRAGMA, and for a file at this build's version nothing more; an older file is upgraded, a newer one refused before anything is written.
    untrusted (a file that came from a backup: workspace_backup): PRAGMA trusted_schema = OFF is set before anything else, so a view, trigger, check or index of
    the file's own can call no function that is not marked safe. Left False, the connection is as it always was."""
    memory = str(path) == ':memory:'
    if not memory and not os.path.exists(path):
        os.close(os.open(path, os.O_CREAT | os.O_WRONLY, 0o600))   # made private from the start, not after a moment at the umask's mode
    conn = sqlite3.connect(str(path), timeout=BUSY_TIMEOUT, isolation_level=None)
    try:
        if untrusted:
            conn.execute('PRAGMA trusted_schema = OFF')
        version = schema_version.read(conn)
        schema_version.refuse_if_newer(version)   # before the switch to write-ahead mode, which writes the header
        if not memory:
            _write_ahead(conn)
        if version != schema_version.current():
            schema_version.prepare(conn, version)
        if not memory:
            os.chmod(path, 0o600)   # the file holds password hashes and sessions: this account only
    except BaseException:
        conn.close()
        raise
    return conn


def open_workspace_readonly(path) -> sqlite3.Connection:
    """The file opened for reading only (it must exist): nothing is made or upgraded, and a file newer than this build is refused as open_workspace refuses it."""
    conn = sqlite3.connect(f'{Path(path).resolve().as_uri()}?mode=ro', uri=True)
    try:
        schema_version.refuse_if_newer(schema_version.read(conn))
    except BaseException:
        conn.close()
        raise
    return conn


LEGACY_COLUMNS = (('dataset', 'dropped_json'), ('dataset', 'who'), ('dataset', 'mode'), ('dataset', 'changes_json'), ('check_result', 'dataset_id'), ('check_result', 'null_key_rows'),
                          ('element_state', 'content_json'), ('element_state', 'anchors_json'), ('element_state', 'proposed_by'), ('element_state', 'reason'),
                          ('dataset', 'who_user_id'), ('element_state', 'confirmed_by_user_id'), ('element_state', 'proposed_by_user_id'), ('log', 'user_id'), ('log', 'via_token'),
                          ('element_state', 'cause'), ('element_state', 'via'), ('confirmation', 'snapshot_json'), ('llm_review', 'distinct_rows'), ('llm_review', 'detail_json'),
                          ('api_token', 'scope'), ('api_token', 'expires_at'), ('action_record', 'undo_of'), ('action_record', 'op'), ('action_record', 'steps_json'), ('action_record', 'batch_id'),
                          ('data_source', 'tls'), ('data_source', 'ca_pem'), ('data_source', 'rest_json'), ('refresh_run', 'error_public'), ('schedule', 'created_by_user_id'), ('user', 'attrs_json'), ('row_rule', 'user_attr'),
                          ('needed_question', 'expect_blocker'), ('needed_run', 'owner'), ('element_state', 'changed_json'), ('needed_question', 'changed_json'), ('column_fan', 'origin'))   # added by ALTER to a file made before them (legacy_open)
ONCE_COLUMNS = (('notice', 'run_id', 'INTEGER'),   # the notify_run a notice was told by: two runs of one record (received, approved) are read apart
                ('user', 'custom_role_id', 'INTEGER'))   # a custom role (rights) narrowing the person's role, which user.role keeps
EXPECT_VERSION = 'INTEGER NOT NULL DEFAULT 1'   # needed_question.expect_version: counts each new expectation and each confirmation of one: a result belongs to one


def _legacy_declared(column: str) -> str:
    return 'INTEGER' if column in ('dataset_id', 'null_key_rows', 'distinct_rows', 'undo_of', 'batch_id') or column.endswith('user_id') else 'TEXT'


STATIC_ADDED = (('needed_question', 'expect_version', EXPECT_VERSION), ('agent_request', 'batch_id', 'INTEGER'), ('function_run', 'trace_json', 'TEXT'))   # statements written out in their modules


def added_columns() -> dict:
    """{(table, column): declared} of every column any upgrade adds to an older file (every ADD COLUMN in src/: tests/test_workspace_backup.py reads the source and
    fails on one that is not here). workspace_backup accepts such a column, appended at the end of a table's text, as the registry declares it."""
    from ontology_poc_generator import agent_requests, notice_email
    out = {(t, c): _legacy_declared(c) for t, c in LEGACY_COLUMNS}
    out.update({(t, c): d for t, c, d in ONCE_COLUMNS})
    out.update({(t, c): d for t, c, d in STATIC_ADDED})
    out.update({('log', c): d for c, d in log_chain.COLUMNS})
    out.update({('agent_request', c): 'TEXT' for c in agent_requests.LATE_COLUMNS})
    out.update({('notify_delivery', c): d for c, d in notice_email.DELIVERY_COLUMNS.items()})
    return out


def legacy_open(conn) -> None:
    """Step 1 of schema_version: what opening a workspace did before it had a version, unchanged. Every part is safe to repeat and looks again under the write lock."""
    conn.executescript(SCHEMA + ACCOUNTS_SCHEMA + RIGHTS_SCHEMA + model_ledger.SCHEMA)   # the record of model calls (step 2) is in the shape of a new file
    for table, column in LEGACY_COLUMNS:
        if column not in {r[1] for r in conn.execute(f'PRAGMA table_info({table})')}:   # a file made before the column existed
            conn.execute(f'ALTER TABLE {table} ADD COLUMN {column} {_legacy_declared(column)}')
    conn.execute('CREATE INDEX IF NOT EXISTS action_record_batch ON action_record(batch_id)')   # a batch's children (action_batches), once the column is there
    for table, column, declared in ONCE_COLUMNS:
        _add_column_once(conn, table, column, declared)
    log_chain.add_columns(conn)   # the log's token id, address and hash (V6), and its indexes
    if 'expect_version' not in {r[1] for r in conn.execute('PRAGMA table_info(needed_question)')}:   # counts each new expectation and each confirmation of one: a result belongs to one
        conn.execute(f'ALTER TABLE needed_question ADD COLUMN expect_version {EXPECT_VERSION}')
    _never_reuse_ids(conn)
    _group_ids(conn)
    _allow_needs_look(conn)
    _allow_newer_source_kinds(conn)
    log_chain.seal_old_lines(conn, _now())   # lines from before the chain hashed once, then the start line; a started log: one indexed read, no write
    if conn.execute('SELECT 1 FROM dataset WHERE name NOT IN (SELECT name FROM current_dataset) LIMIT 1').fetchall():   # only then a write: opening takes no write lock
        conn.execute('INSERT OR IGNORE INTO current_dataset SELECT name, id FROM dataset WHERE version = '
                     '(SELECT MAX(version) FROM dataset d WHERE d.name = dataset.name)')


TYPE_GROUP_TABLES = ('CREATE TABLE IF NOT EXISTS type_group (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL)',   # groups on object types (type_groups)
                     'CREATE TABLE IF NOT EXISTS type_group_member (type_id TEXT PRIMARY KEY, group_id INTEGER NOT NULL REFERENCES type_group(id))')


def _group_ids(conn) -> None:
    """Groups on object types were first kept by name (type_group: type_id, name): one group per name, each with an id now, every member kept. Only then a
    write."""
    if [r[1] for r in conn.execute('PRAGMA table_info(type_group)')] != ['type_id', 'name']:
        return
    conn.execute('BEGIN IMMEDIATE')
    try:
        if [r[1] for r in conn.execute('PRAGMA table_info(type_group)')] == ['type_id', 'name']:   # another connection may have moved them meanwhile
            conn.execute('ALTER TABLE type_group RENAME TO type_group_by_name')
            for table in TYPE_GROUP_TABLES:
                conn.execute(table)
            conn.execute('INSERT INTO type_group(name) SELECT DISTINCT name FROM type_group_by_name ORDER BY name')
            conn.execute('INSERT INTO type_group_member(type_id, group_id) SELECT o.type_id, g.id FROM type_group_by_name o JOIN type_group g ON g.name = o.name')
            conn.execute('DROP TABLE type_group_by_name')
    except BaseException:
        conn.execute('ROLLBACK')
        raise
    conn.execute('COMMIT')


def _add_column_once(conn, table: str, column: str, declared: str) -> None:
    """A column a file made before it existed lacks, added once however many open the file at the same moment: looked for without a lock (opening takes
    none when nothing is missing), then looked for again under the write lock, so a second opener that saw it missing finds it added and leaves it."""
    def missing() -> bool:
        return column not in {r[1] for r in conn.execute(f'PRAGMA table_info({_quote(table)})')}
    if not missing():
        return
    conn.execute('BEGIN IMMEDIATE')
    try:
        if missing():
            conn.execute(f'ALTER TABLE {table} ADD COLUMN {column} {declared}')   # names of this module, never user text: the table's SQL reads as the other migrations write it
        conn.execute('COMMIT')
    except BaseException:
        conn.execute('ROLLBACK')
        raise


def _write_ahead(conn) -> None:
    """The file in write-ahead-log mode (kept in the file once set): a reader works on the version committed when it began and never holds up a commit, and a
    commit never holds up a reader; writers still go one at a time (BEGIN IMMEDIATE). synchronous stays FULL, SQLite's default: every commit is on disk before
    it is answered, as it was in rollback mode, because a commit here is a person's confirmation, signature or sent action that the log must keep through a
    power cut; commits are few, so the one sync each costs is not what a page waits on. The file is then three: workspace.sqlite with -wal and -shm beside it
    while it is open (made with its 0600 mode), folded back into the one file when the last connection closes. A copy is made with SQLite's backup (as
    upload_preview and change_preview do), never by copying workspace.sqlite alone. When another connection holds the file and the switch cannot be made now,
    the next open makes it."""
    try:
        conn.execute('PRAGMA journal_mode = WAL')
    except sqlite3.OperationalError:   # busy past the timeout while the file is switched: it opens as it is
        pass
    conn.execute('PRAGMA synchronous = FULL')


def _never_reuse_ids(conn) -> None:
    """A file made before dataset, check_result and user ids were AUTOINCREMENT: rebuild those tables so an id, once used, is never given out again
    (a deleted dataset's id, taken by a later one, would show the old one's checks; a check id is what an evidence reference names; a deleted
    guest's account id, taken by a later account, would find whatever rows still name it). Check results that belong to no dataset any more
    are dropped. The counters start at the highest id still there: an id freed before this cannot be known."""
    def todo_now() -> dict:
        old = {name: conn.execute("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)).fetchone()[0] for name in ('dataset', 'check_result', 'user')}
        return {name: sql for name, sql in old.items() if 'AUTOINCREMENT' not in sql}
    if not todo_now():
        return
    with _plain_rename(conn):
        conn.execute('BEGIN IMMEDIATE')
        try:
            todo = todo_now()   # read again under the write lock: another opener may have done it while this one waited
            if todo:
                _rebuild_with_ids_kept(conn, todo)
            conn.execute('COMMIT')
        except BaseException:
            conn.execute('ROLLBACK')
            raise


def _rebuild_with_ids_kept(conn, todo: dict) -> None:
    conn.execute('DELETE FROM check_result WHERE dataset_id IS NOT NULL AND dataset_id NOT IN (SELECT id FROM dataset)')
    for name, sql in todo.items():
        rebuilt = _autoincrement(sql)
        assert rebuilt != sql, f'{name}: its id column is not the plain INTEGER PRIMARY KEY this migration knows'
        conn.execute(re.sub(r'^CREATE TABLE (IF NOT EXISTS )?"?\w+"?', f'CREATE TABLE {name}_rebuilt', rebuilt, count=1))
        conn.execute(f'INSERT INTO {name}_rebuilt SELECT * FROM {name}')
        conn.execute(f'DROP TABLE {name}')
        conn.execute(f'ALTER TABLE {name}_rebuilt RENAME TO {name}')


@contextmanager
def _plain_rename(conn):
    """While a table is rebuilt (new one made, old one dropped, new one renamed into its place): sqlite's rename only renames. By default it also
    reads every view in the file again and refuses when one of them names a table that is gone (a run's view whose data was deleted), which
    would stop the file from opening at all; nothing refers to the rebuilt table's temporary name, so there is nothing for it to rewrite."""
    conn.execute('PRAGMA legacy_alter_table = ON')
    try:
        yield
    finally:
        conn.execute('PRAGMA legacy_alter_table = OFF')


SOURCE_KINDS_CHECK = "kind IN ('postgresql', 'mysql', 'rest', 'sqlserver')"


def _autoincrement(sql: str) -> str:
    return re.sub(r'\bid INTEGER PRIMARY KEY\b', 'id INTEGER PRIMARY KEY AUTOINCREMENT', sql, count=1)


def _wider_kinds(sql: str) -> str:
    return re.sub(r"kind IN \('postgresql', 'mysql'[^)]*\)", SOURCE_KINDS_CHECK, sql, count=1)


def _wider_state(sql: str) -> str:
    return sql.replace("'confirmed', 'rejected'", "'confirmed', 'needs_look', 'rejected'")


def form_changes() -> dict:
    """{table: [function(text) -> text]}: the rebuilds an upgrade makes to a table's own text (the same functions the migrations call). workspace_backup accepts a table
    whose text is a shipped form or one of these rebuilt."""
    from ontology_poc_generator import agent_requests
    return {'dataset': [_autoincrement], 'check_result': [_autoincrement], 'user': [_autoincrement], 'data_source': [_wider_kinds], 'element_state': [_wider_state],
            'agent_request': [agent_requests.widen_outcomes]}


def _allow_newer_source_kinds(conn) -> None:
    """A file made before REST or SQL Server sources has a CHECK on data_source.kind that refuses them: rebuild data_source with the same rows (ids kept) and the
    wider CHECK."""
    sql = conn.execute("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'data_source'").fetchone()[0]
    if SOURCE_KINDS_CHECK in sql:
        return
    rebuilt = _wider_kinds(sql)
    assert rebuilt != sql, 'data_source: its kind CHECK is not the one this migration knows'
    columns = ', '.join(r[1] for r in conn.execute('PRAGMA table_info(data_source)'))
    with _plain_rename(conn):
        conn.execute('BEGIN IMMEDIATE')
        try:
            if SOURCE_KINDS_CHECK not in conn.execute("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'data_source'").fetchone()[0]:   # another opener may have done it
                # the id counter: dropping the table drops its sqlite_sequence row, and the copy would start again from the highest id still there; an id once
                # given out (to a source since deleted) is never given out again
                counter = conn.execute("SELECT MAX(COALESCE((SELECT seq FROM sqlite_sequence WHERE name = 'data_source'), 0), COALESCE((SELECT MAX(id) FROM data_source), 0))").fetchone()[0]
                conn.execute(re.sub(r'^CREATE TABLE (IF NOT EXISTS )?"?data_source"?', 'CREATE TABLE data_source_rebuilt', rebuilt, count=1))
                conn.execute(f'INSERT INTO data_source_rebuilt({columns}) SELECT {columns} FROM data_source')
                conn.execute('DROP TABLE data_source')
                conn.execute('ALTER TABLE data_source_rebuilt RENAME TO data_source')
                conn.execute("DELETE FROM sqlite_sequence WHERE name IN ('data_source', 'data_source_rebuilt')")
                conn.execute("INSERT INTO sqlite_sequence(name, seq) VALUES ('data_source', ?)", (counter,))
            conn.execute('COMMIT')
        except BaseException:
            conn.execute('ROLLBACK')
            raise


def _allow_needs_look(conn) -> None:
    """A file made before the state 'needs_look' existed has a CHECK that refuses it: rebuild element_state with the same rows and the wider CHECK."""
    sql = conn.execute("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'element_state'").fetchone()[0]
    if 'CHECK' not in sql or 'needs_look' in sql:
        return
    rebuilt = _wider_state(sql)
    assert rebuilt != sql, 'element_state: its state CHECK is not the one this migration knows'
    columns = ', '.join(r[1] for r in conn.execute('PRAGMA table_info(element_state)'))
    with _plain_rename(conn):
        conn.execute('BEGIN IMMEDIATE')
        try:
            conn.execute(re.sub(r'^CREATE TABLE (IF NOT EXISTS )?"?element_state"?', 'CREATE TABLE element_state_rebuilt', rebuilt, count=1))
            conn.execute(f'INSERT INTO element_state_rebuilt({columns}) SELECT {columns} FROM element_state')
            conn.execute('DROP TABLE element_state')
            conn.execute('ALTER TABLE element_state_rebuilt RENAME TO element_state')
            conn.execute('COMMIT')
        except BaseException:
            conn.execute('ROLLBACK')
            raise


def records_sha256(records: list[dict]) -> str:
    """Fingerprint of a table's content, so the same rows imported twice are recognised as the same version. Rows held in a staging file
    (import_staging.Staged) carry the same fingerprint, worked out as they were staged."""
    if getattr(records, 'staged', False):
        return records.sha256
    return hashlib.sha256(json.dumps(records, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def infer_type(values: list[str | None]) -> str:
    """One column's type from all of its values. A number is never read as boolean: 0/1/2 stay integers."""
    present = [v for v in values if v is not None]
    if not present:
        return 'text'
    distinct = set(present)
    lowered = {v.lower() for v in distinct}
    if lowered in _BOOLEAN_PAIRS:   # both values of a pair: a column holding only "Y" says nothing about N
        return 'boolean'
    if all(_INTEGER.fullmatch(v) and not _LEADING_ZERO.match(v) for v in distinct):
        return 'integer'
    if all((_INTEGER.fullmatch(v) or _DECIMAL.fullmatch(v)) and not _LEADING_ZERO.match(v) for v in distinct):
        return 'decimal'
    if all(_MONTH.fullmatch(v) for v in distinct):
        return 'month'
    # a datetime column has midnight values read back as bare dates, so one with both is still a datetime
    if all(_ISO_DATE.fullmatch(v) and _parses(date.fromisoformat, v) for v in distinct):
        return 'date'
    if all(_ISO_DATETIME.fullmatch(v) and _parses(datetime.fromisoformat, v) or
           _ISO_DATE.fullmatch(v) and _parses(date.fromisoformat, v) for v in distinct):
        return 'datetime'
    return 'text'


def _parses(parse, value: str) -> bool:
    try:
        parse(value)
    except ValueError:
        return False
    return True


class _TypeGuess:
    """infer_type worked out a distinct value at a time, for a column read a group at a time (describe_groups): each test of infer_type is kept as a flag
    that a value can only turn off; the lowered values are kept while there are at most two of them (a boolean pair is two)."""

    def __init__(self):
        self.any, self.lowered = False, set()
        self.integer = self.decimal = self.month = self.date = self.datetime = True

    def add(self, v: str) -> None:
        self.any = True
        if self.lowered is not None:
            self.lowered.add(v.lower())
            if len(self.lowered) > 2:
                self.lowered = None
        if self.integer and not (_INTEGER.fullmatch(v) and not _LEADING_ZERO.match(v)):
            self.integer = False
        if self.decimal and not ((_INTEGER.fullmatch(v) or _DECIMAL.fullmatch(v)) and not _LEADING_ZERO.match(v)):
            self.decimal = False
        if self.month and not _MONTH.fullmatch(v):
            self.month = False
        if self.date and not (_ISO_DATE.fullmatch(v) and _parses(date.fromisoformat, v)):
            self.date = False
        if self.datetime and not (_ISO_DATETIME.fullmatch(v) and _parses(datetime.fromisoformat, v) or _ISO_DATE.fullmatch(v) and _parses(date.fromisoformat, v)):
            self.datetime = False

    def result(self) -> str:
        if not self.any:
            return 'text'
        if self.lowered is not None and self.lowered in _BOOLEAN_PAIRS:
            return 'boolean'
        for kind in ('integer', 'decimal', 'month', 'date', 'datetime'):
            if getattr(self, kind):
                return kind
        return 'text'


def describe_groups(groups, rows: int) -> dict:
    """What _describe says of a column of `rows` rows, from its values grouped: (value, how many rows hold it, the first row holding it) for each value
    that is not NULL, in any order, read one at a time (a GROUP BY's cursor). The value counts are ordered as _describe orders them: most rows first, a tie
    in the order the values first appear."""
    guess, distinct, present, counted = _TypeGuess(), 0, 0, []
    for value, n, first in groups:
        guess.add(value)
        distinct += 1
        present += n
        if distinct <= VALUE_COUNT_LIMIT:
            counted.append((first, value, n))
    counts = {value: n for _, value, n in sorted(counted)} if distinct <= VALUE_COUNT_LIMIT else None
    return {'inferred_type': guess.result(), 'distinct_count': distinct, 'missing_count': rows - present,
            'value_counts_json': json.dumps(dict(sorted(counts.items(), key=lambda kv: -kv[1])), ensure_ascii=False) if counts is not None else None}


def _describe(values: list[str | None]) -> dict:
    counts: dict[str, int] = {}
    for v in values:
        if v is not None:
            counts[v] = counts.get(v, 0) + 1
    return {'inferred_type': infer_type(values), 'distinct_count': len(counts), 'missing_count': values.count(None),
            'value_counts_json': json.dumps(dict(sorted(counts.items(), key=lambda kv: -kv[1])), ensure_ascii=False)
            if len(counts) <= VALUE_COUNT_LIMIT else None}


_ACTOR = object()


def _log(conn, who: str, element_id: str | None, change: str, before=None, after=None, user_id=_ACTOR) -> None:
    """One line of the log, chained (log_chain.append). user_id: the account behind `who`; by default the actor's own when `who` is their name. via_token,
    token_id and the address: those of the token the request that wrote it carried (actor), None for a person signed in."""
    log_chain.append(conn, _now(), who, element_id, change, None if before is None else json.dumps(before, ensure_ascii=False),
                     None if after is None else json.dumps(after, ensure_ascii=False), actor_id_for(who) if user_id is _ACTOR else user_id)


append_line = _log   # the one append every writer of the log goes through (log_chain)


log_line = _log   # for the modules that also record what was before


def log_write(conn, who: str, element_id: str, change: str, after=None) -> None:
    """The trace of a write that keeps its data in a file of its own (a rule, a form, a card): who did it, under what, when."""
    _log(conn, who, element_id, change, after=after)


def _logged(row: dict) -> dict:
    """A row of element_state as the log keeps it: the anchors (megabytes of row hashes for a big table) as their size and a short
    fingerprint, not copied."""
    anchors = row.get('anchors_json')
    return {**row, 'anchors_json': None if anchors is None else f'{len(anchors)} bytes, sha256 {hashlib.sha256(anchors.encode()).hexdigest()[:12]}'}


def _evidence(conn, ref: str | None) -> tuple[frozenset, str]:
    """What a saved evidence reference says, by content: for each check it names, the table and key columns checked
    (inside the element id), the kind of check and what it found; and the latest time any of them ran. Each upload runs
    its checks again under new ids, so two references are the same evidence when their findings are the same."""
    ids = [int(r.split(':')[1]) for r in (ref or '').split(',') if r.startswith('check_result:')]
    rows = [conn.execute('SELECT element_id, check_type, status, violations, null_key_rows, checked_at FROM check_result WHERE id = ?', (i,)).fetchone()
            for i in ids]
    rows = [r for r in rows if r]
    return frozenset(r[:5] for r in rows), max((r[5] for r in rows), default='')


@contextmanager
def element_state_writes(conn, changes: list[tuple], versions: dict[str, int] | None = None):
    """Record what a person decided about definitions, all or none, and hold the transaction open for the caller: the
    rows are written but only kept when the block ends without an error, so whatever else must be saved with them (the
    run file) can fail first and take the rows back. Each change is (element_id, state, evidence_ref, confirmed_by) and
    optionally a fifth, the definition confirmed (a dict kept as JSON: the meanings of a code column), a sixth, what it was
    confirmed on and what has changed since (anchors.stored: kept as JSON beside it) and a seventh, `author`: the person whose own definition
    it is (a view), kept as proposed_by next to confirmed_by; a model suggestion a person accepts has none. While two-person confirmation is
    active a definition is never confirmed by its author; when it is off the log marks a self-confirmation. state is checked when the data it was
    confirmed on no longer looks the same: the definition is kept but is not confirmed until a person looks again. state is
    confirmed, rejected, or proposed (taken back, or a definition put forward for another person to confirm); evidence_ref names what backed it ('check_result:12,check_result:13',
    or 'open_item:<id>'); confirmed_by is the person (None when they did not sign). version counts real
    changes: the same state, person, definition and evidence (compared by what the checks found, not by their ids) leaves the row,
    its time and its version as they were. Evidence from an older run never replaces newer evidence already kept.
    `versions` ({element_id: the version the writer read}): inside the write transaction a row that is no longer at that version raises StaleElement and
    nothing is written, so the last writer does not silently win.
    When the caller already holds a transaction the rows join it: they are kept or taken back with whatever else it wrote.
    Yields each element's row as it stands."""
    outer = conn.in_transaction   # a caller that confirms several things as one (batch_confirm) holds the transaction: the rows are kept or taken back with all of them
    if not outer:
        conn.execute('BEGIN IMMEDIATE')   # the write lock now: a transaction that reads first and writes later is refused at once, not waited for, when another holds it
    try:
        two = two_person(conn)
        back: dict[str, dict] = {}   # what a change put back to the version last confirmed, to be confirmed again as it was once the write is in
        for element_id, state, evidence_ref, confirmed_by, *rest in changes:
            content = json.dumps(rest[0], ensure_ascii=False, sort_keys=True) if rest and rest[0] is not None else None
            anchors = json.dumps(rest[1], ensure_ascii=False, sort_keys=True) if len(rest) > 1 and rest[1] is not None else None
            cursor = conn.execute('SELECT * FROM element_state WHERE element_id = ?', (element_id,))
            found = cursor.fetchone()
            before = dict(zip([c[0] for c in cursor.description], found)) if found else None
            if versions and element_id in versions and (before is None or before['version'] != versions[element_id]):
                raise StaleElement(element_id)
            if before:
                kept, kept_at = _evidence(conn, before['evidence_ref'])
                given, given_at = _evidence(conn, evidence_ref)
                if given_at and kept_at > given_at:
                    evidence_ref, given = before['evidence_ref'], kept   # this run is older than the evidence on file
                if (before['state'], before['confirmed_by'], before['content_json'], before['anchors_json'], kept) == (state, confirmed_by, content, anchors, given):
                    continue
            if state == 'confirmed' and not (before and before['state'] == 'confirmed' and before['confirmed_by'] == confirmed_by and before['content_json'] == content):
                withheld('confirm')   # a new confirmation, or new content under an old one: either confirms now, in the actor's name
            author = rest[2] if len(rest) > 2 else None
            carried = before is not None and author is None and state in ('confirmed', 'checked')   # a confirmation keeps who proposed what it confirms
            proposed_by = before['proposed_by'] if carried else author
            proposer_id = before['proposed_by_user_id'] if carried else actor_id_for(author)
            actor_id = actor_id_for(confirmed_by)
            confirmer_id = actor_id if actor_id is not None else before['confirmed_by_user_id'] if before and before['confirmed_by'] == confirmed_by else None   # a re-check by someone else leaves whose confirmation it was
            self_confirmed = state == 'confirmed' and proposer_id is not None and proposer_id == actor_id
            if self_confirmed and two['active']:
                raise SelfConfirmation(tr('这一条是你自己提的，要另一位来确认', 'You put this forward yourself, so someone else must confirm it'))
            if state == 'confirmed' and before is not None and tracked(element_id) and not may_confirm(conn, before, actor_id):   # the callers say who and how to get out first (object_types.write_confirmation)
                raise SelfConfirmation(tr('这一条在上次确认之后你改过，要另一位来确认', 'You changed this since it was last confirmed, so someone else must confirm it'))
            record, was = next_record(conn, element_id, before, content, state, actor_id)
            if was is not None:
                back[element_id] = was
            after = {'state': state, 'evidence_ref': evidence_ref, 'confirmed_by': confirmed_by, 'confirmed_at': _now(),
                     'version': before['version'] + 1 if before else 1, 'content_json': content, 'anchors_json': anchors}
            conn.execute('INSERT OR REPLACE INTO element_state(element_id, state, evidence_ref, confirmed_by, confirmed_at, version, content_json, anchors_json,'
                         ' proposed_by, confirmed_by_user_id, proposed_by_user_id, changed_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                         (element_id, *after.values(), proposed_by, confirmer_id, proposer_id, record))
            _log(conn, confirmed_by or tr('未署名', 'unsigned'), element_id, state, before=before and _logged({k: before[k] for k in after}),
                 after={**_logged(after), **({'self_confirmed': True} if self_confirmed else {})}, user_id=confirmer_id)
        for element_id, was in back.items():   # after every change of this write is in: what a definition put back stands on may be among them
            restore_if_back(conn, element_id, was)
        rows = {}
        for element_id, *_ in changes:
            cursor = conn.execute('SELECT * FROM element_state WHERE element_id = ?', (element_id,))
            rows[element_id] = dict(zip([c[0] for c in cursor.description], cursor.fetchone()))
        yield rows
        if not outer:
            conn.execute('COMMIT')
    except BaseException:
        if not outer:
            conn.execute('ROLLBACK')
        raise


# --- who changed a definition since it was last confirmed ---------------------------------------------------------------------------------------------
# One rule for every definition kind of the team workspace that a second person confirms (pipelines keep their own: whoever saved its steps since the last
# confirmation, workspace_pipelines._editors). Each keeps, in element_state.changed_json, the set of accounts that changed what it says since it was last
# confirmed (or since it was put forward): {"by": [account ids], "of": a fingerprint of the content the record describes, "was": the confirmed row an edit sent
# back, while it waits}. Nobody in the set and not its proposer may confirm it while two-person confirmation is active (may_confirm); confirming empties it;
# nothing another person does takes a name out of it. The only ways out: what it says is again exactly what was last confirmed (the set empties and, when
# nothing else sent it back, it is confirmed again as it was: restore_if_back), or a person outside the set confirms.
TRACKED = ('objtype:', 'enum:', 'relation:', 'objview:', 'objaction:', 'derived:', 'document:', 'reqrule:', 'agentprofile:', 'convention:', 'function:', 'valuetype:', 'sharedprop:', 'measure:', 'skill:')   # document: a document for answers (document_answers); reqrule: a rule item (rule_items); agentprofile: an agent profile (agent_profiles); convention: a lab's template mapping (case_template); function: a published function (published_functions); valuetype:, sharedprop: a value type and a shared property (shared_definitions); measure: a confirmed measure (measures); skill: a library skill (skill_library)


def tracked(element_id: str) -> bool:
    """Whether this rule covers the element: a definition of the team workspace that a second person confirms. The early screen's relations
    (relation:<run>:<name>) share a prefix with the workspace's (relation:<English name>) and are not covered."""
    if element_id.startswith('relation:'):
        return ':' not in element_id[len('relation:'):]
    if element_id.startswith('skill:'):   # a library skill is tracked; a personal one (skill:u<owner>:<name>) is its owner's alone, confirmed by no one
        return ':' not in element_id[len('skill:'):]
    return element_id.startswith(TRACKED)
CONTENT_WRITES = ('proposed', 'checked', 'edited')   # the log lines of a write that put a definition's content forward or changed it
SINCE = ('confirmed', 'restored')   # the log lines after which a definition is again what a second person confirmed


def fingerprint(content_json: str | None) -> str | None:
    return hashlib.sha256(content_json.encode()).hexdigest()[:16] if content_json else None


_WAS = ('content_json', 'evidence_ref', 'confirmed_by', 'confirmed_at', 'anchors_json', 'proposed_by', 'confirmed_by_user_id', 'proposed_by_user_id')


def fits(value, shape) -> bool:
    """Whether a value read back from the file has exactly this shape, every nested field and type included. A shape is 'str', 'int' (never a yes/no), either with
    '?' for "or null"; 'any' for any JSON value; ('is', v) for exactly v; ('list', item); ('pair', first, second) for a list of two; ('map', value) for an object of
    any keys; ('object', required, optional) for an object with these keys and no other; ('json', inner, nullable) for text that is itself JSON of the inner shape (a
    stored column put back as it was). Written once for every record a definition or an expectation keeps of who changed it."""
    if shape == 'any':
        return True
    if isinstance(shape, str):
        if value is None:
            return shape.endswith('?')
        base = shape.rstrip('?')
        return isinstance(value, str) if base == 'str' else isinstance(value, int) and not isinstance(value, bool) if base == 'int' else False
    kind = shape[0]
    if kind == 'is':
        return value == shape[1] and type(value) is type(shape[1])
    if kind == 'json':
        if value is None:
            return shape[2]
        try:
            return isinstance(value, str) and fits(json.loads(value), shape[1])
        except (ValueError, RecursionError):
            return False
    if kind == 'list':
        return isinstance(value, list) and all(fits(v, shape[1]) for v in value)
    if kind == 'pair':
        return isinstance(value, list) and len(value) == 2 and fits(value[0], shape[1]) and fits(value[1], shape[2])
    if kind == 'map':
        return isinstance(value, dict) and all(isinstance(k, str) and fits(v, shape[1]) for k, v in value.items())
    if kind == 'object':
        required, optional = shape[1], shape[2] if len(shape) > 2 else {}
        return (isinstance(value, dict) and set(required) <= set(value) <= set(required) | set(optional)
                and all(fits(v, required[k] if k in required else optional[k]) for k, v in value.items()))
    return False


RECORD = ('object', {'by': ('list', 'int'), 'of': 'str?'}, {'was': ('object', {
    'content_json': ('json', ('map', 'any'), False), 'evidence_ref': 'str?', 'confirmed_by': 'str?', 'confirmed_at': 'str', 'anchors_json': ('json', ('map', 'any'), True),
    'proposed_by': 'str?', 'confirmed_by_user_id': 'int?',
    'proposed_by_user_id': 'int?', 'deps': ('list', 'str'), 'reads': ('map', ('pair', 'str?', 'int?'))})})


def read_record(text, shape) -> dict | None:
    """The record kept in the file when it is JSON of exactly this shape (fits); None otherwise: a record that cannot be read whole is no record, and then who changed
    the definition is not known."""
    try:
        kept = json.loads(text) if isinstance(text, str) and text else None
    except (ValueError, RecursionError):
        return None
    return kept if fits(kept, shape) else None


def parse_record(text) -> dict | None:
    """A definition's record of who changed it (RECORD), or None."""
    return read_record(text, RECORD)


def _kept_record(row: dict) -> dict | None:
    """The record of who changed it, when it is well formed and describes the content as it stands; None when there is none (a file from before it was kept), when it
    cannot be read, or when the content was changed without it (older code writing to this file): then it is not trusted."""
    kept = parse_record(row.get('changed_json'))
    return kept if kept is not None and kept.get('of') == fingerprint(row.get('content_json')) else None


def writers_in_log(conn, element_id: str, changes=CONTENT_WRITES, since=SINCE) -> set[int]:
    """The accounts the log says wrote this element's content since its last confirmation (ever, when it never was)."""
    last = conn.execute(f'SELECT MAX(rowid) FROM log WHERE element_id = ? AND change IN ({",".join("?" * len(since))})', (element_id, *since)).fetchone()[0] or 0
    return {u for (u,) in conn.execute(f'SELECT user_id FROM log WHERE element_id = ? AND rowid > ? AND user_id IS NOT NULL AND change IN ({",".join("?" * len(changes))})',
                                       (element_id, last, *changes))}


def changers(conn, row: dict) -> set[int]:
    """The accounts that changed what this definition says since it was last confirmed (or since it was put forward). Without a record that describes the content
    as it stands, everyone the log names as having written it since, and whoever the record names: when in doubt, more people are kept from confirming, not
    fewer. Empty for what this rule does not cover (a pipeline, the early screen's definitions)."""
    if row['element_id'].startswith('pipeline:'):
        return pipeline_editors(conn, row['element_id'])
    if not tracked(row['element_id']):
        return set()
    kept = _kept_record(row)
    if kept is not None:
        return set(kept.get('by') or [])
    stale = parse_record(row.get('changed_json')) or {}
    return set(stale.get('by') or []) | writers_in_log(conn, row['element_id'])


def pipeline_editors(conn, element_id: str) -> set[int]:
    """A pipeline's own rule, its changers: the accounts that saved a definition version (its steps or its description) since its last confirmation (all of them when
    it was never confirmed). Read from its saved versions, so there is no record of its own to keep."""
    last = conn.execute('SELECT content_json FROM confirmation WHERE element_id = ? ORDER BY id DESC LIMIT 1', (element_id,)).fetchone()
    try:
        since = json.loads(last[0]).get('definition_version', 0) if last and last[0] else 0
    except (ValueError, AttributeError):
        since = 0
    since = since if isinstance(since, int) and not isinstance(since, bool) else 0
    return {u for (u,) in conn.execute('SELECT saved_by_user_id FROM pipeline_version WHERE pipeline_id = ? AND version > ? AND saved_by_user_id IS NOT NULL', (element_id, since))}


def barred(conn, row: dict) -> set[int]:
    """Who may not confirm it while two-person confirmation is active: everyone who changed it since it was last confirmed, the one who put it forward, and (an
    AI-generated derived property) everyone who labelled or reviewed a row of the sample it would be confirmed with (sample_people)."""
    return changers(conn, row) | ({row['proposed_by_user_id']} if row.get('proposed_by_user_id') is not None else set()) | sample_people(conn, row['element_id'])


def sample_people(conn, element_id: str) -> set[int]:
    """The accounts that labelled a row of a derived property's sample review, or made its last count (ai_properties: its review is part of what is confirmed).
    Those who removed a label or counted earlier since it was last confirmed are among its changers (note_contributor)."""
    if not element_id.startswith('derived:'):
        return set()
    return {u for (u,) in conn.execute('SELECT who_user_id FROM llm_label WHERE pipeline_id = ? AND who_user_id IS NOT NULL UNION '
                                       'SELECT who_user_id FROM llm_review WHERE pipeline_id = ? AND who_user_id IS NOT NULL', (element_id, element_id))}


def note_contributor(conn, element_id: str, person_id: int | None) -> None:
    """Add a person to those who changed a definition since it was last confirmed, for a change of what it is confirmed on rather than of what it says (an AI
    property's labels or review). Its content is not written, so the record keeps describing it."""
    found = conn.execute('SELECT content_json, changed_json FROM element_state WHERE element_id = ?', (element_id,)).fetchone()
    if person_id is None or found is None or not tracked(element_id):
        return
    kept = parse_record(found[1]) or {'by': [], 'of': fingerprint(found[0])}
    kept = {**kept, 'by': sorted(set(kept.get('by') or []) | {person_id})}
    conn.execute('UPDATE element_state SET changed_json = ? WHERE element_id = ?', (json.dumps(kept, ensure_ascii=False, sort_keys=True), element_id))


def may_confirm(conn, row: dict, person_id: int | None) -> bool:
    """The one test of whether this person may confirm this definition (as far as who they are goes): not while two-person confirmation is active and they are in
    barred(). A person with no account (the built-in local admin of a service without sign-in) is not kept out, as before."""
    return person_id is None or not two_person(conn)['active'] or person_id not in barred(conn, row)


def last_confirmed_content(conn, element_id: str) -> str | None:
    found = conn.execute('SELECT content_json FROM confirmation WHERE element_id = ? ORDER BY id DESC LIMIT 1', (element_id,)).fetchone()
    return found[0] if found else None


def reads_now(conn, roots) -> dict[str, list]:
    """Everything a definition reads, directly or through what those read, with what identifies it now: a definition's state and version (every change, every move to
    needs another look and every confirmation gives it a new version), a dataset's current version. Columns are covered by their dataset's version."""
    seen: dict[str, list] = {}
    stack = list(roots)
    while stack:
        node = stack.pop()
        if node in seen or node.startswith('column:'):
            continue
        if node.startswith('dataset:'):
            held = conn.execute('SELECT dataset_id FROM current_dataset WHERE name = ?', (node[len('dataset:'):],)).fetchone()
            seen[node] = ['dataset', held[0] if held else None]
        else:
            held = conn.execute('SELECT state, version FROM element_state WHERE element_id = ?', (node,)).fetchone()
            seen[node] = list(held) if held else [None, None]
        stack += [d for (d,) in conn.execute('SELECT depends_on FROM element_dep WHERE element_id = ? ORDER BY depends_on', (node,))]
    return seen


def next_record(conn, element_id: str, before: dict | None, content: str | None, state: str, actor_id: int | None) -> tuple[str | None, dict | None]:
    """(the record to keep with this write, the confirmed row to put back when the content is again what was last confirmed). A confirmation empties the set; a
    change of the content adds its writer, unless the content is again exactly what was last confirmed, which empties it; a write that changes nothing of the content
    keeps it. An edit that sends a confirmed definition back keeps the confirmed row it replaced ("was") for as long as it waits, so that putting the content back
    confirms it again as it was."""
    if not tracked(element_id):
        return None, None
    if state == 'confirmed':
        return json.dumps({'by': [], 'of': fingerprint(content)}), None
    kept = _kept_record(before) if before else None
    was = (kept or {}).get('was')
    by = changers(conn, before) if before else set()
    if before is None or content != before['content_json']:
        if before is not None and before['state'] == 'confirmed':
            deps = [d for (d,) in conn.execute('SELECT depends_on FROM element_dep WHERE element_id = ? ORDER BY depends_on', (element_id,))]
            was = {**{k: before[k] for k in _WAS}, 'deps': deps, 'reads': reads_now(conn, deps)}   # what it read when the edit set it aside, to compare when it is put back
        if content is not None and content == last_confirmed_content(conn, element_id):
            by = set()
        elif actor_id is not None:
            by = by | {actor_id}
    record = {'by': sorted(by), 'of': fingerprint(content), **({'was': was} if was else {})}
    return json.dumps(record, ensure_ascii=False, sort_keys=True), (was if was and content == was['content_json'] and state in ('proposed', 'checked') else None)


def _stands_as_confirmed(conn, element_id: str, was: dict) -> bool:
    """Whether it would still be confirmed today had the edit never happened: the datasets it was last confirmed on are still at those versions, and everything it
    reads, directly or through what those read, is exactly as it was when the edit set it aside (no change, no move to needs another look, no new confirmation, no
    new data version) and confirmed. Anything else, or anything not known, is no: then a person looks again."""
    found = conn.execute('SELECT dataset_versions_json, content_json, confirmed_by, confirmed_by_user_id, confirmed_at, evidence_ref, proposed_by, snapshot_json FROM confirmation '
                         'WHERE element_id = ? ORDER BY id DESC LIMIT 1', (element_id,)).fetchone()
    if found is not None and not _review_stands(conn, element_id, found[1], found[7]):
        return False   # an AI-generated property: the sample review it was confirmed with changed, or no longer passes
    found = found[:7] if found is not None else None
    if was.get('confirmed_by_user_id') is not None and was['confirmed_by_user_id'] in sample_people(conn, element_id):
        return False   # the one whose confirmation would be put back has labelled or counted its sample since
    if found is None or list(found[1:]) != [was[k] for k in ('content_json', 'confirmed_by', 'confirmed_by_user_id', 'confirmed_at', 'evidence_ref', 'proposed_by')]:
        return False   # what would be put back is not the confirmation on file
    try:
        versions = json.loads(found[0]) if found[0] else {}
    except ValueError:
        return False
    for name, version in (versions.items() if isinstance(versions, dict) else ()):
        now = current_dataset(conn, name)
        if now is None or now['version'] != version:
            return False
    then = was.get('reads')
    if not isinstance(then, dict) or reads_now(conn, was.get('deps') or []) != then:
        return False
    return all(mark[0] in ('confirmed', 'dataset') and mark[1] is not None for mark in then.values())


def _review_stands(conn, element_id: str, content_json: str | None, snapshot_json: str | None) -> bool:
    """For an AI-generated derived property, whether its sample review is still the one it was confirmed with and still passes (ai_properties.review_stands); for
    anything else, yes."""
    try:
        content = json.loads(content_json) if content_json else None
    except ValueError:
        return False
    if not element_id.startswith('derived:') or not isinstance(content, dict) or content.get('kind') != 'ai':
        return True
    from ontology_poc_generator.ai_properties import review_stands   # it reads this module: imported where it is used
    try:
        snapshot = json.loads(snapshot_json) if snapshot_json else {}
    except ValueError:
        return False
    return review_stands(conn, content, snapshot.get('ai_review') if isinstance(snapshot, dict) else None)


def restore_if_back(conn, element_id: str, was: dict) -> bool:
    """Inside the caller's transaction: a definition an edit sent back whose content is again exactly what was last confirmed is confirmed again as it was (the same
    person, time, evidence and anchors; no new confirmation is recorded) when nothing else sent it back (_stands_as_confirmed). The log says it was put back."""
    row = conn.execute('SELECT state, content_json, version FROM element_state WHERE element_id = ?', (element_id,)).fetchone()
    if row is None or row[0] not in ('proposed', 'checked') or row[1] != was['content_json'] or not _stands_as_confirmed(conn, element_id, was):
        return False
    conn.execute("UPDATE element_state SET state = 'confirmed', evidence_ref = ?, confirmed_by = ?, confirmed_at = ?, anchors_json = ?, proposed_by = ?, confirmed_by_user_id = ?, "
                 "proposed_by_user_id = ?, reason = NULL, cause = NULL, via = NULL, changed_json = ? WHERE element_id = ?",
                 (was['evidence_ref'], was['confirmed_by'], was['confirmed_at'], was['anchors_json'], was['proposed_by'], was['confirmed_by_user_id'], was['proposed_by_user_id'],
                  json.dumps({'by': [], 'of': fingerprint(was['content_json'])}), element_id))
    actor = current_actor()
    _log(conn, actor['display_name'] if actor else tr('未署名', 'unsigned'), element_id, 'restored', before={'state': row[0], 'version': row[2]},
         after={'state': 'confirmed', 'confirmed_by': was['confirmed_by'], 'confirmed_at': was['confirmed_at'], 'version': row[2]})
    return True


def drop_was(conn, element_id: str) -> None:
    """Something other than an edit sent it back (a person sent it back): putting its content back no longer confirms it again by itself."""
    conn.execute("UPDATE element_state SET changed_json = json_remove(changed_json, '$.was') WHERE element_id = ? AND json_valid(changed_json) AND json_type(changed_json) = 'object'",
                 (element_id,))


def set_element_states(conn, changes: list[tuple]) -> dict[str, dict]:
    """element_state_writes with nothing else to save: the rows are kept straight away."""
    with element_state_writes(conn, changes) as rows:
        return rows


def element_contents(conn, prefix: str) -> dict[str, dict]:
    """The confirmed definitions on file under this prefix, keyed by what follows it: the content with who confirmed it,
    when, and which version."""
    return {element_id[len(prefix):]: {**json.loads(content), 'confirmed_by': by, 'confirmed_at': at, 'version': version}
            for element_id, content, by, at, version in conn.execute(
                "SELECT element_id, content_json, confirmed_by, confirmed_at, version FROM element_state "
                "WHERE substr(element_id, 1, ?) = ? AND state = 'confirmed' AND content_json IS NOT NULL", (len(prefix), prefix))}


def store_anchors(conn, element_id: str, anchors: dict) -> None:
    """Attach anchors (anchors.stored) to an element that has none, as they were worked out from the rows an earlier run kept. Nothing
    else about the element changes: not its state, its person, its time or its version."""
    conn.execute('UPDATE element_state SET anchors_json = ? WHERE element_id = ? AND anchors_json IS NULL',
                 (json.dumps(anchors, ensure_ascii=False, sort_keys=True), element_id))


def element_rows(conn, prefix: str, state: str) -> dict[str, dict]:
    """The elements under this prefix in this state, keyed by what follows it: {'element_id', 'content' (the definition, or None),
    'anchors' (what it was confirmed on), 'review' (what changed, for a checked one), 'confirmed_by', 'confirmed_at', 'version',
    'evidence_ref'}."""
    out = {}
    for element_id, content, anchored, by, at, version, evidence in conn.execute(
            'SELECT element_id, content_json, anchors_json, confirmed_by, confirmed_at, version, evidence_ref FROM element_state '
            'WHERE substr(element_id, 1, ?) = ? AND state = ?', (len(prefix), prefix, state)):
        stored = json.loads(anchored) if anchored else {}
        out[element_id[len(prefix):]] = {'element_id': element_id, 'content': json.loads(content) if content else None, 'anchors': stored.get('anchors'),
                                         'review': stored.get('review'), 'confirmed_by': by, 'confirmed_at': at, 'version': version, 'evidence_ref': evidence}
    return out


def element_rejected(conn, prefix: str) -> set[str]:
    """What follows the prefix, for every element under it that a person rejected."""
    return {element_id[len(prefix):] for (element_id,) in conn.execute(
        "SELECT element_id FROM element_state WHERE substr(element_id, 1, ?) = ? AND state = 'rejected'", (len(prefix), prefix))}


def element_ids(conn, prefix: str) -> list[str]:
    """Every element id on file that starts with this prefix."""
    return [r[0] for r in conn.execute("SELECT element_id FROM element_state WHERE substr(element_id, 1, ?) = ?", (len(prefix), prefix))]


def _dataset(conn, where: str, args: tuple) -> dict | None:
    cursor = conn.execute(f'SELECT * FROM dataset WHERE {where}', args)
    row = cursor.fetchone()
    return dict(zip([c[0] for c in cursor.description], row)) if row else None


def fan_note() -> str:
    return tr('含重复计算：关联后一行变多行', 'Counts repeated rows: a join turned one row into several')


def fan_marks(conn, dataset_id: int, reader=None) -> set[str]:
    """The number columns of this version of a dataset that a pipeline wrote from a figure a join repeated: the ones FAN_NOTE is shown on. A name or a code a join
    copied is marked too (fan_origins: what refuses reads that), but the note stays with what a person adds up. `reader` (reader_rows.Reader): over their rows
    when a row rule limits them on the dataset (fan_origins)."""
    marked = {c for (c,) in conn.execute('SELECT f.column_name FROM column_fan f JOIN "column" c ON c.dataset_id = f.dataset_id AND c.name = f.column_name '
                                         "WHERE f.dataset_id = ? AND c.inferred_type IN ('integer', 'decimal')", (dataset_id,))}
    return marked & set(fan_origins(conn, dataset_id, reader)) if marked and reader is not None else marked


def fan_origins(conn, dataset_id: int, reader=None) -> dict[str, str]:
    """{column: the pipeline whose join copied it} for the columns of fan_marks; empty when there are none. `reader` (reader_rows.Reader), when a row rule limits
    them on the dataset: only the columns whose mark stands over their rows, as if no other row were there (a side measured row by row whose source row is on
    two of their rows, a side not measured row by row, or a version from before sides were kept)."""
    rows = conn.execute('SELECT column_name, origin FROM column_fan WHERE dataset_id = ? ORDER BY column_name', (dataset_id,)).fetchall()
    if not rows:
        return {}
    origin, changes, name, table = conn.execute('SELECT origin, changes_json, name, table_name FROM dataset WHERE id = ?', (dataset_id,)).fetchone()
    writer = ((json.loads(changes) if changes else {}).get('pipeline') or {}).get('id') or (origin or '').removeprefix('pipeline:').rpartition('@')[0] or origin
    found = {column: marked or writer for column, marked in rows}
    if reader is None or reader.limit(conn, name).clauses is None:
        return found
    from ontology_poc_generator import reader_rows   # reader_rows reads through this module
    dataset = {'name': name, 'table_name': table}
    stored = [c[1] for c in conn.execute(f'PRAGMA table_info({_quote(table)})')]
    rule, params = reader_rows.where(conn, dataset, reader, stored, _quote)
    repeated = {side for (side,) in conn.execute(
        f'SELECT DISTINCT side FROM (SELECT side FROM fan_copy WHERE dataset_id = ? AND n IN (SELECT {table_row(conn, _quote(table))} FROM {_quote(table)} WHERE {rule}) '
        'GROUP BY side, source HAVING COUNT(*) > 1)', (dataset_id, *params))}
    sides: dict[str, list] = {}
    for column, side, measured in conn.execute('SELECT column_name, side, measured FROM column_fan_side WHERE dataset_id = ?', (dataset_id,)):
        sides.setdefault(column, []).append((side, measured))
    return {column: pipeline for column, pipeline in found.items()
            if column not in sides or any(not measured or side in repeated for side, measured in sides[column])}


def shown_pipeline(conn, pipeline: str | None, user: dict | None) -> str | None:
    """The pipeline's name for a person who may open it; None for anyone else."""
    from ontology_poc_generator.object_types import element_row   # these modules read this one: imported where it is used
    from ontology_poc_generator.workspace_pipelines import pipeline_id, pipeline_visible
    row = element_row(conn, pipeline_id(pipeline)) if pipeline else None
    return pipeline if row is not None and pipeline_visible(conn, row, user) else None


def fan_pipelines(conn, dataset_id: int, user: dict | None) -> dict[str, str | None]:
    """{column: the pipeline whose join copied it, or None for a person who may not open that pipeline} for every marked column of this version, of any type."""
    from ontology_poc_generator import reader_rows   # reader_rows reads through this module
    out, seen = {}, {}
    for column, pipeline in fan_origins(conn, dataset_id, reader_rows.reader_of(conn, user) if user is not None else None).items():   # over their rows, when a row rule limits them
        if pipeline not in seen:
            seen[pipeline] = shown_pipeline(conn, pipeline, user)
        out[column] = seen[pipeline]
    return out


def input_versions(conn, versions: dict) -> list[int]:
    """The ids of the dataset versions a run read ({name: version}; a view's entry is not a dataset)."""
    return [r[0] for name, version in (versions or {}).items() if isinstance(version, int)
            for r in conn.execute('SELECT id FROM dataset WHERE name = ? AND version = ?', (name, version)).fetchall()]


def not_measured(conn, dataset_id: int, seen: frozenset = frozenset()) -> str | None:
    """The pipeline to run again when this version was written by a pipeline before its copies were measured: one with a join (or whose run left no steps to tell),
    or one that read a version that was not measured. The one named is the first to run again: an input's, when the current version of an input is not measured
    either. None for an upload, a measured version, and a pipeline without a join over measured inputs."""
    row = conn.execute('SELECT changes_json FROM dataset WHERE id = ?', (dataset_id,)).fetchone()
    pipeline = ((json.loads(row[0]) if row and row[0] else {}) or {}).get('pipeline')
    if not pipeline or dataset_id in seen or conn.execute('SELECT 1 FROM column_fan_measured WHERE dataset_id = ?', (dataset_id,)).fetchone():
        return None
    seen = seen | {dataset_id}
    read = pipeline.get('inputs') or {}
    nodes = conn.execute('SELECT nodes_json FROM pipeline_run WHERE id = ?', (pipeline.get('run'),)).fetchone()
    joins = nodes is None or not nodes[0] or any(n.get('type') == 'join' for n in json.loads(nodes[0]))
    if not joins and not any(not_measured(conn, d, seen) for d in input_versions(conn, read)):
        return None
    for name in read:   # an input still not measured now is the one to run first
        now = current_dataset(conn, name)
        upstream = not_measured(conn, now['id'], seen) if now else None
        if upstream:
            return upstream
    return pipeline.get('id')


def not_measured_refusal(dataset: str, pipeline: str | None) -> str:
    """Why every aggregate but a count, a count distinct, a min and a max is refused on a version not measured, and what to do. Nothing is said of rows."""
    if not pipeline:   # a person who may not open pipelines: neither what is behind the type nor a step they cannot take
        return tr('这些数据是在检查重复之前由管道写出的：没有量过关联有没有把一行变成几行，所以现在不拿它的数来统计（计数、去重计数、最大、最小照常）。请建设者把写它的管道重新运行一次',
                  'This data was written by a pipeline before repeats were measured: nobody measured whether a join turned one row into several, so its figures are not '
                  'worked out now (a count, a distinct count, a max and a min still are). Ask a builder to run the pipeline that writes it again once')
    return tr(f'“{dataset}”这一版是在检查重复之前写出的：没有量过关联有没有把一行变成几行，所以现在不拿它的数来统计（计数、去重计数、最大、最小照常）。请把管道“{pipeline}”重新运行一次',
              f'This version of "{dataset}" was written before repeats were measured: nobody measured whether a join turned one row into several, so its figures are not '
              f'worked out now (a count, a distinct count, a max and a min still are). Have the pipeline "{pipeline}" run again once')


REPEAT_SAFE = ('count', 'count_distinct', 'min', 'max')   # what copies of a value do not change: every other aggregate of a column in fan_marks is refused


def fan_refusal(column: str, pipeline: str | None, fn: str) -> str:
    """Why an aggregate (a sum, an average, a median, a percentile, a distribution) of a column in fan_marks is not worked out, and where to work it out instead.
    Refused, never corrected: which copies of the figure are the same one is the pipeline's to say, not the question's. `pipeline` None: the asker may not open it,
    so it is not named. Nothing is said of rows: a person limited to some rows gets the same sentence."""
    how = tr('加起来', 'adding it up') if fn == 'sum' else tr('求平均', 'averaging it') if fn in ('avg', 'average') else tr('拿来统计', 'working it out')
    who = tr(f'管道“{pipeline}”', f'the pipeline "{pipeline}"') if pipeline else tr('一个管道', 'a pipeline')
    return tr(f'“{column}”是{who}关联后写出的数：关联把一行变成了几行，这个数重复了，{how}会把同一笔算好几次，所以不算。请到每件事只有一行的类型上去算（例如每个订单一行的那个类型）',
              f'"{column}" was written by {who} after a join turned one row into several: the figure repeats, and {how} would count the same amount several times, '
              f'so it is not worked out. Work it out on the type that has one row per thing (for example the one with one row per order)')


DRAFTED_BY_MODEL = 'case_drafter:'   # the origin of a dataset version the case drafter wrote: case_drafter:<prompt version>:<model>


# The columns of a case set the case drafter wrote that the model wrote: its purpose, the clauses it chose to cite, and its steps and expected values (in the
# case grammar, but the model's choice; the defaults count shows it chose values). The id and the specification's version are code's and are not marked.
# Which of them a re-upload can match by similarity is another question (_Marked: prose only); the others keep their mark by header or place.
DRAFTED_MODEL_COLUMNS = ('purpose', 'requirements', 'steps', 'expected')


def drafted_by_model(origin) -> bool:
    """Whether a dataset version's origin says the case drafter wrote it: its rows are the model's words, labelled so wherever they go out (model_text)."""
    return isinstance(origin, str) and origin.startswith(DRAFTED_BY_MODEL)


MODEL_TEXT_KEPT = 'model_text_kept'     # the log line of a person's upload over model-written columns: the mark stays, with who edited it
MODEL_TEXT_OWN_ASKED = 'model_text_own_requested'   # the uploader asks to own the words of named columns (own_words)
MODEL_TEXT_OWNED = 'model_text_owned'   # another person confirmed it: the mark comes off those columns (confirm_own)
MATCH_SHARE = 0.5   # a column of a new upload keeps the mark when at least this share of its filled cells match a marked column it was uploaded over (_Marked)
PIECE_WORDS, PIECE_CHARS = 3, 6   # a piece shorter than a D-1 run that still matches: 3 words, or 6 characters of a text with CJK (a split column's half)


def model_written_columns(conn, dataset_id: int) -> list[str]:
    """The columns of this dataset version that hold what a model wrote, in the version's order (check D-1: wherever their cells go out, they are labelled).
    The mark is set by the producer and travels with the data: the columns of a version the case drafter wrote whose values the model wrote
    (DRAFTED_MODEL_COLUMNS), a column a pipeline wrote from a model's answer or from a marked input (column_mark 'ai'), a column a person's upload kept from a
    marked version (carry_model_marks). Empty for anything else."""
    found = conn.execute('SELECT origin FROM dataset WHERE id = ?', (dataset_id,)).fetchone()
    if found is None:
        return []
    drafted = drafted_by_model(found[0])
    marked = {n for (n,) in conn.execute("SELECT column_name FROM column_mark WHERE dataset_id = ? AND mark = 'ai'", (dataset_id,))}
    return [n for (n,) in conn.execute('SELECT name FROM "column" WHERE dataset_id = ? ORDER BY position', (dataset_id,)) if n in marked or (drafted and n in DRAFTED_MODEL_COLUMNS)]


def _carried(conn, dataset_id: int) -> dict:
    found = conn.execute('SELECT changes_json FROM dataset WHERE id = ?', (dataset_id,)).fetchone()
    return (json.loads(found[0]) if found and found[0] else {}).get('model_written') or {}


def model_edited_by(conn, dataset_id: int) -> list[str]:
    """Who edited model-written columns into this version and the ones it was uploaded over, first to last (carry_model_marks); empty when nobody did."""
    return list(_carried(conn, dataset_id).get('edited_by') or [])


def model_changed(conn, dataset_id: int) -> dict[str, int]:
    """{column: cells the uploader changed} for each column of this version that still carries the mark it kept from the version it was uploaded over: its filled
    cells that are not a cell of that column (carry_model_marks). Only such a column, with at least one changed cell, may be owned (own_words)."""
    marked = set(model_written_columns(conn, dataset_id))
    return {c: v['changed'] for c, v in (_carried(conn, dataset_id).get('columns') or {}).items() if c in marked}


def _column_cells(conn, dataset: dict, column: str) -> list[str]:
    """Every cell of a column in row order, trimmed ('' for an empty one)."""
    table = conn.execute('SELECT table_name FROM dataset WHERE id = ?', (dataset['id'],)).fetchone()[0]
    return [str(v).strip() if v is not None else '' for (v,) in conn.execute(f'SELECT {_quote(column)} FROM {_quote(table)} ORDER BY {table_row(conn, _quote(table))}')]   # rowid, or its other name (sql_names)


def _cells(conn, dataset: dict, column: str) -> list[str]:
    """The filled cells of a column, as stored."""
    return [c for c in _column_cells(conn, dataset, column) if c]


CLAUSE_NUMBER = r'(?:[A-Z]{1,3}\d+(?:\.\d+)*|\d+(?:\.\d+)+)[a-z]?'   # a clause's own number in a specification: R4.1, 4.1.2 (rule_items reads labels by it)
_CLAUSES = re.compile(rf'{CLAUSE_NUMBER}(?:\s*[;,]\s*{CLAUSE_NUMBER})*', re.ASCII)   # a cell that cites clauses: R1.1; R1.2
_NUMBER = re.compile(r'[+-]?(\d+([.,]\d+)*|\d*\.\d+)(e[+-]?\d+)?%?')


def _telling(cell: str) -> bool:
    """Whether a cell equal to a marked column's cell says it came from there: not a number and not one word (in normal form), for anyone may type those;
    but a cell citing clauses by their numbers (R1.1) does, since which clauses to cite was the model's choice."""
    if _NUMBER.fullmatch(cell.strip().casefold()):   # 1, 2.5, 4.1.2: a number first, even where a clause could be numbered so
        return False
    if _CLAUSES.fullmatch(cell.strip()):
        return True
    flat = normal(cell)
    return bool(flat) and not _NUMBER.fullmatch(flat) and ' ' in flat


def _unchanged_share(conn, dataset: dict, name: str, cells: list[str], old: dict, column: str) -> bool:
    """Whether at least MATCH_SHARE of a column's telling cells (_telling: not numbers, not one word) equal, in normal form, the cells of a marked column of
    the version it was uploaded over: row by row by the upload's key when both versions have it, else as a multiset (each old cell used once). A column with
    no telling cell is never matched this way."""
    key = (json.loads(conn.execute('SELECT changes_json FROM dataset WHERE id = ?', (dataset['id'],)).fetchone()[0] or '{}').get('key_columns') or [])
    names = lambda d: {n for (n,) in conn.execute('SELECT name FROM "column" WHERE dataset_id = ?', (d['id'],))}
    filled = [c for c in cells if _telling(c)]   # numbers and one-word cells say nothing of where they came from
    if not filled:
        return False   # nothing left: the column keeps a mark only by header or place
    if key and set(key) <= names(dataset) and set(key) <= names(old):
        keyed = lambda d, c: zip(zip(*(_column_cells(conn, d, k) for k in key)), _column_cells(conn, d, c))
        before = {k: normal(v) for k, v in keyed(old, column)}
        same = sum(1 for k, v in keyed(dataset, name) if _telling(v) and before.get(k) == normal(v))
    else:
        left = Counter(normal(c) for c in _cells(conn, old, column))
        same = 0
        for c in filled:
            if left[normal(c)] > 0:
                left[normal(c)] -= 1
                same += 1
    return bool(filled) and same >= MATCH_SHARE * len(filled)


def _in_place(new: list[str], old: list[str]) -> bool:
    """Whether at least MATCH_SHARE of a column's filled cells equal, unchanged, the cells of the column that stood in its place, row by row."""
    filled = [i for i, c in enumerate(new) if c]
    return bool(filled) and sum(i < len(old) and new[i] == old[i] for i in filled) >= MATCH_SHARE * len(filled)


def _cjk_text(text: str) -> bool:
    return len(re.findall(r'[㐀-鿿]', text)) >= PIECE_CHARS


def _pieces(text: str, size: int | None = None) -> set[str]:
    """The pieces of a cell a split may leave: its runs of PIECE_WORDS words, or of PIECE_CHARS characters when it has CJK (or of `size` words or characters)."""
    if _cjk_text(text):
        n = size or PIECE_CHARS
        return {text[i:i + n] for i in range(len(text) - n + 1)}
    words, n = text.split(' '), size or PIECE_WORDS
    return {' '.join(words[i:i + n]) for i in range(len(words) - n + 1)}


class _Marked:
    """A marked column of the version a person uploaded over, as a cell of the new version is matched against it. Only its cells that D-1 counts as prose
    (model_text.sentences) can be matched: a number, a date, an id, a short value or a code is never the model's words by being equal to one. All text is
    compared in D-1's normal form (model_text.normal: NFKC, casefolded, no punctuation, one space). A cell matches when it
    - is one of those cells, or
    - shares a run with one of them: D-1's own runs, 6 words or 12 CJK characters (model_text.noted_runs, text_runs), so a cell with words added or a column
      merged from it still matches, and the carry and the check cannot drift apart, or
    - is a piece of one of them, or holds one, of at least PIECE_WORDS words or PIECE_CHARS CJK characters: a split column's halves are shorter than a run."""
    def __init__(self, cells: list[str]):
        self.every = {normal(c) for c in cells}   # what an unchanged cell equals
        prose = [c for c in cells if sentences(c)]
        self.cells = {normal(c) for c in prose}
        self.runs = {r for c in prose for r in noted_runs(c)[0]}
        self.pieces = {p for c in self.cells for p in _pieces(c)}
        # cells long enough to count when another cell holds them whole, and too short for a run (one held with its runs shares them)
        self.short = {c for c in self.cells if _pieces(c) and not noted_runs(c)[0]}
        self.longest = max((_size(c) for c in self.short), default=0)

    def matches(self, cell: str, windows: set[str]) -> bool:
        """Whether a cell, in normal form with its windows (text_runs), matches this column."""
        if not self.cells:
            return False
        if cell in self.cells or windows & self.runs:
            return True
        mine = _pieces(cell)
        if mine and mine <= self.pieces:   # every piece of it is a piece of the column's cells: a half of a split cell
            return True
        least = PIECE_CHARS if _cjk_text(cell) else PIECE_WORDS
        return any(p in self.short for n in range(least, min(_size(cell), self.longest) + 1) for p in _pieces(cell, n))   # holds a short cell whole: a merge


def _size(text: str) -> int:
    return len(text) if _cjk_text(text) else len(text.split(' '))


def carry_model_marks(conn, dataset: dict, before: list[dict], who: str) -> list[str]:
    """A person's upload over a version with model-written columns (the current one, or the older one whose content it repeats): the mark goes by content, not by
    header. A column of the new version keeps it when at least MATCH_SHARE of its filled cells match the prose of one marked column of that version (_Marked:
    the same cell, a D-1 run of one, or a piece of one, in D-1's normal form), whatever its name or place now: a renamed, moved, edited, merged or split column stays marked, a column
    the person wrote anew does not, and a column left out goes. A marked column with no prose (steps, expected values, clause ids) cannot be matched by
    similarity: it keeps its mark when a column has its header (any case), stands in its place with at least MATCH_SHARE of its cells unchanged, or, under
    any header and in any place, has at least MATCH_SHARE of its telling cells unchanged (by key, or as a multiset; _telling leaves out numbers and one-word
    cells, but not clause numbers). The version says who edited it and, for each column, which column it came from and how many of
    its cells are not that column's own (changes.model_written); the log keeps a line. Only a person who asks, and another who confirms, take the mark off
    (own_words). Run inside the upload's transaction. Returns the columns marked."""
    sources = {(b['version'], c): _Marked(_cells(conn, b, c)) for b in before if b for c in model_written_columns(conn, b['id'])}
    if not sources:
        return []
    places = {(b['version'], c): p for b in before if b for c, p in conn.execute('SELECT name, position FROM "column" WHERE dataset_id = ?', (b['id'],))}
    plain = {key for key, m in sources.items() if not m.cells}   # marked columns with no prose (steps, values, clause ids): no similarity can carry them
    kept = {}
    for name, position in conn.execute('SELECT name, position FROM "column" WHERE dataset_id = ? ORDER BY position', (dataset['id'],)).fetchall():
        cells = _cells(conn, dataset, name)
        if not cells:
            continue
        # a marked column without prose keeps its mark by its header (any case), in its place with at least half its cells unchanged, or anywhere under any
        # header with at least half its telling cells unchanged (by key, or as a multiset); a person's own numbers or words never take it
        of = lambda key: next(b for b in before if b and b['version'] == key[0])
        same = next((key for key in sorted(plain) if key[1].casefold() == name.casefold()), None) or \
            next((key for key in sorted(plain) if places[key] == position and _in_place(_column_cells(conn, dataset, name), _column_cells(conn, of(key), key[1]))), None) or \
            next((key for key in sorted(plain) if _unchanged_share(conn, dataset, name, cells, of(key), key[1])), None)
        if same:
            kept[name] = {'version': same[0], 'column': same[1], 'changed': sum(normal(c) not in sources[same].every for c in cells)}
            continue
        flat = [normal(c) for c in cells]
        windows = [text_runs(c) for c in flat]
        (version, column), seen = max(((key, sum(m.matches(c, w) for c, w in zip(flat, windows))) for key, m in sources.items() if key not in plain),
                                      key=lambda kv: kv[1], default=((None, None), 0))
        if seen and seen >= MATCH_SHARE * len(cells):
            kept[name] = {'version': version, 'column': column, 'changed': sum(c not in sources[(version, column)].every for c in flat)}
    if not kept:
        return []
    conn.executemany("INSERT OR IGNORE INTO column_mark(dataset_id, column_name, mark) VALUES (?, ?, 'ai')", [(dataset['id'], c) for c in kept])
    edited = [*dict.fromkeys(n for b in before if b for n in model_edited_by(conn, b['id']))]
    edited = [*[n for n in edited if n != who], who]
    from_version = next(iter(kept.values()))['version']
    changes = json.loads(conn.execute('SELECT changes_json FROM dataset WHERE id = ?', (dataset['id'],)).fetchone()[0] or '{}')
    conn.execute('UPDATE dataset SET changes_json = ? WHERE id = ?',
                 (json.dumps({**changes, 'model_written': {'from_version': from_version, 'edited_by': edited, 'columns': kept}}, ensure_ascii=False), dataset['id']))
    _log(conn, who, f'dataset:{dataset["name"]}', MODEL_TEXT_KEPT, after={'version': dataset['version'], 'from_version': from_version, 'columns': list(kept),
                                                                          'came_from': {c: v['column'] for c, v in kept.items() if v['column'] != c}})
    return list(kept)


class ModelContent:
    """What a model wrote under a dataset's name: the model-written columns of every version a model produced (the case drafter's, a pipeline's), read from the
    stored versions themselves, not from names, places or what an upload carried. A cell holds model content when it equals one of those cells (in D-1's normal
    form) or matches one by the carry's prose rules (_Marked: a D-1 run, a piece of 3 words or 6 CJK characters)."""
    def __init__(self, conn, name: str):
        cells = []
        for (dataset_id, table) in conn.execute("SELECT id, table_name FROM dataset WHERE name = ? AND (substr(origin, 1, ?) = ? OR origin LIKE 'pipeline:%')",
                                                (name, len(DRAFTED_BY_MODEL), DRAFTED_BY_MODEL)).fetchall():
            cells += [c for column in model_written_columns(conn, dataset_id) for c in _cells(conn, {'id': dataset_id}, column)]
        self.every = {normal(c) for c in cells}
        self.prose = _Marked(cells)

    def holds(self, cell: str) -> bool:
        flat = normal(cell)
        return flat in self.every or self.prose.matches(flat, text_runs(flat))

    def differing(self, cells: list[str]) -> int:
        """How many of these filled cells hold no model content."""
        return sum(not self.holds(c) for c in cells if c)


def model_ownable(conn, dataset: dict, content: ModelContent | None = None) -> dict[str, int]:
    """{column: cells that differ from model content} for each marked column of this version whose content is not what a model wrote: at least MATCH_SHARE of
    its filled cells hold no model content (ModelContent). Only those may be owned (own_words), whatever the column's name or history, checked again on every
    request and confirmation. A column whose content is the model's (a person's own column of R1.1 included) stays marked: the person edits it, or it stays."""
    content = content or ModelContent(conn, dataset['name'])
    out = {}
    for column in model_written_columns(conn, dataset['id']):
        cells = _cells(conn, dataset, column)
        differ = content.differing(cells)
        if cells and differ >= MATCH_SHARE * len(cells):
            out[column] = differ
    return out


def own_request(conn, dataset_id: int) -> dict | None:
    """The request to own named columns of this version that waits for a second person: {columns, changed, who, who_user_id, at}; None when there is none.
    It is kept on the version (changes.model_written.own_request) and each step in the log, so the file has no table of its own for it."""
    asked = _carried(conn, dataset_id).get('own_request')
    return dict(asked) if asked else None


def set_own_request(conn, dataset_id: int, asked: dict | None) -> None:
    """Keep (or, with None, close) the waiting request on the version. Run inside the caller's transaction."""
    changes = json.loads(conn.execute('SELECT changes_json FROM dataset WHERE id = ?', (dataset_id,)).fetchone()[0] or '{}')
    model = {k: v for k, v in (changes.get('model_written') or {}).items() if k != 'own_request'}
    conn.execute('UPDATE dataset SET changes_json = ? WHERE id = ?',
                 (json.dumps({**changes, 'model_written': {**model, **({'own_request': asked} if asked else {})}}, ensure_ascii=False), dataset_id))


def version_model_written(conn, name: str, version) -> bool:
    """Whether this version of the dataset has a column that holds what a model wrote (model_written_columns)."""
    found = conn.execute('SELECT id FROM dataset WHERE name = ? AND version = ?', (name, version)).fetchone()
    return bool(found and model_written_columns(conn, found[0]))


def dataset_origin(conn, name: str, version: int):
    found = conn.execute('SELECT origin FROM dataset WHERE name = ? AND version = ?', (name, version)).fetchone()
    return found[0] if found else None


def current_dataset(conn, name: str) -> dict | None:
    """The version the person last uploaded under this name: not necessarily the highest number, because uploading
    older content again makes that older version current."""
    return _dataset(conn, 'id = (SELECT dataset_id FROM current_dataset WHERE name = ?)', (name,))


def _unique_names(records) -> list[str]:
    """Column names in first-seen order; a name equal to an earlier one apart from case gets _2, _3 (SQLite names are
    case-insensitive), and so does the third of rowid, _rowid_ and oid: with all three taken a row's number has no name to be
    read by (sql_names.row_name)."""
    stored: list[str] = []
    for key in dict.fromkeys(k for r in records for k in r):
        name, n = key, 1
        while name.lower() in {x.lower() for x in stored} or (name.lower() in ROW_NAMES and {*ROW_NAMES} <= {name.lower(), *(x.lower() for x in stored)}):
            n += 1
            name = f'{key}_{n}'
        stored.append(name)
    return stored


def stored_names(headers, stored) -> dict[str, str]:
    """{header: the column it is stored as} for the headers of a file that updates a dataset with these stored columns, renamed as an upload renames them
    (_unique_names): the file's own repeats first (Name and name: name_2; rowid, _rowid_, oid: oid_2), then a header that clashes with a stored column
    apart from case, or is a row name beside the other two, goes to the column its upload made of it (name_2, oid_2) when the dataset has one."""
    headers = list(dict.fromkeys(headers))
    own = dict(zip(headers, _unique_names([dict.fromkeys(headers)])))
    exact, lowered = set(stored), {str(s).lower() for s in stored}
    used = {n for n in own.values() if n in exact}
    out = {}
    for header in headers:
        name = own[header]
        if name not in exact and (name.lower() in lowered or (name.lower() in ROW_NAMES and {*ROW_NAMES} - {name.lower()} <= lowered)):
            name = next((f'{name}_{n}' for n in range(2, len(lowered) + 2) if f'{name}_{n}' in exact and f'{name}_{n}' not in used), name)
            used.add(name)
        out[header] = name
    return out


def import_records(conn, name: str, records, origin: str, file_sha256: str, who: str = 'system',
                   rows_in: int | None = None, dropped: dict | None = None, mode: str | None = None, changes: dict | None = None,
                   reuse: bool = True, keeps_current: bool = False) -> dict:
    """Store every record as a row of a new dataset version, or return the version already holding this content (reuse=False always
    stores a new one); either way that version becomes the current one, unless keeps_current: then the name's current version is left
    where it is (a name with none gets this one). The run-based screen imports that way: what it imports is its own run's, and a
    person's choice of current version in the workspace is not its to change. rows_in is the number of data rows in the file and dropped says
    how many of them the reader left out and why ({'blank': 2, 'title': 1}); without them the records are all there was.
    mode ('new', 'update_by_key', 'overwrite') and changes ({'changed', 'added', 'unchanged', ...}) are kept on the version beside who.
    Raises RowCountMismatch, writing nothing, when the rows do not add up or what was stored is not what was received."""
    staged = records if getattr(records, 'staged', False) else None   # rows in a staging file (import_staging.Staged): copied from it, described already
    if staged is None:
        heavy_work.need()   # the stored rows are read back column by column: during a request, in a slot (under the upload lock: one at a time already)
    dropped = {k: n for k, n in (dropped or {}).items() if n}
    expected = len(records)
    rows_in = expected + sum(dropped.values()) if rows_in is None else rows_in
    if rows_in != expected + sum(dropped.values()):
        raise RowCountMismatch(tr(f'{name}：文件里有 {rows_in} 行，读到 {expected} 行、丢掉 {sum(dropped.values())} 行，对不上，已取消导入', f'{name}: the file has {rows_in} rows, {expected} were read and {sum(dropped.values())} dropped, which does not add up, so the import was cancelled'))
    existing = _dataset(conn, 'name = ? AND file_sha256 = ? ORDER BY version DESC LIMIT 1', (name, file_sha256)) if reuse else None
    if existing:
        if not (keeps_current and current_dataset(conn, name)):
            _set_current(conn, who, existing)
        return {**existing, 'reused': True}
    names = staged.names if staged is not None else _unique_names(records)
    if not names:
        raise ValueError(f'{name}: no columns to store')
    if mode is None and keeps_current and not current_dataset(conn, name):
        mode = 'new'   # the first version of a name, made by the old screen: a new dataset like any other, so it shows in Tasks
    originals = None if staged is not None else list(dict.fromkeys(k for r in records for k in r))
    outer = conn.in_transaction   # a caller that writes more with the version (an approved action) holds the transaction: it commits or rolls back with them
    if not outer:
        conn.execute('BEGIN IMMEDIATE')   # the write lock now: a transaction that reads first and writes later is refused at once, not waited for, when another holds it
    try:
        version = (conn.execute('SELECT COALESCE(MAX(version), 0) FROM dataset WHERE name = ?', (name,)).fetchone()[0]) + 1
        dataset_id = conn.execute('INSERT INTO dataset(name, version, origin, file_sha256, rows_in, rows_stored, table_name, imported_at, dropped_json, who, mode, changes_json, who_user_id)'
                                  " VALUES (?, ?, ?, ?, ?, 0, '', ?, ?, ?, ?, ?, ?)",
                                  (name, version, origin, file_sha256, rows_in, _now(), json.dumps(dropped) if dropped else None, who, mode,
                                   None if changes is None else json.dumps(changes, ensure_ascii=False), actor_id_for(who))).lastrowid
        table = f'ds_{dataset_id}'
        if staged is not None:
            staged.fill(conn, table)
        else:
            conn.execute(f'CREATE TABLE {_quote(table)} ({", ".join(_quote(n) + " TEXT" for n in names)})')
            conn.executemany(f'INSERT INTO {_quote(table)} VALUES ({", ".join("?" * len(names))})',
                             ([r.get(n) for n in originals] for r in records))
        from ontology_poc_generator.reader_rows import whole_marker   # reader_rows reads through this module
        written = f'{_quote(table)} {whole_marker({"table_name": table}, "write")}'   # the version this write makes, every row of it: its count and its columns' numbers
        rows_stored = conn.execute(f'SELECT COUNT(*) FROM {written}').fetchone()[0]
        if rows_stored != expected:
            raise RowCountMismatch(tr(f'{name}：读到 {expected} 行，只存入 {rows_stored} 行，已取消导入', f'{name}: {expected} rows were read but only {rows_stored} stored, so the import was cancelled'))
        conn.execute('UPDATE dataset SET rows_stored = ?, table_name = ? WHERE id = ?', (rows_stored, table, dataset_id))
        for position, column in enumerate(names):
            d = staged.described[position] if staged is not None else _describe([row[0] for row in conn.execute(f'SELECT {_quote(column)} FROM {written}')])
            conn.execute('INSERT INTO "column" VALUES (?, ?, ?, ?, ?, ?, ?)',
                         (dataset_id, column, position, d['inferred_type'], d['distinct_count'], d['missing_count'], d['value_counts_json']))
        if not (keeps_current and conn.execute('SELECT 1 FROM current_dataset WHERE name = ?', (name,)).fetchone()):
            conn.execute('INSERT OR REPLACE INTO current_dataset(name, dataset_id) VALUES (?, ?)', (name, dataset_id))
        _log(conn, who, f'dataset:{name}', f'import v{version}: {rows_in} rows in the file, {rows_stored} stored, {sum(dropped.values())} dropped',
             after={'version': version, 'rows_in': rows_in, 'rows_stored': rows_stored, 'dropped': dropped, 'file_sha256': file_sha256})
        if not outer:
            conn.execute('COMMIT')
    except BaseException:
        if not outer:
            conn.execute('ROLLBACK')
        raise
    return {**_dataset(conn, 'id = ?', (dataset_id,)), 'reused': False}


def _set_current(conn, who: str, dataset: dict) -> None:
    """Uploading content an earlier version already holds makes that version current again."""
    before = conn.execute('SELECT dataset_id FROM current_dataset WHERE name = ?', (dataset['name'],)).fetchone()
    if before is None or before[0] != dataset['id']:
        with log_chain.atomic(conn):   # the switch and its line: both or neither
            conn.execute('INSERT OR REPLACE INTO current_dataset(name, dataset_id) VALUES (?, ?)', (dataset['name'], dataset['id']))
            _log(conn, who, f'dataset:{dataset["name"]}', f'v{dataset["version"]} is current again',
                 before={'dataset_id': before[0] if before else None}, after={'dataset_id': dataset['id']})


READ_CHUNK = 5000   # rows handed to Python as one value by dataset_records


def _whole(dataset: dict, purpose: str) -> str:
    from ontology_poc_generator.reader_rows import whole_marker   # reader_rows reads through this module
    return whole_marker(dataset, purpose)


def dataset_records(conn, dataset: dict, mark: str = '', numbered: bool = False, where: tuple[str, list] | None = None) -> list:
    """Every row of one stored dataset version, in the order it was stored, as {column: text or None}.

    The rows come READ_CHUNK at a time as one JSON value each, not one SQLite step per row: the sqlite3 module lets go of the GIL at every step and takes it
    back, and with many requests reading at once those hand-overs, not the reading, took the time (G6.2: 10 threads reading 100,000 rows each, 29 s one
    step per row against 2.4 s). JSON carries text (a NUL in it too) and NULL as they are. A table with a column not declared TEXT, or a cell JSON cannot hold
    (a BLOB, which a TEXT column keeps as it is), is read a step per row, as before. Everything is read in one read transaction. During a request, a slot of
    heavy_work first (need). `numbered`: [(the row's own number, the row)] instead, the number its derived values and every copy know it by (a row's place
    in this list is not its number once the table has a gap). `where`: (an SQL condition, its parameters) a row must meet to be read at all (reader_rows.rows:
    a reader's rule, so no cell of a row kept from them is read, not even to fail on)."""
    heavy_work.need()
    table = _quote(dataset['table_name'])
    read = f'{mark}{table}'   # mark: the comment reader_rows heads a read with (reader_rows.rows, everything), so the probe sees whose read it is
    began = not conn.in_transaction
    if began:
        conn.execute('BEGIN')
    try:
        row = table_row(conn, table)   # rowid, or its other name (sql_names)
        found = conn.execute(f'PRAGMA temp.table_info({table})').fetchall() or conn.execute(f'PRAGMA main.table_info({table})').fetchall()
        names = [c[1] for c in found]
        if names and all((c[2] or '').upper() == 'TEXT' for c in found):
            try:
                return _records_in_chunks(conn, read, row, names, numbered, where)
            except sqlite3.OperationalError as exc:
                if 'BLOB' not in str(exc):
                    raise
        cursor = conn.execute(f'SELECT {row}, * FROM {read}{f" WHERE {where[0]}" if where else ""} ORDER BY {row}', where[1] if where else [])
        names = [c[0] for c in cursor.description][1:]
        return [(r[0], dict(zip(names, r[1:]))) if numbered else dict(zip(names, r[1:])) for r in cursor]
    finally:
        if began:
            conn.execute('COMMIT')


def _records_in_chunks(conn, table: str, row: str, names: list[str], numbered: bool = False, where: tuple[str, list] | None = None) -> list:
    listed = ', '.join(_quote(c) for c in names)
    rule, params = (f'({where[0]})', list(where[1])) if where else ('1', [])
    chunk = f'SELECT json_group_array(json(j)) FROM (SELECT json_array({row}, {listed}) AS j FROM {table} WHERE {rule} {{after}} ORDER BY {row} LIMIT {READ_CHUNK})'
    out = []
    got = json.loads(conn.execute(chunk.format(after=''), params).fetchone()[0])
    while got:
        out.extend(((r[0], dict(zip(names, r[1:]))) if numbered else dict(zip(names, r[1:]))) for r in got)
        if len(got) < READ_CHUNK:
            break
        got = json.loads(conn.execute(chunk.format(after=f'AND {row} > ?'), [*params, got[-1][0]]).fetchone()[0])
    return out


def each_record(conn, dataset: dict, mark: str = ''):
    """dataset_records one row at a time, for a reader that keeps only some or writes each out (a download: object_types.type_objects). During a request, a
    slot of heavy_work first (need), taken now and not at the first row."""
    heavy_work.need()
    cursor = conn.execute(f'SELECT * FROM {mark}{_quote(dataset["table_name"])} ORDER BY {table_row(conn, _quote(dataset["table_name"]))}')   # rowid, or its other name (sql_names)
    names = [c[0] for c in cursor.description]
    return (dict(zip(names, row)) for row in cursor)


def _canonical(value):
    """A key value as it is matched: a number in its plain form (1.0, 1.00 and 1 are one key, as an Excel file and a CSV
    file write the same number differently), anything else as the trimmed text. A code with a leading zero (007) is text, not 7."""
    if value is None:
        return None
    text = str(value).strip()
    if (_INTEGER.fullmatch(text) or _DECIMAL.fullmatch(text)) and not _LEADING_ZERO.match(text):
        negative = text.startswith('-')
        whole, _, fraction = text.lstrip('-').partition('.')   # on the digits as written: a number of any length keeps every digit
        fraction = fraction.rstrip('0')
        if whole == '0' and not fraction:
            return '0'
        return ('-' if negative else '') + whole + ('.' + fraction if fraction else '')
    return text


def _key_of(row: dict, columns: list[str]) -> tuple:
    return tuple(_canonical(row.get(c)) for c in columns)


def rows_with_key(records: list[dict], columns: list[str], key: dict) -> list[dict]:
    """The rows whose key is the one supplied, as every surface resolves a supplied key: each column compared in its plain form (_canonical: 7.0 is 7, 1.5 is
    1.50, the text trimmed; case and inner spaces kept; 007 is not 7). A JSON number is its text (7.0 is '7.0'). More than one row only when the key check
    no longer holds (it compares the same forms)."""
    wanted = tuple(_canonical(None if key.get(c) is None else str(key[c])) for c in columns)
    return [r for r in records if _key_of(r, columns) == wanted]


def keys_made_one(pairs) -> list[dict]:
    """pairs: (a key as it was checked, the same key as it will be stored), one per row. The stored keys, compared as they are resolved (_canonical), that more
    than one distinct checked key becomes: a pipeline's numbers kept to fewer places (1.00000000001 and 1.00000000002 are both 1.0), or 3 and 3.00. Each is
    {'stored': the stored spelling, 'from': [the checked keys it was made from, as text]}, at most KEY_LIST_LIMIT."""
    found: dict[tuple, dict] = {}
    for checked, stored in pairs:
        made = found.setdefault(tuple(_canonical(v) for v in stored), {'stored': stored, 'from': {}})
        made['from'].setdefault(tuple(checked), None)
    return [{'stored': ' + '.join('' if v is None else str(v) for v in m['stored']), 'from': [' + '.join(format(Decimal(repr(v)), 'f') if isinstance(v, float) else str(v) for v in k) for k in m['from']]}
            for m in found.values() if len(m['from']) > 1][:KEY_LIST_LIMIT]


def _shown(key: tuple) -> str:
    return ' + '.join(str(v) for v in key)


def _place(sheet: str | None, rows: list[int], column: str | None = None) -> str:
    """Where in the file, as a refusal names it: ' (sheet "S", row 4, column "C")', in the asker's language; '' when nothing is known."""
    if sheet is None or not rows:
        return ''
    shown = tr('、', ', ').join(str(r) for r in rows[:5]) + (tr(' 等', ' and more') if len(rows) > 5 else '')
    col = tr(f'“{column}”列', f', column "{column}"') if column else ''
    return tr(f'（工作表“{sheet}”第 {shown} 行{col}）', f' (sheet "{sheet}", row{"s" if len(rows) > 1 else ""} {shown}{col})')


def merge_by_key(current: list[dict], incoming: list[dict], key_columns: list[str], places: list[int] | None = None,
                 sheet: str | None = None, blanks_write: bool = False) -> tuple[list[dict], dict]:
    """The rows of a dataset after an update by key, and what the update did: {'changed', 'added', 'unchanged'}.
    A row of the new file whose key is already there replaces the values it carries; a key that is not there is appended after
    the existing rows; a row of the current data that the file does not mention stays, because an update never deletes. Keys are
    matched in their plain form (1.0 is 1). A blank cell in the file leaves the stored value as it is and is not a change
    ('blank_kept' counts the cells that kept a value; 'changed_keys' and 'added_keys' name the first KEY_LIST_LIMIT rows of each); columns the file does not carry keep their values; columns only the file
    carries are added (empty for rows it does not touch).
    Raises ValueError, with the reason in plain Chinese, when a key cannot be matched without guessing; with places (the file's row of each incoming record)
    and the sheet, the refusal names where in the file. blanks_write (a pipeline's update by key: a blank from the source says "unknown now") writes a blank cell too, as
    a change, where an upload leaves the stored cell."""
    row_of = (lambda i: places[i]) if places is not None and len(places) == len(incoming) else (lambda i: None)
    if not key_columns:
        raise ValueError(tr('按主键更新要先选出主键列', 'Updating by key needs the key columns chosen first'))
    here = list(dict.fromkeys(k for r in current for k in r))
    there = list(dict.fromkeys(k for r in incoming for k in r))
    for column in key_columns:
        if column not in there:
            raise ValueError(tr(f'新文件里没有主键列“{column}”，没法按它更新', f'The new file has no key column "{column}", so it cannot update by it'))
        if column not in here:
            raise ValueError(tr(f'现有数据里没有“{column}”这一列，没法按它更新', f'The existing data has no column "{column}", so it cannot update by it'))
    blanks = [(i, next(c for c in key_columns if r.get(c) in (None, ''))) for i, r in enumerate(incoming) if any(r.get(c) in (None, '') for c in key_columns)]
    if blanks:
        first = row_of(blanks[0][0])
        where = _place(sheet, [first], blanks[0][1]) if first is not None else ''
        where = where and tr(f'，第一处在{where[1:-1]}', f'; the first{where}')
        empty = len(blanks)
        raise ValueError(tr(f'新文件里有 {empty} 行的主键是空的{where}，对不上现有的行，请先补上或删掉这些行', f'{empty} rows in the new file have an empty key{where} and cannot be matched to existing rows. Fill them in or remove them first'))
    seen: dict[tuple, int] = {}
    for r in incoming:
        seen[_key_of(r, key_columns)] = seen.get(_key_of(r, key_columns), 0) + 1
    repeated = [k for k, n in seen.items() if n > 1]
    if repeated:
        rows = [row_of(i) for i, r in enumerate(incoming) if _key_of(r, key_columns) == repeated[0]]
        where = _place(sheet, rows) if None not in rows else ''
        raise ValueError(tr(f'新文件里主键“{_shown(repeated[0])}”出现了 {seen[repeated[0]]} 行{where}（共 {len(repeated)} 个主键重复），不知道取哪一行', f'In the new file the key "{_shown(repeated[0])}" appears in {seen[repeated[0]]} rows{where} ({len(repeated)} keys repeat in all), so it is unclear which row to take'))
    where: dict[tuple, list[int]] = {}
    for i, r in enumerate(current):
        where.setdefault(_key_of(r, key_columns), []).append(i)
    clash = [k for k in seen if len(where.get(k, ())) > 1]
    if clash:
        raise ValueError(tr(f'现有数据里主键“{_shown(clash[0])}”有 {len(where[clash[0]])} 行（共 {len(clash)} 个主键），按主键更新会分不清改哪一行', f'In the existing data the key "{_shown(clash[0])}" is in {len(where[clash[0]])} rows ({len(clash)} keys in all), so updating by key could not tell which row to change'))
    columns = here + [c for c in there if c not in here]
    rows = [{c: r.get(c) for c in columns} for r in current]
    changed = added = blank_kept = 0
    changed_keys, added_keys = [], []
    for r in incoming:
        found = where.get(_key_of(r, key_columns))
        merged = {c: r.get(c) for c in columns}
        if found is None:
            rows.append(merged)
            added += 1
            added_keys.append(_shown(tuple(r.get(c) for c in key_columns)))
            continue
        stored = rows[found[0]]
        given = {c: r[c] for c in there if c not in key_columns and (blanks_write or r.get(c) not in (None, ''))}   # a key is what matched: its stored spelling stays
        blank_kept += 0 if blanks_write else sum(1 for c in there if c not in key_columns and r.get(c) in (None, '') and stored.get(c) is not None)
        taken = {**stored, **given}
        if taken != stored:
            rows[found[0]] = taken
            changed += 1
            changed_keys.append(_shown(tuple(stored.get(c) for c in key_columns)))
    return rows, {'changed': changed, 'added': added, 'unchanged': len(seen) - changed - added, 'blank_kept': blank_kept,
                  'changed_keys': changed_keys[:KEY_LIST_LIMIT], 'added_keys': added_keys[:KEY_LIST_LIMIT]}


UPLOAD_MODES = ('update_by_key', 'overwrite')
KEY_LIST_LIMIT = 50   # keys of changed and added rows kept with a version, so its page can say which rows
DELETED = 'deleted'   # the log line of a dataset removed with all its versions
NO_CHANGE = 'no change'   # the log line of an upload that changed nothing and wrote no version (its mode is in the line's detail)


def plan_upload(conn, name: str, records: list[dict], *, mode: str | None = None, key_columns: list[str] | None = None,
                rows_in: int | None = None, dropped: dict | None = None, diff: bool = False, places: list[int] | None = None, sheet: str | None = None,
                blanks_write: bool = False) -> dict:
    """What saving this file under `name` would do, decided without writing: the records the new version holds, its mode and the
    counts. No mode means a new dataset: refused when the name is taken, because which one is meant is the person's to say.
    With diff, a new version of a dataset that exists also says, row by row, what it adds, changes and removes against the current one
    (changes['diff'], version_diff), by the key the upload names or else the key the object types on the dataset declare. places and sheet: where each
    record is in the file, for a refusal to name (merge_by_key).
    Raises ValueError (plain Chinese) for anything that cannot be done without guessing."""
    current = current_dataset(conn, name)
    if mode not in (None, *UPLOAD_MODES):
        raise ValueError(tr('导入方式只有按主键更新（update_by_key）和覆盖（overwrite）两种', 'The import mode can only be update by key (update_by_key) or overwrite (overwrite)'))
    if mode is None:
        if current:
            raise ValueError(tr(f'已经有叫“{name}”的数据集。要更新它，请指定数据集和方式：按主键更新或覆盖；要新建，请换一个名字', f'There is already a dataset named "{name}". To update it, name the dataset and the mode (update by key or overwrite); to create a new one, pick another name'))
        return {'name': name, 'mode': 'new', 'records': records, 'rows_in': rows_in, 'dropped': dropped, 'unchanged': False,
                'changes': {'changed': 0, 'added': len(records), 'unchanged': 0}}
    if current is None:
        raise ValueError(tr(f'没有叫“{name}”的数据集，不能{"按主键更新" if mode == "update_by_key" else "覆盖"}它', f'There is no dataset named "{name}", so it cannot be {"updated by key" if mode == "update_by_key" else "overwritten"}'))
    if mode == 'overwrite':
        changes = {'replaced_rows': current['rows_stored']}
        if diff:
            changes['diff'] = version_diff(dataset_records(conn, current, _whole(current, 'write')), records, key_columns or declared_key(conn, name))
        return {'name': name, 'mode': mode, 'records': records, 'rows_in': rows_in, 'dropped': dropped, 'unchanged': False, 'changes': changes}
    if not isinstance(key_columns, list) or not key_columns or not all(isinstance(c, str) and c for c in key_columns):
        raise ValueError(tr('主键列要写成列名的列表，例如 ["订单号"]', 'The key columns must be a list of column names, for example ["Order ID"]'))
    if len(set(key_columns)) != len(key_columns):
        raise ValueError(tr(f'主键列里有重复的列：{tr("、", ", ").join(c for c in dict.fromkeys(key_columns) if key_columns.count(c) > 1)}', f'The key columns repeat a column: {", ".join(c for c in dict.fromkeys(key_columns) if key_columns.count(c) > 1)}'))
    before = dataset_records(conn, current, _whole(current, 'write'))   # the version this write replaces, every row of it
    stored = [r[0] for r in conn.execute('SELECT name FROM "column" WHERE dataset_id = ? ORDER BY position', (current['id'],))]
    as_stored = stored_names([k for r in records for k in r], stored)   # the file's headers as its upload stored them: oid as oid_2, a case repeat as name_2
    records = [{as_stored[k]: v for k, v in r.items()} for r in records]
    key_columns = [_stored_key(c, as_stored, stored) for c in key_columns]   # a key may be named as the file writes it, or in another form of the same characters (AmbiguousName: two columns read like it)
    merged, counts = merge_by_key(before, records, key_columns, places, sheet, blanks_write)
    file_rows = len(records) + sum((dropped or {}).values())
    return {'name': name, 'mode': mode, 'records': merged, 'rows_in': None, 'dropped': None, 'key_columns': list(key_columns),
            'unchanged': not (counts['changed'] or counts['added']), 'current': current,
            'changes': {**counts, 'file_rows': rows_in if rows_in is not None else file_rows, 'key_columns': list(key_columns),
                        **({'diff': version_diff(before, merged, key_columns)} if diff else {})}}


def _stored_key(column: str, as_stored: dict, stored: list) -> str:
    """The stored column a key column of an update means: as the file writes it, else the file's header or the stored column it reads like (name_text.resolve_name:
    exact, then by key; two that read like it raise AmbiguousName), else renamed as an upload renames it."""
    if column in as_stored:
        return as_stored[column]
    header = resolve_name(column, list(as_stored))
    if header is not None:
        return as_stored[header]
    return resolve_name(column, stored) or stored_names([column], stored)[column]


def declared_key(conn, name: str) -> list[str] | None:
    """The key the object types reading this dataset declare, when they declare one and agree on it; None otherwise."""
    keys = {tuple(json.loads(content).get('key') or ()) for (content,) in conn.execute(
        "SELECT s.content_json FROM element_dep d JOIN element_state s ON s.element_id = d.element_id WHERE d.depends_on = ? AND d.element_id LIKE 'objtype:%'",
        (f'dataset:{name}',)) if content}
    keys.discard(())
    return list(next(iter(keys))) if len(keys) == 1 else None


def version_diff(before: list[dict], after: list[dict], key_columns: list[str] | None = None) -> dict:
    """What a new version adds, changes and removes against the one before it, row by row. By key ('by': 'key') when key columns are given, both versions
    have them and every row of each has a filled key that no other row of it shares (keys compared in their plain form, as an update matches them): a key only
    in the new version is added, one only in the old is removed, one in both is changed when any value differs. Otherwise by content ('by': 'content', and
    'why' when a key was given but could not be used): a row is unchanged when the other version holds the same row, and otherwise added or removed; a change
    cannot be told from a removal and an addition without a key, so 'changed' is 0. Values are compared as stored (text), a missing column as empty. The first
    KEY_LIST_LIMIT of each are named: 'added_keys', 'removed_keys', 'changed_rows' ({'key', 'columns'}) by key; 'added_rows' and 'removed_rows' (row numbers in
    the new and the old version, 1 the first) by content."""
    columns = list(dict.fromkeys([*(k for r in before for k in r), *(k for r in after for k in r)]))
    values = lambda r: tuple(r.get(c) for c in columns)
    why = None
    if key_columns:
        have = lambda rows: rows and all(c in rows[0] for c in key_columns)
        if not (have(before) and have(after)):
            why = 'key_missing'
        else:
            sides = []
            for rows in (before, after):
                by = {}
                for r in rows:
                    key = _key_of(r, key_columns)
                    if any(v in (None, '') for v in key) or key in by:
                        why = 'key_empty' if any(v in (None, '') for v in key) else 'key_not_unique'
                        break
                    by[key] = r
                sides.append(by)
            if why is None:
                old, new = sides
                added = [k for k in new if k not in old]
                removed = [k for k in old if k not in new]
                changed = [{'key': _shown(tuple(old[k].get(c) for c in key_columns)), 'columns': [c for c in columns if old[k].get(c) != new[k].get(c)]}
                           for k in new if k in old and values(old[k]) != values(new[k])]
                return {'by': 'key', 'key_columns': list(key_columns), 'added': len(added), 'changed': len(changed), 'removed': len(removed),
                        'unchanged': sum(1 for k in new if k in old) - len(changed),
                        'added_keys': [_shown(tuple(new[k].get(c) for c in key_columns)) for k in added[:KEY_LIST_LIMIT]],
                        'removed_keys': [_shown(tuple(old[k].get(c) for c in key_columns)) for k in removed[:KEY_LIST_LIMIT]],
                        'changed_rows': changed[:KEY_LIST_LIMIT]}
    old, new = Counter(map(values, before)), Counter(map(values, after))
    left, gained = Counter(old), Counter(new)
    added_rows, removed_rows = [], []
    for i, r in enumerate(after, 1):
        if left[values(r)] > 0:
            left[values(r)] -= 1
        else:
            added_rows.append(i)
    for i, r in enumerate(before, 1):
        if gained[values(r)] > 0:
            gained[values(r)] -= 1
        else:
            removed_rows.append(i)
    return {'by': 'content', **({'why': why, 'key_columns': list(key_columns)} if why else {}), 'added': len(added_rows), 'changed': 0,
            'removed': len(removed_rows), 'unchanged': sum((old & new).values()),
            'added_rows': added_rows[:KEY_LIST_LIMIT], 'removed_rows': removed_rows[:KEY_LIST_LIMIT]}


def apply_upload(conn, plan: dict, who: str, origin: str = 'upload') -> dict:
    """Write what plan_upload decided as the next version of the dataset, recording who and the counts with it. An update that
    changes and adds nothing, and an overwrite with what the current version already holds, write nothing: {'created': False} and a
    line in the log. Content an older version holds is written as a new version of its own, and says which it equals
    (changes['same_as']): a person's upload never moves the current version quietly. Otherwise {'created': True, 'dataset': the
    version, 'key_check': ...} where key_check is the key check of an update's key columns on the rows now stored."""
    name, records = plan['name'], plan['records']
    sha = records_sha256(records)
    twin = None if plan['mode'] == 'new' else _dataset(conn, 'name = ? AND file_sha256 = ? ORDER BY version DESC LIMIT 1', (name, sha))
    current = current_dataset(conn, name) if plan['mode'] != 'new' else None
    if plan['unchanged'] or (plan['mode'] == 'overwrite' and twin and twin['id'] == current['id']):
        _log(conn, who, f'dataset:{name}', NO_CHANGE, after={**plan['changes'], 'mode': plan['mode']})   # the only trace of an upload that wrote no version
        return {'created': False, 'dataset': current, 'mode': plan['mode'], 'changes': plan['changes'], 'reused': False}
    changes = {**plan['changes'], **({'same_as': twin['version']} if twin else {})}
    dataset = import_records(conn, name, records, origin, sha, who, plan['rows_in'], plan['dropped'], mode=plan['mode'], changes=changes, reuse=False)
    key_check = check_key(conn, dataset['id'], plan['key_columns'], purpose='write') if plan.get('key_columns') else None
    return {'created': True, 'dataset': dataset, 'mode': plan['mode'], 'changes': changes, 'reused': False, 'key_check': key_check}


def _key_context(conn, dataset_id: int, columns: list[str]):
    dataset = _dataset(conn, 'id = ?', (dataset_id,))
    if dataset is None:
        raise ValueError(f'no dataset {dataset_id}')
    known = {r[0] for r in conn.execute('SELECT name FROM "column" WHERE dataset_id = ?', (dataset_id,))}
    if not columns or not set(columns) <= known:
        raise ValueError(f'{dataset["name"]}: unknown key columns {sorted(set(columns) - known) or columns}')
    cols = ', '.join(_quote(c) for c in columns)
    filled = ' AND '.join(f"({_quote(c)} IS NOT NULL AND {_quote(c)} <> '')" for c in columns)
    return dataset, cols, filled, _quote(dataset['table_name'])


def record_result(conn, element_id, dataset_id, check_type, query, rows_checked, violations, null_key_rows, samples, status) -> int:
    """One row of check_result, tied to the dataset version it looked at: what was run, over how many rows, what it found."""
    return conn.execute('INSERT INTO check_result(element_id, check_type, query, rows_checked, violations, samples_json, status, checked_at, dataset_id, null_key_rows)'
                        ' VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                        (element_id, check_type, query, rows_checked, violations, json.dumps(samples, ensure_ascii=False), status, _now(),
                         dataset_id, null_key_rows)).lastrowid


def _record_check(conn, dataset, columns, check_type, query, rows_checked, violations, null_key_rows, samples, status) -> dict:
    element_id = f'key:{dataset["name"]}({",".join(columns)})'
    check_id = record_result(conn, element_id, dataset['id'], check_type, query, rows_checked, violations, null_key_rows, samples, status)
    return {'id': check_id, 'element_id': element_id, 'check_type': check_type, 'dataset': dataset['name'],
            'dataset_id': dataset['id'], 'columns': list(columns), 'query': query, 'rows_checked': rows_checked,
            'violations': violations, 'null_key_rows': null_key_rows, 'samples': samples, 'status': status}


KEY_FORM = 'key_form'   # the SQL function a key check groups by: _canonical, registered on the connection that runs it (key_form)


def key_form(conn) -> str:
    """Register KEY_FORM on this connection (again is harmless) and return its name, for SQL that compares keys as every surface resolves them."""
    conn.create_function(KEY_FORM, 1, _canonical, deterministic=True)
    return KEY_FORM


def _repeated_keys(conn, query: str, table: str, columns: list[str], limit: int | None = None, named: str | None = None) -> list[dict]:
    """The rows of a key check's query: {'key': [the key in the form it is compared in], 'rows': n} and, when the rows spell it differently (3 and 3.00),
    'spellings': [each spelling, as stored, in the order of the rows]."""
    out = []
    where = ' AND '.join(f'{KEY_FORM}({_quote(c)}) IS ?' for c in columns)
    for row in conn.execute(query + (f' LIMIT {int(limit)}' if limit else '')):
        key = [None if v is None else str(v) for v in row[:-1]]
        spelled = list(dict.fromkeys(' + '.join('' if v is None else str(v) for v in r) for r in conn.execute(
            f'SELECT {", ".join(_quote(c) for c in columns)} FROM {table} WHERE {where} ORDER BY {table_row(conn, named or table)}', key)))   # named: the table without a marker
        out.append({'key': key, 'rows': row[-1], **({'spellings': spelled} if len(spelled) > 1 else {})})
    return out


def check_key(conn, dataset_id: int, columns: list[str], record: bool = True, purpose: str | None = None) -> dict:
    """Is this column set unique and filled across every stored row? Keys are compared as they are resolved (KEY_FORM, _canonical): 3 and 3.00 are one key, so
    a column holding both fails, as an action asked for one of them could land on the other. Records the query, the rows looked at, the extra rows beyond the
    first per key, up to five duplicated keys (with their spellings when the rows differ), and the rows with an empty key column. Either failure fails, and so
    does a version with no rows: a check that looked at nothing has not passed. 'repeated': the first 20 repeated keys ({'key', 'rows', 'spellings'?}), and
    'repeated_values' how many keys repeat. `record=False`: the same check read only (a page asking whether a type can be confirmed now), kept nowhere, with
    no id. `purpose`: the reader_rows purpose of reading every row ('integrity': a type's standing; 'write': the version a write makes), marked on the read."""
    dataset, cols, filled, table = _key_context(conn, dataset_id, columns)
    read = table   # the table as the statements read it: with reader_rows' marker when every row is read for a purpose (the query kept is without it)
    if purpose is not None:
        from ontology_poc_generator.reader_rows import whole_marker   # reader_rows reads through this module
        read = f'{table} {whole_marker(dataset, purpose)}'
    forms = ', '.join(f'{key_form(conn)}({_quote(c)})' for c in columns)
    query = (f'SELECT {forms}, COUNT(*) AS n FROM {table} WHERE {filled} GROUP BY {forms} HAVING COUNT(*) > 1 '
             'ORDER BY n DESC, ' + forms)
    marked = f'SELECT {forms}, COUNT(*) AS n FROM {read} WHERE {filled} GROUP BY {forms} HAVING COUNT(*) > 1 ORDER BY n DESC, ' + forms
    rows_checked = conn.execute(f'SELECT COUNT(*) FROM {read}').fetchone()[0]
    null_key_rows = conn.execute(f'SELECT COUNT(*) FROM {read} WHERE NOT ({filled})').fetchone()[0]
    violations, repeated_values = conn.execute(f'SELECT COALESCE(SUM(n - 1), 0), COUNT(*) FROM ({marked})').fetchone()
    repeated = _repeated_keys(conn, marked, read, columns, 20, table) if violations else []
    samples = [{'key': dict(zip(columns, g['key'])), 'count': g['rows'], **({'spellings': g['spellings']} if 'spellings' in g else {})} for g in repeated[:SAMPLE_LIMIT]]
    status = 'failed' if violations or null_key_rows or not rows_checked else 'passed'
    found = {'repeated': repeated, 'repeated_values': repeated_values}
    if not record:
        return {'id': None, 'element_id': f'key:{dataset["name"]}({",".join(columns)})', 'check_type': 'key_unique', 'dataset': dataset['name'], 'dataset_id': dataset['id'], 'columns': list(columns),
                'query': query, 'rows_checked': rows_checked, 'violations': violations, 'null_key_rows': null_key_rows, 'samples': samples, 'status': status, **found}
    return {**_record_check(conn, dataset, columns, 'key_unique', query, rows_checked, violations, null_key_rows, samples, status), **found}


def check_distinct(conn, dataset_id: int, columns: list[str]) -> dict:
    """For a column that names objects another table describes (the engineer on a ticket): repeats are expected, so
    count the distinct filled values instead. Empty cells are counted, not failed: a ticket may have no engineer yet."""
    dataset, cols, filled, table = _key_context(conn, dataset_id, columns)
    query = f'SELECT COUNT(*) FROM (SELECT DISTINCT {cols} FROM {table} WHERE {filled})'
    rows_checked = conn.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0]
    null_key_rows = conn.execute(f'SELECT COUNT(*) FROM {table} WHERE NOT ({filled})').fetchone()[0]
    distinct = conn.execute(query).fetchone()[0]
    return {**_record_check(conn, dataset, columns, 'key_distinct', query, rows_checked, 0, null_key_rows, [],
                            'passed' if distinct else 'failed'), 'distinct': distinct}


def describes_rows(ontology: dict):
    """(object type, source) -> does each row of that table describe an object of that type? Read from the draft's
    structure, not from names: a population is a reference (a column naming objects the table does not describe, like
    the engineer on a ticket) when the type takes no attributes from that table while another type does."""
    described = {(t['key'], a.get('source')) for t in normalize_proposal(ontology)['object_types'] for a in t['attributes']}
    tables_described = {source for _, source in described}
    return lambda type_key, source: (type_key, source) in described or source not in tables_described


def _key_populations(ontology: dict) -> list[tuple[str, str, tuple[str, ...], bool]]:
    """(object type, source, identity columns, describes_rows) for each population whose identity is one plain column
    set per row; populations that split a list, build a hierarchy, filter rows or read list elements are not row keys."""
    own = describes_rows(ontology)
    found = []
    for t in normalize_proposal(ontology)['object_types']:
        for pop in t['populated_from']:
            paths = tuple(pop['identity'][k] for k in sorted(pop['identity']))
            if pop['transform'] == 'none' and not pop.get('where') and not any('[].' in path for path in paths):
                found.append((t['key'], pop['source'], paths, own(t['key'], pop['source'])))
    return found


def check_bundle(conn, ontology: dict, bundle: dict, origin: str, relations: bool = True, who: str = 'system') -> dict:
    """Import every source table of a bundle, then check each object type's identity columns as a key (or, for a
    reference column, as a list of values). 'tables': one entry per table with the rows in the file, rows stored and
    rows dropped; a table that cannot be stored says why and the others go on. 'keys': one entry per checked
    population; a failed check is reported as failed and nothing is fixed. 'relations': each relation checked against the stored
    tables (relation_checks); `relations=False` leaves them out. `who` signs the dataset versions it writes: the person who started the build."""
    tables, datasets = [], {}
    for name, s in bundle['sources'].items():
        read = s.get('rows_read')
        dropped = s.get('dropped_rows')
        try:
            d = import_records(conn, name, s['records'], origin, records_sha256(s['records']), who, rows_in=read, dropped=dropped, keeps_current=True)
        except RowCountMismatch as exc:
            tables.append({'dataset': name, 'status': 'error', 'error': str(exc), 'rows_in': read if read is not None else len(s['records']),
                           'rows_stored': None, 'dropped': dropped or {}})
            continue
        datasets[name] = d
        tables.append({'dataset': name, 'dataset_id': d['id'], 'version': d['version'], 'status': 'ok', 'rows_in': d['rows_in'],
                       'rows_stored': d['rows_stored'], 'dropped': json.loads(d['dropped_json'] or '{}')})
    runs, keys = {}, []
    for type_key, source, columns, describes_rows in _key_populations(ontology):
        d = datasets.get(source)
        known = {r[0] for r in conn.execute('SELECT name FROM "column" WHERE dataset_id = ?', (d['id'],))} if d else set()
        if d is None or not set(columns) <= known:
            continue   # a table that was not stored or a column the draft invented: the model checks name that
        check = check_key if describes_rows else check_distinct
        if (source, columns, check) not in runs:
            runs[(source, columns, check)] = check(conn, d['id'], list(columns))
        r = runs[(source, columns, check)]
        keys.append({'object_type': type_key, 'dataset': source, 'dataset_id': d['id'], 'version': d['version'],
                     'key_columns': list(columns), 'check_type': r['check_type'], 'status': r['status'],
                     'violations': r['violations'], 'null_key_rows': r['null_key_rows'], 'rows_checked': r['rows_checked'],
                     'samples': r['samples'], 'check_id': r['id'], **({'distinct': r['distinct']} if 'distinct' in r else {})})
    if not relations:
        return {'tables': tables, 'keys': keys}
    from ontology_poc_generator.relation_checks import check_relations   # it reads the helpers of this module
    return {'tables': tables, 'keys': keys, 'relations': check_relations(conn, ontology, datasets)}


def key_errors(proposal: dict, bundle: dict) -> list[dict]:
    """The failed key checks of a draft as errors the modeller can be sent back with, so it can pick a better key.
    Run on a throwaway in-memory workspace: nothing is saved."""
    conn = open_workspace(':memory:')
    try:
        with heavy_work.for_the_read():   # the build's extra runs ask the model meanwhile: the read's slot is not held past it
            keys = check_bundle(conn, proposal, bundle, 'draft', relations=False)['keys']
    except (sqlite3.Error, ValueError):   # the same checks run again with the saved run, which shows the failure to the person
        return []
    finally:
        conn.close()
    errors = []
    for k in (k for k in keys if k['check_type'] == 'key_unique' and k['status'] == 'failed'):
        where = f'{k["dataset"]} ({", ".join(k["key_columns"])})'
        if k['violations']:
            sample = k['samples'][0]
            errors.append({'code': 'key_not_unique', 'message': f'key not unique in {where}: {k["violations"]} repeated, e.g. '
                           f'{" + ".join(sample["key"].values())} ({sample["count"]} rows). If one row per {k["object_type"]} is expected '
                           '(master data), a repeat is a data problem: keep this key, the repeat is reported to the client. Change the key '
                           'only if the table legitimately holds several rows per object (versions, snapshots, months), and then use a time or version column'})
        if k['null_key_rows']:
            errors.append({'code': 'key_empty', 'message': f'key empty in {where}: {k["null_key_rows"]} rows have no value'})
    return errors
