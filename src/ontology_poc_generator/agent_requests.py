"""Agents' action requests (A16): an outside agent, holding a person's token, asks for an action to be run. The request is a pending record of the action
(object_actions), made by the same checks as a person's submission and waiting in the same approval queue: it runs nothing, writes no row and queues no
write-back until a person signed in on the page approves it (object_actions.decide, a person-only route). Neither the token nor the person who owns it may
approve or reject it, whether or not two-person confirmation is on; the owner, or the token, may still withdraw it. A token's undo of an approved request
(POST /api/workspace/actions/undo) is the same: an agent's request (op undo), through every check a person's undo makes (object_actions.check_undo), under
the same limits and kept in the same log. Those two are the only routes by which a token makes a pending record.

What limits a request, each refusal with a reason code (CODES):
  - a token: a person at the page submits on the action's own page (token_required); a token of scope read requests nothing (token_scope); a viewer's token
    neither (role);
  - the agent profile it asks through, if any: confirmed, the requester's to use (profile), and the action's type, and the types its values are offered from,
    in the profile's scope (profile_scope);
  - the action: one the requester may see (no_action), naming no column kept from them (hidden_column), then every check a person's submit makes, under that
    check's own name (object_actions.check_submit: confirmed, submitter, key, value, object, condition, nothing_to_change ...);
  - at most waiting_limit() requests of one token wait at once (rate_limit): an admin's setting, WAITING_DEFAULT unless changed.

An optional idempotency_key (one line, 1 to action_batches.MAX_KEY characters) names one ATTEMPT of the caller's own, never the object: it is scoped by (person, token,
action, key). The same key with the same request (the action, the key canonical as an object key is, the values, the reason) is a replay: the first request's own
answer as _view reads it for this reader, replayed: true, no second record, nothing charged to the waiting limit, a line of its own (outcome replayed). The same key
with another request is idempotency_conflict (409). Only a waiting line holds a key, so a refused call never does, and a request that was rejected, withdrawn or
expired still answers its own state for ever: a rerun is a new key. The lookup comes after the checks of who asks, the action and the hidden columns (never before
them), and a first request whose object this reader may not read now is not found: they are answered as if the key had never been used.

Every call is a line of agent_request, refused or not: when, who, which token, through which profile, the action, the inputs, the outcome and its reason code,
and the record it made. The table takes no update and no delete (triggers), and the action's id and name are copied into the line, so it outlives the
action; what happened to the record after (approved, rejected, withdrawn, expired, needs another look, and by whom) is read from the record, which is never
deleted either. Builders and admins at the page read every line; a token reads only its own; a viewer only their own. What a line shows of the inputs is cut to
the reader: none of them when the reader may not read the object (its type, or a row rule) or the action is not known, and no value of a column kept from
them (and then no free text that might quote one)."""
from __future__ import annotations

import hashlib
import json
import math
import re

from ontology_poc_generator.lang import tr
from ontology_poc_generator.workspace_store import _canonical

WAITING_DEFAULT = 5
WAITING_MOST = 100
SETTING = 'agent_requests_waiting'
MAX_ITEMS = 25   # entries of a key or of the values kept from one call
MAX_TEXT = 500
LISTED = 200   # the newest lines a reader is given
CODES = ('token_required', 'link', 'token_scope', 'role', 'profile', 'profile_scope', 'no_action', 'hidden_column', 'rate_limit', 'ambiguous_key', 'confirmed',
         'type_confirmed', 'submitter', 'dataset', 'key', 'reason', 'key_taken', 'value', 'row_rule', 'object', 'condition', 'rule_clash', 'nothing_to_change',
         # an undo's (object_actions.check_undo)
         'no_record', 'not_approved', 'undone', 'exists_again', 'object_gone', 'definition_changed', 'changed_since')

# Made the first time a call is kept, not with the workspace: a workspace no agent asks keeps the tables it had. Each statement is run on its own, inside the
# caller's write (a trigger's body holds semicolons of its own).
STATEMENTS = (
    '''CREATE TABLE IF NOT EXISTS agent_request (
        id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL, op TEXT NOT NULL CHECK (op IN ('submit', 'undo')), token_id INTEGER, token_label TEXT, user_id INTEGER, who TEXT,
        profile TEXT, profile_name TEXT, profile_version INTEGER, action TEXT, action_id TEXT, type_id TEXT, inputs_json TEXT NOT NULL,
        outcome TEXT NOT NULL CHECK (outcome IN ('waiting', 'refused', 'replayed')), code TEXT, reason TEXT, status INTEGER, record_id INTEGER)''',
    'CREATE INDEX IF NOT EXISTS agent_request_token ON agent_request(token_id, id)',
    'CREATE INDEX IF NOT EXISTS agent_request_record ON agent_request(record_id)',
    "CREATE TRIGGER IF NOT EXISTS agent_request_no_update BEFORE UPDATE ON agent_request BEGIN SELECT RAISE(ABORT, 'agent_request is append-only'); END",
    "CREATE TRIGGER IF NOT EXISTS agent_request_no_delete BEFORE DELETE ON agent_request BEGIN SELECT RAISE(ABORT, 'agent_request is append-only'); END",
)
BATCH_CODES = ('batch_kind', 'batch_undo', 'too_many', 'checks', 'mode', 'object_set', 'idempotency_key', 'idempotency_conflict', 'empty', 'pending_batches')   # a batch's (action_batches)


class RequestRefused(Exception):
    """A call that was refused, and kept: str() says why, `status` is the HTTP status, `code` the reason code, `request` the line it was kept as."""

    def __init__(self, message: str, status: int, code: str, request: int | None):
        super().__init__(message)
        self.status, self.code, self.request = status, code, request


OUTCOMES_BEFORE = "outcome IN ('waiting', 'refused')"   # the outcomes a table made before a batch's replay was kept (outcome replayed)


LATE_COLUMNS = ('idempotency_key', 'request_hash')   # added as TEXT to a table made before them


