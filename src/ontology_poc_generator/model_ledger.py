"""The record of every model call (build 1): one row per call in the workspace file, written by the one door (agent_harness.ask_model) through the service's
gateway (agent_harness.LoggedGateway), and nowhere else.

A row holds who asked (a person, a token, a schedule's maker, a question-suite run, the local admin), which place of the product asked (the agent's name), which
job it was part of, the model and prompt version, how much came back (tokens, the cost at the operator's prices), how it ended (an outcome and a short code) and
which COLUMN NAMES went out, as a set kept once in model_sent. It never holds a prompt, a reply, a row, a value, an example or the provider's own error text: a
provider's 400 can echo the prompt. The columns are taken from the request that was built, not only from what the call site says it sent (names_in): a name
in the request that the site did not declare is recorded all the same, and the row says so (kind `undeclared`).

The tables are step 2 of schema_version. Append-only is in the file, as triggers (rule 3 of schema_version): no UPDATE, and no DELETE of a row that is not older than the
floor (35 days) -- no setting, flag or switch can turn that off, so a doctored or restored file cannot either. The only way a row leaves is `prune`, which writes
a chained line with what it removed.

The door asks `reserve` before the call and `settle` after it (through the gateway, by getattr, so a plain fake gateway in a test is not touched). `reserve` is one
write transaction: it sweeps holds older than HOLD_MINUTES, reads the off switch, the month's cap and the share of it one actor may use from the file, and either refuses
(the call is not made: a `blocked` result, never an exception) or writes a hold for the call's estimate; `settle` is one more, which deletes the hold and writes the row.
Whatever cannot be written refuses the call (fail closed). The month's use is what settled plus what is held, so calls in flight on other threads count."""
from __future__ import annotations

import contextlib
import hashlib
import json
import re
import sqlite3
import sys
import threading
import unicodedata
import uuid
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from ontology_poc_generator import model_ledger
from ontology_poc_generator import actor, log_chain
from ontology_poc_generator.lang import tr

OFF_SETTING, CAP_SETTING, SHARE_SETTING = 'model_off', 'model_cap_tokens', 'model_share_pct'   # rows of `setting`: read from the file on every call
MAX_CAP = 10 ** 12   # a cap past this is not one
DEFAULT_SHARE = 20   # percent of the month's cap one actor may use, until an admin says otherwise
HOLD_MINUTES = 15   # a hold older than this belongs to a call that never came back, and is swept
FLOOD_SECONDS = 60   # one row a minute for the blocked calls of one actor
FLOOR_DAYS = 35   # a row younger than this is never deleted, by anyone (the trigger)
DEFAULT_KEEP_DAYS = 365
MAX_NAME = 120   # characters of a column name or a label that are kept
KINDS = ('names', 'categories', 'rows', 'passages', 'turns', 'examples', 'images', 'stored_values', 'literals', 'undeclared')   # what a request holds besides names; fixed, never text from outside
ACTOR_KINDS = ('person', 'token', 'schedule', 'run', 'local', 'unknown')
OUTCOMES = ('ok', 'request', 'not_json', 'blocked_off', 'blocked_cap', 'blocked_actor')
_Z = '%Y-%m-%dT%H:%M:%SZ'
_USED = ("CASE WHEN outcome IN ('request', 'blocked_off', 'blocked_cap', 'blocked_actor') THEN COALESCE(tokens_in, 0) + COALESCE(tokens_out, 0) "
         "ELSE COALESCE(tokens_in + tokens_out, tokens_est, 0) END")   # a failed request or a refusal counts what the provider said and nothing more; a reply with no usage counts its estimate
_FLOOR = f"strftime('{_Z}', 'now', '-{FLOOR_DAYS} days')"
_TIME_GLOB = '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9]Z'
_NEAR = f"(NEW.at < strftime('{_Z}', 'now', '-1 day') OR NEW.at > strftime('{_Z}', 'now', '+1 day'))"   # a row is written when its call is made: never back-dated, never from the future