def widen_outcomes(sql: str) -> str:
    return sql.replace(OUTCOMES_BEFORE, "outcome IN ('waiting', 'refused', 'replayed')", 1)


def _tables(conn) -> None:
    """The log's table, made or brought up to date inside the caller's write."""
    found = conn.execute("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'agent_request'").fetchone()
    if found is not None and OUTCOMES_BEFORE in found[0]:
        _allow_replayed(conn, found[0])
    for statement in STATEMENTS:
        conn.execute(statement)
    have = {r[1] for r in conn.execute('PRAGMA table_info(agent_request)')}
    if 'batch_id' not in have:   # the batch a request made (action_batches), on a line kept before batches too
        conn.execute('ALTER TABLE agent_request ADD COLUMN batch_id INTEGER')
    for column in LATE_COLUMNS:   # the key of one attempt and the hash of what it asked, on a waiting line only
        if column not in have:
            conn.execute(f'ALTER TABLE agent_request ADD COLUMN {column} TEXT')
    conn.execute('CREATE INDEX IF NOT EXISTS agent_request_idem ON agent_request(token_id, action_id, idempotency_key) WHERE idempotency_key IS NOT NULL')


def _allow_replayed(conn, sql: str) -> None:
    """A table made before outcome replayed: rebuilt with it, every line and id kept (the id counter too), the triggers and indexes made again after."""
    from ontology_poc_generator.workspace_store import _plain_rename
    columns = ', '.join(r[1] for r in conn.execute('PRAGMA table_info(agent_request)'))
    counter = conn.execute("SELECT MAX(COALESCE((SELECT seq FROM sqlite_sequence WHERE name = 'agent_request'), 0), COALESCE((SELECT MAX(id) FROM agent_request), 0))").fetchone()[0]
    rebuilt = widen_outcomes(sql)
    with _plain_rename(conn):
        conn.execute(re.sub(r'^CREATE TABLE (IF NOT EXISTS )?"?agent_request"?', 'CREATE TABLE agent_request_rebuilt', rebuilt, count=1))
        conn.execute(f'INSERT INTO agent_request_rebuilt({columns}) SELECT {columns} FROM agent_request')
        conn.execute('DROP TABLE agent_request')   # its triggers and indexes with it: STATEMENTS makes them again
        conn.execute('ALTER TABLE agent_request_rebuilt RENAME TO agent_request')
    conn.execute("DELETE FROM sqlite_sequence WHERE name IN ('agent_request', 'agent_request_rebuilt')")
    conn.execute("INSERT INTO sqlite_sequence(name, seq) VALUES ('agent_request', ?)", (counter,))


def _made(conn) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'agent_request'").fetchone() is not None


# --- the setting --------------------------------------------------------------------------------------------------------------------------------------------

def waiting_limit(conn) -> int:
    """How many requests of one token may wait at once."""
    row = conn.execute('SELECT value FROM setting WHERE key = ?', (SETTING,)).fetchone()
    return int(row[0]) if row and str(row[0]).isdigit() else WAITING_DEFAULT


def set_waiting_limit(conn, value, by: str) -> int:
    """An admin's (auth_http, inside its write): a whole number from 1 to WAITING_MOST."""
    from ontology_poc_generator.accounts import AccountError, _log
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= WAITING_MOST:
        raise AccountError(tr(f'{SETTING} 要写 1 到 {WAITING_MOST} 的整数', f'{SETTING} must be a whole number from 1 to {WAITING_MOST}'))
    conn.execute('INSERT OR REPLACE INTO setting(key, value) VALUES (?, ?)', (SETTING, str(value)))
    _log(conn, by, f'setting:{SETTING}', 'setting_changed', {SETTING: value})
    return value


# --- a call --------------------------------------------------------------------------------------------------------------------------------------------------

def _clean(text: str) -> str:
    """Text as the log can keep it: a lone surrogate (not text) becomes a replacement mark, so keeping a refused call never fails on it."""
    return text.encode('utf-8', 'replace').decode('utf-8')


def _scalar(value):
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, (int, float)):
        return value
    return _clean(str(value)[:MAX_TEXT] if isinstance(value, str) else json.dumps(value, ensure_ascii=False)[:MAX_TEXT])


def _pairs(value):
    """A key or the values as kept: up to MAX_ITEMS entries, each name and value cut to MAX_TEXT; anything but an object as text."""
    if isinstance(value, dict):
        return {_clean(str(k)[:MAX_TEXT]): _scalar(v) for k, v in list(value.items())[:MAX_ITEMS]}
    return None if value is None else _scalar(value)


def _inputs(payload: dict) -> dict:
    reason = payload.get('reason')
    return {'key': _pairs(payload.get('key')), 'params': _pairs(payload.get('params')), 'reason': _scalar(reason) if reason is not None else None}


def _keep(conn, fields: dict, outcome: str, code: str | None = None, reason: str | None = None, status: int | None = None, record: int | None = None, batch: int | None = None,
          idem: tuple | None = None) -> int:
    """One line of the log, inside the caller's write. `idem`: (key, request hash) of a waiting line, the only kind that holds a key."""
    from ontology_poc_generator.workspace_store import now_text
    _tables(conn)
    return conn.execute('INSERT INTO agent_request(at, op, token_id, token_label, user_id, who, profile, profile_name, profile_version, action, action_id, type_id, inputs_json,'
                        ' outcome, code, reason, status, record_id, batch_id, idempotency_key, request_hash) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                        (now_text(), fields['op'], fields.get('token_id'), fields.get('token_label'), fields.get('user_id'), fields.get('who'), fields.get('profile'), fields.get('profile_name'),
                         fields.get('profile_version'), fields.get('action'), fields.get('action_id'), fields.get('type_id'), json.dumps(fields['inputs'], ensure_ascii=False),
                         outcome, code, reason, status, record, batch, *(idem or (None, None)))).lastrowid