SCHEMA_STATEMENTS = (
    'CREATE TABLE IF NOT EXISTS model_sent (id INTEGER PRIMARY KEY AUTOINCREMENT, hash TEXT NOT NULL UNIQUE, json TEXT NOT NULL)',
    'CREATE TABLE IF NOT EXISTS model_call ('
    f'id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL CHECK (at GLOB {_TIME_GLOB!r}), month TEXT NOT NULL, '
    f"actor_kind TEXT NOT NULL CHECK (actor_kind IN ({', '.join(repr(k) for k in ACTOR_KINDS)})), "
    'user_id INTEGER, token_id INTEGER, actor_label TEXT, surface TEXT NOT NULL, job_kind TEXT, job_id TEXT, model TEXT, prompt_version TEXT, '
    'sent_id INTEGER REFERENCES model_sent(id), kinds_json TEXT NOT NULL DEFAULT \'[]\', tokens_in INTEGER, tokens_out INTEGER, tokens_est INTEGER, '
    'cost REAL, price_in REAL, price_out REAL, '
    f"outcome TEXT NOT NULL CHECK (outcome IN ({', '.join(repr(k) for k in OUTCOMES)})), error_code TEXT, ms INTEGER)",
    'CREATE INDEX IF NOT EXISTS model_call_month ON model_call(month, user_id)',
    'CREATE INDEX IF NOT EXISTS model_call_job ON model_call(job_id)',
    'CREATE INDEX IF NOT EXISTS model_call_at ON model_call(at)',
    f'CREATE TABLE IF NOT EXISTS model_call_answer (job_id TEXT PRIMARY KEY, answer_id INTEGER NOT NULL, at TEXT NOT NULL CHECK (at GLOB {_TIME_GLOB!r}))',
    'CREATE TABLE IF NOT EXISTS model_hold (id INTEGER PRIMARY KEY AUTOINCREMENT, month TEXT NOT NULL, tokens INTEGER NOT NULL, at TEXT NOT NULL, user_id INTEGER)',   # the cap's reservations: a call's estimate, until it settles
    "CREATE TRIGGER IF NOT EXISTS model_call_no_update BEFORE UPDATE ON model_call BEGIN SELECT RAISE(ABORT, 'model_call is append-only'); END",
    f"CREATE TRIGGER IF NOT EXISTS model_call_no_delete BEFORE DELETE ON model_call WHEN OLD.at >= {_FLOOR} BEGIN SELECT RAISE(ABORT, 'model_call rows younger than {FLOOR_DAYS} days stay'); END",
    f"CREATE TRIGGER IF NOT EXISTS model_call_at_near_now BEFORE INSERT ON model_call WHEN {_NEAR} BEGIN SELECT RAISE(ABORT, 'a row is written when its call is made'); END",
    "CREATE TRIGGER IF NOT EXISTS model_call_new_id BEFORE INSERT ON model_call WHEN NEW.id IS NOT NULL AND EXISTS (SELECT 1 FROM model_call WHERE id = NEW.id) "
    "BEGIN SELECT RAISE(ABORT, 'model_call rows are never replaced'); END",
    "CREATE TRIGGER IF NOT EXISTS model_sent_new_row BEFORE INSERT ON model_sent WHEN (NEW.id IS NOT NULL AND EXISTS (SELECT 1 FROM model_sent WHERE id = NEW.id)) "
    "OR EXISTS (SELECT 1 FROM model_sent WHERE hash = NEW.hash) BEGIN SELECT RAISE(ABORT, 'model_sent rows are never replaced'); END",
    f"CREATE TRIGGER IF NOT EXISTS model_call_answer_new_row BEFORE INSERT ON model_call_answer WHEN EXISTS (SELECT 1 FROM model_call_answer WHERE job_id = NEW.job_id) OR {_NEAR} "
    "BEGIN SELECT RAISE(ABORT, 'a link is written once, when its answer is saved'); END",
    "CREATE TRIGGER IF NOT EXISTS model_sent_no_update BEFORE UPDATE ON model_sent BEGIN SELECT RAISE(ABORT, 'model_sent is append-only'); END",
    "CREATE TRIGGER IF NOT EXISTS model_sent_no_delete BEFORE DELETE ON model_sent WHEN EXISTS (SELECT 1 FROM model_call WHERE sent_id = OLD.id) "
    "BEGIN SELECT RAISE(ABORT, 'a set a call used stays'); END",
    "CREATE TRIGGER IF NOT EXISTS model_call_answer_no_update BEFORE UPDATE ON model_call_answer BEGIN SELECT RAISE(ABORT, 'model_call_answer is append-only'); END",
    f"CREATE TRIGGER IF NOT EXISTS model_call_answer_no_delete BEFORE DELETE ON model_call_answer WHEN OLD.at >= {_FLOOR} BEGIN SELECT RAISE(ABORT, 'model_call_answer rows younger than {FLOOR_DAYS} days stay'); END",
)
SCHEMA = ';\n'.join(SCHEMA_STATEMENTS) + ';\n'   # for a new file (workspace_store.SCHEMA); step 2 runs the statements one by one inside the upgrade's transaction


def step_two(conn) -> None:
    """Step 2 of schema_version: the record's tables and triggers. Safe to run on a file that already has them."""
    for statement in SCHEMA_STATEMENTS:
        conn.execute(statement)


# --- names ------------------------------------------------------------------------------------------------------------------------------------------------

_DROPPED = frozenset({'Cf', 'Cc', 'Cs', 'Co', 'Cn', 'Zl', 'Zp'})   # format (U+202E, U+2066, U+200B ...), control, surrogate, private, unassigned, line and paragraph separators


def clean_name(text) -> str:
    """A name as it may be stored: no format or control characters (a right-to-left override in a column name would turn an export upside down), at most MAX_NAME characters."""
    return ''.join(c for c in str(text) if unicodedata.category(c) not in _DROPPED)[:MAX_NAME]


_NAMED = frozenset({'columns', 'fields', 'facts', 'inputs', 'attributes', 'headers'})   # a request's keys whose entries are column names (a list of names, or of objects that carry one) or are named by them
_ENTRY_KEYS = ('name', 'path', 'column')   # the key of an entry of such a list that holds the name
_DESCEND = frozenset({'ontology', 'object_types', 'sources', 'datasets', 'types', 'selected'})   # keys whose value is more structure of the request: tables, types, datasets


def names_in(request) -> set[str]:
    """The column names a built request actually holds. Only the known shapes are read, by their place: the entries of `columns`, `fields`, `facts`, `inputs`, `attributes` and
    `headers` (a list of names, a list of objects with name, path or column, or an object keyed by name: its KEYS), reached through `ontology`, `object_types`, `sources`,
    `datasets`, `types` and `selected`. What is inside an entry (values seen, examples, a row's cells under `inputs`, any key called path or column there) is never read: a column may be
    called path, and what its cells hold is a value."""
    found: set[str] = set()

    def add(text) -> None:
        if isinstance(text, str):
            name = clean_name(text)
            if name:
                found.add(name)

    def named(value) -> None:
        if isinstance(value, dict):
            for key in value:
                add(key)
        elif isinstance(value, list):
            for item in value:
                if isinstance(item, str):
                    add(item)
                elif isinstance(item, dict):
                    add(next((item[k] for k in _ENTRY_KEYS if isinstance(item.get(k), str)), None))

    def walk(node, depth: int) -> None:
        if depth > 12:
            return
        if isinstance(node, list):
            for item in node:
                walk(item, depth + 1)
        elif isinstance(node, dict):
            for key, value in node.items():
                if key in _NAMED:
                    named(value)
                elif key in _DESCEND:
                    if key == 'sources' and isinstance(value, dict):
                        for table in value.values():
                            walk(table, depth + 1)
                    else:
                        walk(value, depth + 1)

    walk(request, 0)
    return found


_QUERY_KEYS = frozenset({'query', 'written', 'query_text'})


def kinds_in(request) -> set[str]:
    """What kind of content a built request carries, found by walking all of it for flags only (no text is kept): `closest` (the stored values nearest to one a step looked for) is
    stored_values; `values`, `values_seen` or `meanings` is categories; `rows`, or the cells under `inputs`, is rows; a quote inside a query string (a value the person wrote into a
    query) is literals; `earlier` or `turns` is turns."""
    found: set[str] = set()
    stack = [(request, 0)]
    while stack:
        node, depth = stack.pop()
        if depth > 40:
            continue
        if isinstance(node, dict):
            for key, value in node.items():
                if key == 'closest' and value:
                    found.add('stored_values')
                elif key in ('values', 'values_seen', 'meanings') and value:
                    found.add('categories')
                elif (key == 'rows' or key == 'inputs') and value:
                    found.add('rows')
                elif key in ('earlier', 'turns') and value:
                    found.add('turns')
                elif key in _QUERY_KEYS and isinstance(value, str) and "'" in value:
                    found.add('literals')
                if isinstance(value, (dict, list)):
                    stack.append((value, depth + 1))
        elif isinstance(node, list):
            stack.extend((item, depth + 1) for item in node if isinstance(item, (dict, list)))
    return found