def _waiting(conn, token_id) -> int:
    """The requests of this token waiting for a person: its pending records, and its pending batches, each one request (action_batches)."""
    records = conn.execute("SELECT COUNT(*) FROM agent_request a JOIN action_record r ON r.id = a.record_id WHERE a.token_id = ? AND a.outcome = 'waiting' AND r.state = 'pending'",
                           (token_id,)).fetchone()[0]
    return records + conn.execute("SELECT COUNT(*) FROM action_batch WHERE token_id = ? AND state = 'pending'", (token_id,)).fetchone()[0]


def _refuse(conn, fields: dict, code: str, status: int, message: str, also=None):
    """Keep the refused call (and, with `also`, the action's own log line in the same write), then raise it."""
    conn.execute('BEGIN IMMEDIATE')
    try:
        request = _keep(conn, fields, 'refused', code, message, status)
        if also:
            also()
        conn.execute('COMMIT')
    except BaseException:
        conn.execute('ROLLBACK')
        raise
    raise RequestRefused(message, status, code, request)


def _fields(op: str, payload: dict, who: str | None, user: dict | None, action=None, inputs=None) -> dict:
    return {'op': op, 'token_id': (user or {}).get('token_id'), 'token_label': (user or {}).get('token_label'), 'user_id': (user or {}).get('id'), 'who': who,
            'action': _clean(action[:MAX_TEXT]) if isinstance(action, str) else None, 'inputs': inputs if inputs is not None else _inputs(payload)}


def _caller(conn, fields: dict, payload: dict, user: dict | None, what: str):
    """The checks of who asks, the same for a submit and an undo: a token, of scope all, not a viewer's, and the profile it names. The profile, or None."""
    from ontology_poc_generator.agent_profiles import ProfileRefused, for_asking
    refuse = lambda code, status, message: _refuse(conn, fields, code, status, message)
    if user is None or user.get('token_id') is None:
        refuse('token_required', 403, tr(f'这是给智能体用令牌{what[0]}的；本人请在行为自己的页面上操作', f'This is for an agent holding a token; a person {what[1]} on the action\'s own page'))
    if payload.get('link') is not None:   # an agent link (profile_links) is a named reader's way to ask at the page, never a way to request an action; not kept
        refuse('link', 403, tr('智能体链接只用来在页面上提问，不能用来请求行为：要经过智能体配置，请写它的英文名（profile）', 'An agent link is only for asking at the page, not for requesting an action: to go through an agent profile, give its English name (profile)'))
    if user.get('token_scope') == 'read':
        refuse('token_scope', 403, tr(f'这个令牌只能读和提问，不能{what[0]}。需要的话请让管理员另发一个“全部”范围的令牌。', f'This token can only read and ask, so it cannot {what[2]}. Ask an admin for a token of scope all if it should.'))
    if user.get('role') == 'viewer':
        refuse('role', 403, tr(f'查看者的令牌不能{what[0]}：行为是建设者的', f'A viewer\'s token cannot {what[2]}: actions are for builders'))
    if payload.get('profile') is None:
        return None
    try:
        profile = for_asking(conn, user, payload['profile'])
    except ProfileRefused as exc:
        refuse('profile', exc.status, str(exc))
    fields.update(profile=profile['said']['id'], profile_name=profile['said']['name'], profile_version=profile['said']['version'])
    return profile


def _in_scope(conn, fields: dict, profile: dict | None, content: dict) -> None:
    """The action's type, and the types its values are offered from, in the profile's scope."""
    if profile is None:
        return
    reached = {content['type'], *(s['type'] for s in (content.get('choices') or {}).values())}
    if not reached <= set(profile['content']['scope']['types']):
        _refuse(conn, fields, 'profile_scope', 403, tr(f'智能体配置“{profile["said"]["name"]}”的范围里没有这个行为的对象类型，不能经它请求', f'The object type of this action is not in the scope of the agent profile "{profile["said"]["name"]}", so it cannot be requested through it'))


def _derived_outside(conn, type_english: str, only: str | None, scope: dict, user: dict | None) -> bool:
    """Whether a derived property of this type that the caller may read (and not a rejected one) walks a type or a relation outside the profile's scope: a search
    reads every such field of the type, a filter the one it names. One kept from the caller, or not there, is not counted: it reads as one that is not there."""
    from ontology_poc_generator.derived_properties import derived_visible
    from ontology_poc_generator.object_types import _content, element_row
    for (element_id,) in conn.execute("SELECT element_id FROM element_state WHERE element_id LIKE 'derived:%' AND state != 'rejected' AND json_extract(content_json, '$.type') = ?", (type_english,)).fetchall():
        row = element_row(conn, element_id)
        content = _content(row)
        if (only is not None and content.get('english_name') != only) or not derived_visible(conn, row, user):
            continue
        if not {*(content.get('types') or []), content.get('type')} - {None} <= set(scope.get('types', [])) or not set(content.get('path') or []) <= set(scope.get('relations', [])):
            return True
    return False


def _set_in_scope(conn, fields: dict, profile: dict | None, query, user: dict | None) -> None:
    """The object set a batch reads (its type, its view, a pivot's relation and the sets it starts from, the derived properties its filters and its search read)
    in the profile's scope, as the action's own type is."""
    if profile is None:
        return
    scope, seen, outside = profile['content']['scope'], [], False
    while isinstance(query, dict):
        seen.append(('types', query.get('type')))
        if query.get('view'):
            seen.append(('views', query['view']))
        if isinstance(query.get('type'), str):
            filters = query.get('filters')
            for f in filters if isinstance(filters, list) else ():   # submit validates the shape and logs a refusal
                field = f.get('field') if isinstance(f, dict) else None
                if isinstance(field, str) and field.startswith('derived:'):
                    outside = outside or _derived_outside(conn, query['type'], field[len('derived:'):], scope, user)
            if query.get('search'):
                outside = outside or _derived_outside(conn, query['type'], None, scope, user)
        pivot = query.get('pivot')
        if not isinstance(pivot, dict):
            break
        seen.append(('relations', pivot.get('relation')))
        query = pivot.get('source')
    if outside or any(isinstance(name, str) and name not in scope.get(kind, []) for kind, name in seen):   # a set that is not well formed is refused as the explorer refuses it
        _refuse(conn, fields, 'profile_scope', 403, tr(f'智能体配置“{profile["said"]["name"]}”的范围里没有这个对象集读到的对象类型、视图、关系或派生属性，不能经它请求',
                                                         f'The object set reads a type, a view, a relation or a derived property that is not in the scope of the agent profile "{profile["said"]["name"]}", so it cannot be requested through it'))


def _told(conn, notify, record: int, fields: dict) -> None:
    """The notice at receipt, in a savepoint of the request's write: a notice that fails never loses the report. What it wrote is taken back, and the failure is a run
    of its own that could not be worked out (no detail of it: the reason is the service's words), as a notice that cannot be worked out is recorded."""
    from ontology_poc_generator import notices
    conn.execute('SAVEPOINT receipt_notice')
    try:
        notify(conn, record)
        conn.execute('RELEASE receipt_notice')
    except Exception:
        conn.execute('ROLLBACK TO receipt_notice')
        conn.execute('RELEASE receipt_notice')
        conn.execute('SAVEPOINT receipt_failed')
        try:
            run = notices.open_run(conn, 'action', fields['action_id'], record, 'received')
            why = tr('收到时的通知出了错，没有发出；请求本身已经收下', 'The notice at receipt failed and was not sent; the request itself was received')
            notices.close_run(conn, run, 'not_evaluated', why)
            notices._log_run(conn, fields['action_id'], record, run, 'not_evaluated', why)
            conn.execute('RELEASE receipt_failed')
        except Exception:   # even the record of it: the report still lands
            conn.execute('ROLLBACK TO receipt_failed')
            conn.execute('RELEASE receipt_failed')


class _Held(Exception):
    """Inside a request's write: its key is already held by a waiting line this reader reads (`line`); `same`: the same request, else a conflict."""

    def __init__(self, line: dict, same: bool):
        super().__init__('held')
        self.line, self.same = line, same


def _wait(conn, fields: dict, planned: dict, who: str | None, user: dict | None, idem: tuple | None = None, notify=None) -> tuple[int, int]:
    """The pending record and its line, (request, record), when this token has fewer than waiting_limit() requests waiting; else the refusal (rate_limit),
    kept. The count and the write are one BEGIN IMMEDIATE: requests sent at once, by either route, cannot both pass the limit. `idem`: (key, hash): looked
    for again inside the write, so twelve sends at once under one key make one record (_Held for the others, before the limit is looked at). `notify`: run in
    the write once the record is in it (the notice at receipt)."""
    from ontology_poc_generator import object_actions
    limit = waiting_limit(conn)
    conn.execute('BEGIN IMMEDIATE')
    try:
        _tables(conn)
        if idem is not None:
            held = _readable_hold(conn, fields, idem[0], user)
            if held is not None:
                conn.execute('ROLLBACK')
                raise _Held(held, held['request_hash'] == idem[1])
        waiting = _waiting(conn, fields['token_id'])
        if waiting >= limit:
            message = tr(f'这个令牌已经有 {waiting} 个请求在等批准，最多 {limit} 个：等人处理了再提交', f'This token already has {waiting} requests waiting for approval, and at most {limit} may wait: submit again once a person has dealt with some')
            request = _keep(conn, fields, 'refused', 'rate_limit', message, 429)
            conn.execute('COMMIT')
            raise RequestRefused(message, 429, 'rate_limit', request)
        record = object_actions.insert_record(conn, planned['record'], who, user, planned['log'])
        request = _keep(conn, fields, 'waiting', record=record, idem=idem)
        if notify is not None:
            _told(conn, notify, record, fields)
        conn.execute('COMMIT')
    except (RequestRefused, _Held):
        raise
    except BaseException:
        conn.execute('ROLLBACK')
        raise
    return request, record


def _refused_too(conn, who, action_id: str, message: str, attempt: dict):
    """The action's own log line for a refused call, written with the kept line."""
    from ontology_poc_generator.workspace_store import log_line
    verb = tr('撤销', 'undo') if attempt['op'] == 'undo' else tr('提交', 'submit')
    return lambda: log_line(conn, who or tr('未署名', 'unsigned'), action_id, 'action_refused',
                            after={'record': attempt.get('record'), 'text': tr(f'{who} 的{verb}被拒：{message}', f'{who}: {verb} refused: {message}'), 'reason': message, 'attempt': attempt})


def _request_hash(action_id: str, key, params, reason) -> str:
    """What a request asked, for telling a replay from another request: the action, the object key as an object lookup reads it (D-4: 3 and 3.00 are one object),
    the values and the reason. Not the action's version: the receipt of a request is the receipt, whatever became of its action."""
    plain = {str(c): _canonical(v) for c, v in key.items()} if isinstance(key, dict) else key
    return hashlib.sha256(json.dumps({'action': action_id, 'key': plain, 'params': params, 'reason': reason or ''}, sort_keys=True, ensure_ascii=True, default=str).encode()).hexdigest()   # ASCII: text that is not valid UTF-8 (a lone surrogate) still hashes


def _held(conn, fields: dict, key: str) -> dict | None:
    """The waiting line this caller made under this key for this action (the first), or None. Only the caller's own: (person, token, action, key)."""
    if not _made(conn) or 'idempotency_key' not in {r[1] for r in conn.execute('PRAGMA table_info(agent_request)')}:
        return None
    found = _lines(conn, "token_id IS ? AND user_id IS ? AND action_id = ? AND op = 'submit' AND outcome = 'waiting' AND idempotency_key = ?",
                   (fields.get('token_id'), fields.get('user_id'), fields.get('action_id'), key), order='id ASC', limit=1)
    return found[0] if found else None