@dataclass(frozen=True)
class Sent:
    """What a call site says it sends: `datasets` ((dataset id or None, column names) ...) and `kinds`, what else goes besides names (KINDS). Only text names and whole
    numbers are accepted; the record is made from the request itself as well (names_in)."""
    datasets: tuple = ()
    kinds: tuple = ()

    @staticmethod
    def of(*groups, kinds=()) -> 'Sent':
        made = []
        for dataset_id, names in groups:
            if dataset_id is not None and (isinstance(dataset_id, bool) or not isinstance(dataset_id, int)):
                raise ValueError('a dataset id is a whole number or None')
            made.append((dataset_id, tuple(n for n in (clean_name(x) for x in names if isinstance(x, str)) if n)))
        unknown = [k for k in kinds if k not in KINDS]
        if unknown:
            raise ValueError(f'unknown kinds of what is sent: {unknown}')
        return Sent(tuple(made), tuple(kinds))


    def plus(self, *kinds) -> 'Sent':
        return Sent.of(*self.datasets, kinds=(*self.kinds, *(k for k in kinds if k not in self.kinds)))


NONE = Sent()   # a site that sends no column name says so
PASSAGES = Sent(kinds=('passages',))   # text read from a document, and nothing named as a column


def from_catalog(catalog: dict | None, types: dict | None = None, kinds: tuple = ('names', 'categories')) -> Sent:
    """The Sent of a catalog the model reads (object_types[].attributes[].path), with each object type's dataset id when `types` ({key: {'dataset': {'id'}}}) says it."""
    groups = []
    for entry in (catalog or {}).get('object_types') or []:
        dataset = ((types or {}).get(entry.get('key')) or {}).get('dataset') or {}
        groups.append((dataset.get('id') if isinstance(dataset.get('id'), int) else None, [a.get('path') for a in entry.get('attributes') or [] if isinstance(a, dict)]))
    return Sent.of(*groups, kinds=kinds)


def canonical(sent: Sent | None, derived: set[str], seen_kinds: set[str] = frozenset()) -> tuple[str | None, list[str]]:
    """(the set as stored, the kinds): the declared sets, then the names the request holds that were not declared (dataset null, kind `undeclared`). None when no name went out."""
    sent = sent or NONE
    groups: dict = {}
    for dataset_id, names in sent.datasets:
        groups.setdefault(dataset_id, set()).update(names)
    extra = derived - set().union(*groups.values()) if groups else set(derived)
    kinds = set(sent.kinds) | set(seen_kinds)
    if extra:
        groups.setdefault(None, set()).update(extra)
        kinds.add('undeclared')
    listed = [{'dataset': d, 'columns': sorted(groups[d])} for d in sorted(groups, key=lambda d: (d is None, d or 0)) if groups[d]]
    return (json.dumps(listed, ensure_ascii=False, separators=(',', ':')) if listed else None), sorted(kinds)


# --- who and which job ------------------------------------------------------------------------------------------------------------------------------------

_NOBODY = object()
_ACTING: ContextVar[dict | None] = ContextVar('model_acting', default=None)


@contextlib.contextmanager
def acting(kind: str | None = None, job_kind: str | None = None, job_id=None, user=_NOBODY):
    """For the code in the block, in this thread and the ones it starts with lang.carry: `kind` ('schedule' or 'run') says the work is not a live request, `user` is the account
    it runs as (a schedule's maker, the person who started a run), and a job is named. Anything left out stays as the surrounding block had it."""
    current = dict(_ACTING.get() or {})
    if kind is not None:
        current['kind'] = kind
    if job_kind is not None:
        current['job_kind'], current['job_id'] = job_kind, None if job_id is None else str(job_id)
    if user is not _NOBODY:
        current['user'] = user
    token = _ACTING.set(current)
    try:
        yield current
    finally:
        _ACTING.reset(token)


def current_job() -> tuple[str | None, str | None]:
    found = _ACTING.get() or {}
    return found.get('job_kind'), found.get('job_id')


@contextlib.contextmanager
def job(kind: str):
    """The job of the work in the block: a new one (kind, a fresh id) unless the caller already named one (a run's asks belong to the run). Yields (id, whether it was made here)."""
    existing = current_job()
    if existing[1] is not None:
        yield existing[1], False
        return
    made = uuid.uuid4().hex
    with acting(job_kind=kind, job_id=made):
        yield made, True