def _readable_hold(conn, fields: dict, key: str, user: dict | None) -> dict | None:
    """_held, unless this reader may no longer read the object the first request named (its type, a row rule): to them the key was never used, as the same call
    would be answered without that row."""
    line = _held(conn, fields, key)
    if line is None or (line['type_id'] is not None and _cut(conn, line, user)[0]):
        return None
    return line


def _is_text(value: str) -> bool:
    try:
        value.encode('utf-8')
    except UnicodeEncodeError:   # a lone surrogate: not text the log can keep
        return False
    return True


def _all_text(value) -> bool:
    """Whether every string in the value (a key of an object too) is text. Walks with a list, not the call stack: a request nested a thousand deep is judged by the
    checks after it, as before, and never fails here."""
    todo = [value]
    while todo:
        item = todo.pop()
        if isinstance(item, str):
            if not _is_text(item):
                return False
        elif isinstance(item, dict):
            todo.extend(item.keys())
            todo.extend(item.values())
        elif isinstance(item, list):
            todo.extend(item)
    return True


def _idempotency_key(conn, fields: dict, payload: dict) -> str | None:
    from ontology_poc_generator.action_batches import MAX_KEY   # action_batches reads this module
    key = payload.get('idempotency_key')
    if key is not None and (not isinstance(key, str) or not key.strip() or len(key) > MAX_KEY or '\n' in key or not _is_text(key)):
        _refuse(conn, fields, 'idempotency_key', 400, tr(f'idempotency_key 要写 1 到 {MAX_KEY} 个字，不能换行', f'idempotency_key must be 1 to {MAX_KEY} characters, on one line'))
    return key


def _receipt_notice(conn, fields: dict, row: dict, planned: dict, who: str | None, user: dict | None):
    """What `_wait` runs in its write once the pending record is in it: the action's notice at receipt (notices.deliver, trigger received), when its `when` says so.
    The conditions read the object as the request would leave it; the text says reported and not approved yet, and names the token and its person."""
    from ontology_poc_generator import notices, object_actions
    from ontology_poc_generator.object_types import _content

    def tell(conn, record: int) -> None:
        if notices.spec_of(conn, row['element_id'])['when'] == 'approved':
            return
        content, rec, t, found = _content(row), planned['record'], planned['type'], planned['found']
        op = rec['op']
        reported = {**(found or {}), **rec['after']} if op == 'edit' else {**rec['after'], **rec['key']} if op == 'create' else dict(found or {})
        what = lambda: object_actions.approved_what(conn, op, content, t, planned['log']['object'], rec['before'], rec['after'], found, reported)   # in the language being spoken
        label = fields.get('token_label') or ''
        text = lambda: tr(f'“{content["name"]}”：令牌“{label}”（{who}）报告了，报告时还没批准：{what()}（请求 #{record}，现在的状态看通知旁边的状态）',
                          f'"{content["name"]}": reported by token "{label}" of {who}, not approved when reported: {what()} (request #{record}; the state shown with this notice is the current one)')
        notices.deliver(conn, row, record, reported, text, None, columns=object_actions._named_columns(content, t, reported), trigger='received', requester=user)
    return tell


def _conflict(conn, fields: dict):
    _refuse(conn, fields, 'idempotency_conflict', 409, tr('这个 idempotency_key 已经用在另一个请求上：同一个键只能重放同一个请求，新的一次尝试要用新的键',
                                                          'This idempotency_key was already used for another request: a key replays only the same request, and a new attempt needs a new key'))


def _replayed(conn, fields: dict, line: dict, user: dict | None) -> dict:
    """A replay: a line that says it was asked again, and the first request as this reader reads it (_view, never an answer made by hand), with replayed: true."""
    conn.execute('BEGIN IMMEDIATE')
    try:
        _keep(conn, fields, 'replayed', record=line['record_id'])
        conn.execute('COMMIT')
    except BaseException:
        conn.execute('ROLLBACK')
        raise
    view = _view(conn, line, user)
    return {**view, 'request': view['id'], 'replayed': True}


def submit(conn, payload, who: str | None, user: dict | None) -> dict:
    """POST /api/workspace/agent-requests {action, key, params, reason?, idempotency_key?, profile?} (and POST /api/workspace/actions/submit with a token): a pending
    record of the action for a person to approve, {request, record, state: 'waiting'}; the same key and request again is that request as it stands, with replayed:
    true; else RequestRefused with its reason code. Either way the call is kept."""
    from ontology_poc_generator import object_actions
    from ontology_poc_generator.object_types import TypeRefused, _content, element_row, type_id
    from ontology_poc_generator.type_access import hidden_columns
    payload = payload if isinstance(payload, dict) else {}
    name = payload.get('action')
    fields = _fields('submit', payload, who, user, action=name)
    refuse = lambda code, status, message, also=None: _refuse(conn, fields, code, status, message, also)
    profile = _caller(conn, fields, payload, user, ('提交行为请求', 'submits', 'request an action'))
    key = _idempotency_key(conn, fields, payload)
    if not all(_all_text(payload.get(part)) for part in ('action', 'key', 'params', 'reason')):   # a lone surrogate is not text: a clean refusal, not a codec message
        refuse('value', 400, tr('请求里有不是文字的内容（不成对的代理字符）', 'The request holds something that is not text (an unpaired surrogate character)'))
    object_actions.expire_old(conn)   # a request nobody decided in time is not waiting any more
    row = element_row(conn, object_actions.action_id(name)) if isinstance(name, str) and name.strip() else None
    if row is None or not row['element_id'].startswith('objaction:') or not object_actions.action_visible(conn, row, user):
        refuse('no_action', 404, tr('没有这个行为', 'There is no such action'))
    content = _content(row)
    fields.update(action=content['name'], action_id=row['element_id'], type_id=type_id(content['type']))
    if object_actions.kind_of(content) == 'chain':   # a chain writes several objects on one approval: a person submits it at the page (object_actions, Chains)
        refuse('chain', 403, tr('令牌不能运行链：链要由人在页面上提交，再由另一位建设者批准', 'A token cannot run a chain: a person submits it at the page, and another builder approves it'))
    _in_scope(conn, fields, profile, content)
    hidden = hidden_columns(conn, fields['type_id'], user)
    named = {c for part in ('key', 'params') if isinstance(payload.get(part), dict) for c in payload[part]}
    if named & hidden:
        refuse('hidden_column', 403, tr('请求里写了你看不到的列：不能引用你没有权限读的列', 'The request names a column you may not read: a column kept from you cannot be referenced'))
    idem = None
    if key is not None:   # after who asks, the action and the hidden columns: a caller who may not see them is refused as without a key
        idem = (key, _request_hash(row['element_id'], payload.get('key'), payload.get('params'), payload.get('reason')))
        held = _readable_hold(conn, fields, key, user)
        if held is not None:
            if held['request_hash'] != idem[1]:
                _conflict(conn, fields)
            return _replayed(conn, fields, held, user)
    try:
        planned = object_actions.check_submit(conn, row, payload, who, user)
    except object_actions.SubmitRefused as no:
        refuse(no.check or 'refused', no.status, str(no), _refused_too(conn, who, row['element_id'], str(no), {'op': 'submit', 'key': payload.get('key'), 'params': payload.get('params')}))
    except TypeRefused as exc:   # more than one row holds the key
        refuse('ambiguous_key', exc.status, str(exc))
    try:
        request, record = _wait(conn, fields, planned, who, user, idem, _receipt_notice(conn, fields, row, planned, who, user))
    except _Held as raced:   # another send of the same key made the record while this one was checked
        if not raced.same:
            _conflict(conn, fields)
        return _replayed(conn, fields, raced.line, user)
    from ontology_poc_generator import notice_email, notices
    if notices.email_queued(conn, record, 'received'):   # sent by the service's sender, after the commit and outside the lock
        notice_email.wake(conn)
    return {'request': request, 'record': record, 'state': 'waiting'}


class _OverLimit(Exception):
    """Inside a batch's write: this token has as many requests waiting as it may (str(): why)."""


def submit_batch(conn, payload, who: str | None, user: dict | None, undo: bool = False, limits=None) -> dict:
    """POST /api/workspace/actions/batch {action, object_set, params, reason?, mode?, idempotency_key?, profile?} with a token: a batch of an edit action over at
    most action_batches.MAX_TOKEN_BATCH objects, for a person to approve; one waiting request of the token, kept like every other call. An undo of a batch
    (batch_undo) and a batch of anything but an edit (batch_kind) are a person's at the page. Every call, refused or not, is charged to the token's and its
    person's rate (`limits`: api_v1.RateLimit, the one /api/v1 charges): past it, rate_limit before the set is read. A replay is kept as a line of its own
    (outcome replayed). {request, batch fields...}; else RequestRefused with its code."""
    from ontology_poc_generator import action_batches, object_actions
    from ontology_poc_generator.object_types import TypeRefused, _content, element_row, type_id
    from ontology_poc_generator.type_access import hidden_columns
    payload = payload if isinstance(payload, dict) else {}
    name = payload.get('action')
    reason = payload.get('reason')
    inputs = {'key': None, 'params': _pairs(payload.get('params')), 'reason': _scalar(reason) if reason is not None else None, 'object_set': _scalar(payload.get('object_set')),
              'mode': _scalar(payload.get('mode'))}
    fields = _fields('submit', payload, who, user, action=name, inputs=inputs)
    refuse = lambda code, status, message: _refuse(conn, fields, code, status, message)
    if limits is not None:
        from ontology_poc_generator.api_v1 import _askers   # api_v1 reads this module
        wait = limits.take(*_askers(user))
        if wait:
            retry = max(1, math.ceil(wait))
            refuse('rate_limit', 429, tr(f'请求太快了，请 {retry} 秒后再试', f'Too many requests. Try again in {retry} seconds'))
    if undo:
        refuse('batch_undo', 403, tr('令牌不能撤销批量：要由人在页面上提交撤销', 'A token cannot undo a batch: a person submits the undo at the page'))
    profile = _caller(conn, fields, payload, user, ('提交批量请求', 'submits a batch', 'request a batch'))
    object_actions.expire_old(conn)
    row = element_row(conn, object_actions.action_id(name)) if isinstance(name, str) and name.strip() else None
    if row is None or not row['element_id'].startswith('objaction:') or not object_actions.action_visible(conn, row, user):
        refuse('no_action', 404, tr('没有这个行为', 'There is no such action'))
    content = _content(row)
    fields.update(action=content['name'], action_id=row['element_id'], type_id=type_id(content['type']))
    if object_actions.kind_of(content) != 'edit':   # a delete, a create or a chain over a set is a person's at the page
        refuse('batch_kind', 403, tr('令牌只能请求改的批量：删除、新建和链要由人在页面上提交', 'A token may request a batch of a change action only: a delete, a create or a chain is submitted by a person at the page'))
    _in_scope(conn, fields, profile, content)
    _set_in_scope(conn, fields, profile, payload.get('object_set'), user)
    if isinstance(payload.get('params'), dict) and set(payload['params']) & hidden_columns(conn, fields['type_id'], user):
        refuse('hidden_column', 403, tr('请求里写了你看不到的列：不能引用你没有权限读的列', 'The request names a column you may not read: a column kept from you cannot be referenced'))
    limit = waiting_limit(conn)

    def inside(conn, batch_id):   # in the batch's own write: the count and the batch cannot both pass the limit when sent at once
        _tables(conn)
        waiting = _waiting(conn, fields['token_id']) - 1
        if waiting >= limit:
            raise _OverLimit(tr(f'这个令牌已经有 {waiting} 个请求在等批准，最多 {limit} 个：等人处理了再提交', f'This token already has {waiting} requests waiting for approval, and at most {limit} may wait: submit again once a person has dealt with some'))
        return {'request': _keep(conn, fields, 'waiting', batch=batch_id)}
    try:
        made = action_batches.submit(conn, payload, who, user, inside=inside)
    except _OverLimit as exc:
        refuse('rate_limit', 429, str(exc))
    except action_batches.BatchRefused as exc:
        refuse(exc.code or 'refused', exc.status, str(exc))
    except TypeRefused as exc:   # the set or the action as the explorer and the action's page read them
        refuse('object_set' if exc.status == 400 else 'no_action', exc.status, str(exc))
    if not made.get('replayed'):
        return made
    conn.execute('BEGIN IMMEDIATE')   # a replay writes no batch: the line that says it was asked again, and the action's log line
    try:
        request = _keep(conn, fields, 'replayed', batch=made['id'])
        from ontology_poc_generator.workspace_store import log_line
        signer = who or tr('未署名', 'unsigned')
        log_line(conn, signer, fields['action_id'], 'action_batch_replayed', after={'batch': made['id'], 'request': request, 'text': tr(
            f'{signer} 重放了批量 #{made["id"]} 的请求：没有写入新的东西', f'{signer} replayed the request of batch #{made["id"]}: nothing new was written')})
        conn.execute('COMMIT')
    except BaseException:
        conn.execute('ROLLBACK')
        raise
    return {**made, 'request': request}