@dataclass(frozen=True)
class Who:
    kind: str
    user_id: int | None
    token_id: int | None
    label: str | None


def who_is(sign_in: bool) -> Who | None:
    """The actor of the call being made, or None when sign-in is on and nobody is known (the call is then refused). A request's person or token; the maker of a schedule and the
    person who started a run, from acting(); the local admin when the service runs with no sign-in."""
    found = _ACTING.get() or {}
    kind = found.get('kind')
    user = found['user'] if 'user' in found else actor.current_actor()
    if kind in ('schedule', 'run'):
        if user is None and sign_in:
            return None
        return Who(kind, (user or {}).get('id'), None, clean_name((user or {}).get('display_name') or 'local') or None)
    if user is None:
        return None if sign_in else Who('local', None, None, 'local')
    token = user.get('token_id')
    return Who('token' if token is not None else 'person', user.get('id'), token, clean_name(user.get('display_name') or user.get('username') or '') or None)


# --- one call ---------------------------------------------------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Refusal:
    message: str
    status: int
    code: str
    outcome: str | None   # the outcome of the row that says it, or None when no row can be written


@dataclass(frozen=True)
class Ticket:
    who: Who | None
    job_kind: str | None
    job_id: str | None
    estimate: int
    refusal: Refusal | None = None
    hold: int | None = None   # the row of model_hold that reserves this call's estimate; settle deletes it


def error_code(failure: str | None, message: str = '') -> str | None:
    """A short code for how a call failed, never the provider's words: http_<status>, timeout, not_json or request_failed."""
    if failure is None:
        return None
    if failure == 'not_json':
        return 'not_json'
    found = re.search(r'HTTP Error (\d{3})', message or '')
    if found:
        return f'http_{found.group(1)}'
    if 'timed out' in (message or ''):
        return 'timeout'
    return 'request_failed'


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _stamp(moment: datetime) -> str:
    return moment.strftime(_Z)


class Ledger:
    """The record, in the workspace file at `path`. `sign_in`: whether the service has sign-in (a call nobody is known for is then refused; with none it is the local admin's)."""

    def __init__(self, path, sign_in: bool = True):
        self.path, self.sign_in = path, sign_in
        self.failures = 0   # rows that could not be written after the call went out: counted, shown on the Model page
        self._ready, self._lock = False, threading.Lock()
        self.suppressed = 0   # blocked calls that left no row because their actor had one this minute (see _blocked)
        self._flood: dict = {}   # actor -> the minute of the last blocked row written for it

    def _connect(self):
        if not self._ready:
            with self._lock:
                if not self._ready:
                    from ontology_poc_generator import workspace_store   # creates or upgrades the file once; workspace_store imports this module
                    workspace_store.open_workspace(self.path).close()
                    self._ready = True
        return sqlite3.connect(str(self.path), timeout=_busy(), isolation_level=None)

    def _blocked(self, who: Who | None, message: str, code: str, outcome: str) -> Refusal:
        """A refusal. At most one row a minute for one actor (a blocked call is cheap to make, and a loop of them must not fill the record): the others are counted in
        `suppressed`, in this process's memory (writing the count to the file is the write being saved; a restart starts it again at 0)."""
        key = (who.kind, who.user_id, who.token_id) if who else None
        minute = _stamp(_now())[:16]
        with self._lock:
            if self._flood.get(key) == minute:
                self.suppressed += 1
                return Refusal(message, 503, code, None)
            if len(self._flood) > 10_000:   # an old minute is worth nothing
                self._flood = {k: m for k, m in self._flood.items() if m == minute}
            self._flood[key] = minute
        return Refusal(message, 503, code, outcome)

    def _unreadable(self, who: Who) -> Refusal:
        """A cap or a share that is stored but is not a valid value: the call is blocked (an unreadable limit is never no limit), in words that name no figure."""
        return self._blocked(who, tr('管理员设置的模型上限或份额不是有效的值，所以这次没有调用模型；请管理员在“模型”页改正。',
                                     'The model limit or share an admin set is not a valid value, so nothing was sent to the model. An admin should fix it on the Model page.'), 'model_cap', 'blocked_cap')

    def reserve(self, estimate: int) -> Ticket:
        """Before a call: who asks, which job, and whether the call may be made, decided in one write transaction (BEGIN IMMEDIATE) that also sweeps old holds. Refused: nobody
        is known to be asking, the record cannot be written, an admin turned the model off (read from the file each time, and it beats the cap), the month's tokens
        (settled plus held) and this estimate would pass the cap, or this actor's part of them would pass their share of the cap. Allowed with a cap set: the estimate
        is held until settle."""
        who, (job_kind, job_id) = who_is(self.sign_in), current_job()
        if who is None:
            return Ticket(None, job_kind, job_id, estimate, self._blocked(None, tr('不知道是谁在问，所以这次没有调用模型。', 'It is not known who is asking, so the model was not called.'), 'no_actor', 'blocked_actor'))
        now = _now()
        month = _stamp(now)[:7]
        try:
            with contextlib.closing(self._connect()) as conn:
                with log_chain.atomic(conn):   # the write lock now: the reading and the hold are one step, so eight threads cannot all pass the same room
                    settings = dict(conn.execute('SELECT key, value FROM setting WHERE key IN (?, ?, ?)', (OFF_SETTING, CAP_SETTING, SHARE_SETTING)).fetchall())
                    if settings.get(OFF_SETTING) == '1':
                        return Ticket(who, job_kind, job_id, estimate, self._blocked(who, tr('管理员已关闭模型功能，这个操作没有调用模型。', 'An admin has turned model use off, so nothing was sent to the model.'), 'model_off', 'blocked_off'))
                    cap, share = _whole(settings.get(CAP_SETTING)), _share(settings.get(SHARE_SETTING))
                    if CAP_SETTING in settings and cap is None:   # a stored cap that is not a positive whole number is never read as no cap
                        return Ticket(who, job_kind, job_id, estimate, self._unreadable(who))
                    if cap is None:
                        conn.execute('SELECT 1 FROM model_call LIMIT 0')   # the tables are there
                        return Ticket(who, job_kind, job_id, estimate)
                    if SHARE_SETTING in settings and share is None:
                        return Ticket(who, job_kind, job_id, estimate, self._unreadable(who))
                    share = share if share is not None else DEFAULT_SHARE
                    conn.execute('DELETE FROM model_hold WHERE at < ?', (_stamp(now - timedelta(minutes=HOLD_MINUTES)),))
                    settled = conn.execute(f'SELECT COALESCE(SUM({_USED}), 0) FROM model_call WHERE month = ?', (month,)).fetchone()[0]
                    held = conn.execute('SELECT COALESCE(SUM(tokens), 0) FROM model_hold WHERE month = ?', (month,)).fetchone()[0]
                    used = settled + held
                    if used + estimate > cap:
                        return Ticket(who, job_kind, job_id, estimate, self._blocked(who, tr(   # no figure in it: the text can be stored where others read it (a pipeline cell, a kept refusal); the Model page has the figures
                            '本月模型用量已达上限，到下月 1 日（UTC）自动恢复；管理员可以在“模型”页调整。',
                            'This month\'s model use has reached the limit set for the whole organisation. It resets on the 1st (UTC); an admin can change it on the Model page.'), 'model_cap', 'blocked_cap'))
                    if who.user_id is not None and share < 100:   # one actor's part: a token counts as the person behind it, a schedule as its maker
                        mine = conn.execute(f'SELECT COALESCE(SUM({_USED}), 0) FROM model_call WHERE month = ? AND user_id = ?', (month, who.user_id)).fetchone()[0] + \
                            conn.execute('SELECT COALESCE(SUM(tokens), 0) FROM model_hold WHERE month = ? AND user_id = ?', (month, who.user_id)).fetchone()[0]
                        if mine + estimate > cap * share // 100:
                            return Ticket(who, job_kind, job_id, estimate, self._blocked(who, tr(
                                '你本月已用到全组织模型用量里属于一个人的份额，到下月 1 日（UTC）自动恢复；管理员可以在“模型”页调整份额。',
                                'You have used your share of this month\'s model limit. It resets on the 1st (UTC); an admin can change the share on the Model page.'), 'model_cap', 'blocked_cap'))
                    hold = conn.execute('INSERT INTO model_hold(month, tokens, at, user_id) VALUES (?, ?, ?, ?)', (month, estimate, _stamp(now), who.user_id)).lastrowid
                    return Ticket(who, job_kind, job_id, estimate, None, hold)
        except Exception as exc:   # a missing folder, a read-only file, a newer schema, a lock held too long: nothing can be recorded, so nothing is sent
            print(f'model call refused: the record cannot be written ({type(exc).__name__})', file=sys.stderr, flush=True)
            return Ticket(who, job_kind, job_id, estimate, Refusal(
                tr('模型调用的记录写不进去，所以这次没有调用模型。', 'The record of model calls cannot be written, so the model was not called.'), 503, 'ledger_unwritable', None))

    def month(self) -> dict | None:
        """This month's figures for the Model page (an admin's): tokens used (settled plus held), the cap, the share, the switch, and whether the stored limits
        are readable (an unreadable one blocks every call). None when the record cannot be read."""
        month = _stamp(_now())[:7]
        try:
            with contextlib.closing(self._connect()) as conn:
                conn.execute('BEGIN')   # one read: the figures agree with each other
                settings = dict(conn.execute('SELECT key, value FROM setting WHERE key IN (?, ?, ?)', (OFF_SETTING, CAP_SETTING, SHARE_SETTING)).fetchall())
                settled = conn.execute(f'SELECT COALESCE(SUM({_USED}), 0) FROM model_call WHERE month = ?', (month,)).fetchone()[0]
                held = conn.execute('SELECT COALESCE(SUM(tokens), 0) FROM model_hold WHERE month = ?', (month,)).fetchone()[0]
                conn.execute('COMMIT')
        except Exception as exc:
            print(f'model page: the record cannot be read ({type(exc).__name__})', file=sys.stderr, flush=True)
            return None
        cap, share = _whole(settings.get(CAP_SETTING)), _share(settings.get(SHARE_SETTING))
        valid = not (CAP_SETTING in settings and cap is None) and not (SHARE_SETTING in settings and share is None)
        return {'month': month, 'used': settled + held, 'held': held, 'cap': cap, 'share_pct': share if share is not None else DEFAULT_SHARE,
                'off': settings.get(OFF_SETTING) == '1', 'valid': valid}

    def settle(self, ticket: Ticket, *, surface: str, outcome: str, model, prompt_version, ms, tokens_in, tokens_out, cost, price_in, price_out, error_code=None,
               sent_json: str | None = None, kinds=()) -> int | None:
        """After a call: the row, and the set it sent if new, in one write, read back. Returns the row's id; None when the ticket's refusal could not be recorded."""
        if outcome not in OUTCOMES:
            raise ValueError(f'unknown outcome {outcome!r}')
        who = ticket.who or Who('unknown', None, None, None)
        at = _now()
        with contextlib.closing(self._connect()) as conn:
            conn.execute('BEGIN IMMEDIATE')
            try:
                if ticket.hold is not None:
                    conn.execute('DELETE FROM model_hold WHERE id = ?', (ticket.hold,))   # in the same write as the row that says what the call used
                sent_id = None
                if sent_json is not None:
                    digest = hashlib.sha256(sent_json.encode('utf-8')).hexdigest()
                    conn.execute('INSERT INTO model_sent(hash, json) SELECT ?, ? WHERE NOT EXISTS (SELECT 1 FROM model_sent WHERE hash = ?)', (digest, sent_json, digest))   # a set is written once; the write lock is held
                    sent_id = conn.execute('SELECT id FROM model_sent WHERE hash = ?', (digest,)).fetchone()[0]
                values = (_stamp(at), _stamp(at)[:7], who.kind, who.user_id, who.token_id, who.label, surface, ticket.job_kind, ticket.job_id, None if model is None else clean_name(model)[:100], 
                          None if prompt_version is None else clean_name(prompt_version), sent_id, json.dumps(list(kinds)), tokens_in, tokens_out, ticket.estimate, cost, price_in, price_out, outcome, error_code, ms)
                row_id = conn.execute('INSERT INTO model_call(at, month, actor_kind, user_id, token_id, actor_label, surface, job_kind, job_id, model, prompt_version, sent_id, kinds_json, '
                                      'tokens_in, tokens_out, tokens_est, cost, price_in, price_out, outcome, error_code, ms) VALUES (' + ', '.join('?' * 22) + ')', values).lastrowid
                back = conn.execute('SELECT at, actor_kind, user_id, surface, job_id, sent_id, outcome FROM model_call WHERE id = ?', (row_id,)).fetchone()
                if back != (values[0], who.kind, who.user_id, surface, ticket.job_id, sent_id, outcome):   # D-3: what was written is read back
                    raise sqlite3.DatabaseError('the model call row just written does not read back as written')
                conn.execute('COMMIT')
                return row_id
            except BaseException:
                if conn.in_transaction:
                    conn.execute('ROLLBACK')
                raise

    def failed(self, exc: BaseException) -> None:
        """A row that could not be written after its call went out: counted, said in the service's log (never the call's text)."""
        self.failures += 1
        print(f'model call not recorded ({type(exc).__name__})', file=sys.stderr, flush=True)

    def records(self, limit: int = 5000) -> list[dict]:
        """The newest `limit` calls, oldest first, as the Model page reads them (agent_harness.LoggedGateway.records)."""
        from ontology_poc_generator.agent_harness import AGENTS
        try:
            with contextlib.closing(self._connect()) as conn:
                rows = conn.execute('SELECT at, surface, model, prompt_version, ms, outcome, error_code, tokens_in, tokens_out, cost FROM model_call ORDER BY id DESC LIMIT ?', (limit,)).fetchall()
        except Exception:
            return []
        out = []
        for at, surface, model, prompt_version, ms, outcome, code, tokens_in, tokens_out, cost in reversed(rows):
            status = re.fullmatch(r'http_(\d{3})', code or '')
            out.append({'at': at, 'agent': surface, 'label': AGENTS.get(surface, surface), 'prompt_version': prompt_version, 'model': model, 'ms': ms,
                        'outcome': 'request' if outcome.startswith('blocked') else outcome, 'error': f'HTTP Error {status.group(1)}' if status else '',
                        'tokens_in': tokens_in, 'tokens_out': tokens_out, 'cost': cost})
        return out