def undo(conn, payload, who: str | None, user: dict | None) -> dict:
    """POST /api/workspace/actions/undo {id, reason?, profile?} with a token: the undo of an approved request asked by an agent, the same as its submit (kept,
    limited, through the same checks of who asks and of the profile's scope, never its owner's to approve), then every check a person's undo makes
    (object_actions.check_undo). {request, record, state: 'pending', undo_of}; else RequestRefused with its reason code."""
    from ontology_poc_generator import object_actions
    from ontology_poc_generator.object_types import TypeRefused, _content, element_row
    from ontology_poc_generator.type_access import hidden_columns
    payload = payload if isinstance(payload, dict) else {}
    given = payload.get('id')
    reason = payload.get('reason')
    inputs = {'key': None, 'params': None, 'reason': _scalar(reason) if reason is not None else None, 'undo_of': _scalar(given)}
    fields = _fields('undo', payload, who, user, inputs=inputs)
    refuse = lambda code, status, message, also=None: _refuse(conn, fields, code, status, message, also)
    profile = _caller(conn, fields, payload, user, ('提交撤销', 'undoes', 'request an undo'))
    object_actions.expire_old(conn)
    try:
        rec = object_actions._record(conn, given, user)   # the action one the requester may see
    except TypeRefused as exc:
        refuse('no_record', exc.status, str(exc))
    row = element_row(conn, rec['action_id'])
    content = _content(row)
    fields.update(action=content['name'], action_id=row['element_id'], type_id=rec['type_id'])
    _in_scope(conn, fields, profile, content)
    written = set(json.loads(rec['key_json'])) | set(json.loads(rec['before_json'])) | set(json.loads(rec['after_json']))
    if written & hidden_columns(conn, rec['type_id'], user):   # before the undo's own checks, whose words may quote a value
        refuse('hidden_column', 403, tr('这次撤销会写你看不到的列：不能经令牌撤销', 'This undo would write a column kept from you, so a token cannot ask for it'))
    try:
        planned = object_actions.check_undo(conn, rec, payload, who, user)
    except object_actions.SubmitRefused as no:
        if no.check == 'object':   # an object the requester may not read: said as no such request, its key not kept
            refuse('no_record', 404, tr('没有这条提交', 'There is no such submission'))
        inputs['key'] = _pairs(json.loads(rec['key_json']))
        refuse(no.check or 'refused', no.status, str(no), _refused_too(conn, who, rec['action_id'], str(no), {'op': 'undo', 'record': rec['id']}))
    except TypeRefused as exc:
        refuse('ambiguous_key', exc.status, str(exc))
    inputs['key'] = _pairs(planned['record']['key'])
    request, record = _wait(conn, fields, planned, who, user)
    return {'request': request, 'record': record, 'state': 'pending', 'undo_of': rec['id']}


# --- what the queue and the approval read ------------------------------------------------------------------------------------------------------------------

def agent_of(conn, record_id: int) -> dict | None:
    """{token, owner, profile} when this record is an agent's request: the token's label, its owner's name and the profile's name (None without one)."""
    if not _made(conn):
        return None
    row = conn.execute("SELECT token_label, who, profile_name FROM agent_request WHERE record_id = ? AND outcome = 'waiting' ORDER BY id LIMIT 1", (record_id,)).fetchone()
    return None if row is None else {'token': row[0], 'owner': row[1], 'profile': row[2]}


# --- the log as a reader reads it ---------------------------------------------------------------------------------------------------------------------------

def _lines(conn, where: str, args: tuple, order: str = 'id DESC', limit: int = LISTED) -> list[dict]:
    if not _made(conn):
        return []
    cursor = conn.execute(f'SELECT * FROM agent_request WHERE {where} ORDER BY {order} LIMIT {int(limit)}', args)
    names = [c[0] for c in cursor.description]
    return [dict(zip(names, r)) for r in cursor]


def _whose(user: dict | None) -> tuple[str, tuple]:
    """Which lines this reader may read: a token its own; a builder or an admin at the page all of them; a viewer their own."""
    if user is not None and user.get('token_id') is not None:
        return 'token_id = ?', (user['token_id'],)
    if user is None or user.get('role') in ('builder', 'admin'):
        return '1 = 1', ()
    return 'user_id = ?', (user.get('id'),)