def _whole(text) -> int | None:
    """A setting's text as a positive whole number (digits only, at most MAX_CAP), or None when it is not one."""
    if not isinstance(text, str) or not (text.isascii() and text.isdigit()) or len(text) > 13:
        return None
    found = int(text)
    return found if 0 < found <= MAX_CAP else None


def _share(text) -> int | None:
    """A stored share, 1 to 100; the default when none is stored; None when what is stored is not one."""
    if text is None:
        return DEFAULT_SHARE
    found = _whole(text)
    return found if found is not None and found <= 100 else None


def _busy() -> float:
    from ontology_poc_generator import workspace_store
    return workspace_store.BUSY_TIMEOUT


# --- the answer a call served, and retention -------------------------------------------------------------------------------------------------------------

def link_answer(conn, job_id: str, answer_id: int) -> None:
    """The calls of a job served this answer (written once, when the answer is saved)."""
    with log_chain.atomic(conn):
        conn.execute('INSERT INTO model_call_answer(job_id, answer_id, at) SELECT ?, ?, ? WHERE NOT EXISTS (SELECT 1 FROM model_call_answer WHERE job_id = ?)', (job_id, answer_id, _stamp(_now()), job_id))


def prune(conn, keep_days: int = DEFAULT_KEEP_DAYS, now: datetime | None = None) -> dict:
    """Takes out the calls older than `keep_days` (never fewer than FLOOR_DAYS: the file's triggers hold that too), and the sets nothing uses any more, in one transaction that also
    writes the chained line `model_calls_pruned` with what went. No row leaves without that line. Returns {rows, first_id, last_id, tokens, before}."""
    keep = max(int(keep_days), FLOOR_DAYS)
    before = _stamp((now or _now()) - timedelta(days=keep))
    with log_chain.atomic(conn):
        rows, first, last, tokens = conn.execute('SELECT COUNT(*), MIN(id), MAX(id), COALESCE(SUM(COALESCE(tokens_in + tokens_out, tokens_est)), 0) FROM model_call WHERE at < ?', (before,)).fetchone()
        result = {'before': before, 'rows': rows, 'first_id': first, 'last_id': last, 'tokens': tokens}
        if rows:
            conn.execute('DELETE FROM model_call WHERE at < ?', (before,))
            conn.execute('DELETE FROM model_sent WHERE id NOT IN (SELECT sent_id FROM model_call WHERE sent_id IS NOT NULL)')
            conn.execute('DELETE FROM model_call_answer WHERE at < ?', (before,))
            log_chain.append(conn, _now().isoformat(timespec='seconds'), 'OntoPoc', 'model:calls', 'model_calls_pruned', None, json.dumps(result), None, via_token=None, token=None, ip=None)
    return result