def _cut(conn, line: dict, user: dict | None) -> tuple[bool, set]:
    """(every value hidden, the columns whose values are hidden) for this reader. On their own calls a row a rule keeps from them is not there, as it was not
    when they made them: a create on a key only such a row holds reads as one on a free key."""
    from ontology_poc_generator.object_actions import _find
    from ontology_poc_generator.object_types import _content, _visible, element_row
    from ontology_poc_generator.row_rules import keeps, restriction
    from ontology_poc_generator.type_access import hidden_columns
    from ontology_poc_generator.workspace_store import current_dataset
    if user is None or user.get('role') == 'admin':
        return False, set()
    type_row = element_row(conn, line['type_id']) if line['type_id'] else None
    own = (line['token_id'] is not None and line['token_id'] == user.get('token_id')) or (line['token_id'] is None and line['user_id'] == user.get('id'))
    if type_row is None:   # no action was known, or its type is gone: nothing says whose rows the inputs name
        return not own, set()
    if not _visible(conn, type_row, user):
        return True, set()
    inputs = json.loads(line['inputs_json'])
    limit = restriction(conn, type_row['element_id'], user)
    if limit is not None:
        key = inputs.get('key')
        if not isinstance(key, dict):
            return True, set()
        t = _content(type_row)
        dataset = current_dataset(conn, t['dataset'])
        found = _find(conn, t, dataset, key, ambiguous_as_missing=True) if dataset and set(key) == set(t['key']) else None
        if found is not None and not keeps(found, limit) and line['user_id'] is not None and line['user_id'] == user.get('id'):
            found = None   # their own call: a row kept from them is not there for them, as when they made it (check_submit, check_undo)
        params = inputs.get('params') if isinstance(inputs.get('params'), dict) else {}
        if not keeps(found if found is not None else {**params, **key}, limit):
            return True, set()
    return False, hidden_columns(conn, type_row['element_id'], user)


def _view(conn, line: dict, user: dict | None) -> dict:
    from ontology_poc_generator.object_types import element_row
    rec = conn.execute('SELECT state, decided_by, decided_at, note, why FROM action_record WHERE id = ?', (line['record_id'],)).fetchone() if line['record_id'] else None
    every, columns = _cut(conn, line, user)
    inputs = json.loads(line['inputs_json'])
    named = {c for part in ('key', 'params') if isinstance(inputs.get(part), dict) for c in inputs[part]}
    if every:
        shown = None
    elif columns:   # a column kept from the reader: its values left out, and the free text that might quote one
        shown = {part: {c: v for c, v in inputs[part].items() if c not in columns} if isinstance(inputs.get(part), dict) else inputs.get(part) for part in ('key', 'params')}
        shown['reason'] = None
        if 'undo_of' in inputs:
            shown['undo_of'] = inputs['undo_of']
    else:
        shown = inputs
    if isinstance(shown, dict) and shown.get('object_set') is not None:   # a batch's set: as its page shows it, to who may read every column, view and relation it names
        from ontology_poc_generator.action_batches import set_readable   # action_batches reads this module
        try:
            asked = json.loads(shown['object_set'])
        except (TypeError, ValueError):   # a set the log kept before it was checked: an int, a bool, text that is not JSON
            asked = None
        if not set_readable(conn, asked, user):
            shown = {k: v for k, v in shown.items() if k != 'object_set'}
    quiet = (every and line['type_id'] is not None) or bool(columns)   # a refusal before any action was known says no value: it is shown
    batch = conn.execute('SELECT state FROM action_batch WHERE id = ?', (line['batch_id'],)).fetchone() if line.get('batch_id') else None   # a batch's line: the batch's state
    now = rec[0] if rec is not None else batch[0] if batch is not None else None
    state = 'refused' if line['outcome'] == 'refused' else ('waiting' if now is None or now == 'pending' else now)
    return {'id': line['id'], 'at': line['at'], 'op': line['op'], 'who': line['who'], 'token': None if line['token_id'] is None else {'id': line['token_id'], 'label': line['token_label']},
            'profile': None if line['profile'] is None else {'id': line['profile'], 'name': line['profile_name'], 'version': line['profile_version']},
            'action': line['action'], 'action_gone': line['action_id'] is not None and element_row(conn, line['action_id']) is None,
            'inputs': shown, 'values_hidden': every or bool(named & columns), 'outcome': line['outcome'], 'code': line['code'],
            'reason': None if quiet else line['reason'], 'status': line['status'], 'record': line['record_id'], 'state': state,
            'decided_by': rec[1] if rec else None, 'decided_at': rec[2] if rec else None, 'approver': rec[1] if rec and rec[0] == 'approved' else None,
            'note': None if quiet or rec is None else rec[3], 'why': None if quiet or rec is None else rec[4]}


def listing(conn, user: dict | None) -> dict:
    """GET /api/workspace/agent-requests: the newest LISTED lines this reader may read, newest first, as they may read them."""
    from ontology_poc_generator.object_actions import expire_old
    expire_old(conn)
    where, args = _whose(user)
    conn.execute('BEGIN')   # one read: the lines, the records and the rows they are cut by
    try:
        out = {'requests': [_view(conn, line, user) for line in _lines(conn, where, args)], 'waiting_limit': waiting_limit(conn)}
    finally:
        conn.execute('COMMIT')
    return out


def one(conn, user: dict | None, given) -> dict:
    """GET /api/workspace/agent-requests/<id>: one line, when this reader may read it; RequestRefused 404 otherwise, the same for a line that is not there."""
    from ontology_poc_generator.object_actions import expire_old
    request = int(given) if isinstance(given, str) and given.isdigit() and len(given) < 12 else None
    expire_old(conn)
    where, args = _whose(user)
    conn.execute('BEGIN')
    try:
        found = _lines(conn, f'id = ? AND ({where})', (request, *args)) if request is not None else []
        view = _view(conn, found[0], user) if found else None
    finally:
        conn.execute('COMMIT')
    if view is None:
        raise RequestRefused(tr('没有这个请求', 'There is no such request'), 404, 'no_request', None)
    return view
