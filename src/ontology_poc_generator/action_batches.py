"""One edit or delete action over an object set: a batch (card actions-on-sets, gap P8).

A builder picks objects in the explorer (an explorer query: explorer.normalize_query) and submits one action over them with the same values for every object:
{action, object_set, params, reason, mode, idempotency_key?}. In one write (BEGIN IMMEDIATE) the set is read as the submitter's rows (explorer.select, through
reader_rows), frozen, and every object is checked as a single submit checks it (object_actions.check_submit, over one read of the dataset: key_index). Mode
'all' refuses the submit when any object fails a check, listing up to MAX_LISTED objects with their check codes; mode 'each' puts in the objects that pass and
keeps the rest with their codes (skipped). Each object that goes in is an ordinary pending record (a child: action_record.batch_id), with its own
'action_submitted' line; the batch has one 'action_batch_submitted' line. A batch never reads the set again: a person approves what was submitted.

Another builder approves the whole batch once (decide): the same guards as a single approval (not the submitter while two-person confirmation is on, never
the owner of the token that asked), the approver must be allowed to write the dataset (rights.may_write_dataset: the edit list of every type it backs,
403 with the code), and the approver must read every object, or they are refused in words that name no row and no count and the batch waits.
Then, in one write under the upload lock: the action, its type and the dataset still as submitted (the version is pinned, so no single object can drift while
the others stand) and every child's checks and order still holding; one new version of the dataset by key (an edit), or without the objects (a delete), or with
them put back (the undo of a delete); a write-back queued, an approved state, a line and a notice per child (as its own approval tells it: its conditions
read on its own row, to who may read that row); the batch's state. Anything that moved sends
the whole batch and every child to needs another look with one reason, and nothing is written. Withdraw and expiry (EXPIRE_DAYS) act on the whole batch; a
child is decided and withdrawn only through its batch. The undo of an approved batch is a new batch ('all') of each child's undo (object_actions.check_undo),
under one approval.

Idempotency: an idempotency_key (at most MAX_KEY characters) is unique per submitter and token. The same key with the same request gives back the batch it
made (replayed: true) and writes nothing; the same key with another request is a 409 (idempotency_conflict).

Who reads what: a batch, its line and its queue card are for a person who may read every object of it (the rule a chain's notice follows,
object_actions.chain_readable); anyone else reads only the child records and lines they may read one by one (record_view, the log's own rule). Limits: at most
MAX_BATCH objects for a person (MAX_TOKEN_BATCH for a token), MAX_PENDING batches waiting per submitter; a create or a chain is never run over a set."""
from __future__ import annotations

import hashlib
import json

from ontology_poc_generator.lang import tr
from ontology_poc_generator import object_actions as oa
from ontology_poc_generator import reader_rows
from ontology_poc_generator.accounts import two_person
from ontology_poc_generator.object_types import TypeRefused, _content, _visible, element_row, recheck_after_write
from ontology_poc_generator.rights import RightsRefused, refuse_dataset, withheld
from ontology_poc_generator.row_rules import conflict_with_actions, keeps, restriction
from ontology_poc_generator.type_access import hidden_columns
from ontology_poc_generator.workspace_store import _canonical, _key_of, apply_upload, carry_model_marks, current_dataset, dataset_records, log_line, now_text, plan_upload

MAX_BATCH = 1000
MAX_TOKEN_BATCH = 100
MAX_PENDING = 5
MAX_LISTED = 20
MAX_KEY = 64
MODES = ('all', 'each')
BATCH_KINDS = ('edit', 'delete')
LISTED_BATCHES = 20   # the newest batches an action's page shows


class BatchRefused(TypeRefused):
    """A batch refused: the reply carries its code (and, for failed checks, the objects and their codes)."""

    def __init__(self, message: str, status: int = 409, code: str = '', detail: dict | None = None):
        super().__init__(message, status, {'code': code, **(detail or {})})
        self.code = code


def _unsigned(who):
    return who or tr('未署名', 'unsigned')


def objects_en(n: int) -> str:
    """A count of objects in English: "1 object", "3 objects" (Chinese counts them as 个 alike)."""
    return f'{n} object' if n == 1 else f'{n} objects'


def _key_tuple(t: dict, key: dict) -> tuple:
    return tuple(_canonical(None if key.get(c) is None else str(key[c])) for c in t['key'])


# --- reading a batch -----------------------------------------------------------------------------------------------------------------------------------

def _row(conn, batch_id) -> dict | None:
    if not isinstance(batch_id, int) or isinstance(batch_id, bool):
        return None
    cursor = conn.execute('SELECT * FROM action_batch WHERE id = ?', (batch_id,))
    found = cursor.fetchone()
    return dict(zip([c[0] for c in cursor.description], found)) if found else None


def _children(conn, batch_id: int) -> list[dict]:
    return oa._records(conn, 'batch_id = ?', (batch_id,))[::-1]   # in the order they were made


def _objects(children: list[dict], skipped: list[dict]) -> list[dict]:
    """Every object a batch names, as (key, before, after): its children's and the ones it skipped."""
    return ([{'key': json.loads(c['key_json']), 'before': json.loads(c['before_json']), 'after': json.loads(c['after_json']), 'op': oa._op(c)} for c in children]
            + [{'key': s['key'], 'before': {}, 'after': {}, 'op': 'skipped'} for s in skipped])


def objects_readable(conn, type_row: dict | None, objects: list[dict], user: dict | None, index: dict | None = None) -> bool:
    """Whether this person may read every one of these objects (of one type), as they are now; an object not there (deleted, or not yet created), as the request
    holds it. `index`: key_index of the dataset over every row, when the caller has read it."""
    if type_row is None or not _visible(conn, type_row, user):
        return False
    limit = restriction(conn, type_row['element_id'], user)
    if limit is None:
        return True
    t = _content(type_row)
    if index is None:
        dataset = current_dataset(conn, t['dataset'])
        index = oa.key_index(conn, t, dataset) if dataset else {}
    for o in objects:
        found = index.get(_key_tuple(t, o['key']), [])
        if not keeps(found[0] if len(found) == 1 else {**o['before'], **o['after'], **o['key']}, limit):
            return False
    return True


def _readable(conn, batch: dict, user: dict | None, children: list[dict] | None = None) -> bool:
    action = element_row(conn, batch['action_id'])
    if action is None or not oa.action_visible(conn, action, user):
        return False
    children = _children(conn, batch['id']) if children is None else children
    return objects_readable(conn, element_row(conn, batch['type_id']), _objects(children, json.loads(batch['skipped_json'])), user)


def line_readable(conn, element: str, after: dict, user: dict | None) -> bool:
    """A log line of a batch (it names the batch) or of a refused batch (it names up to MAX_LISTED objects): for who may read every object it is about."""
    if after.get('batch') is not None:
        batch = _row(conn, after['batch'])
        return batch is not None and _readable(conn, batch, user)
    action = element_row(conn, element)
    if action is None:
        return False
    keys = after.get('keys') or []
    if not isinstance(keys, list) or not all(isinstance(k, dict) for k in keys):
        return False
    if after.get('failed_count', len(keys)) != len(keys) and restriction(conn, oa.type_id(_content(action)['type']), user) is not None:   # objects it does not name
        return False
    return objects_readable(
        conn, element_row(conn, oa.type_id(_content(action)['type'])), [{'key': k, 'before': {}, 'after': {}} for k in keys], user)


def set_readable(conn, query, user: dict | None) -> bool:
    """Whether this person may read a stored object set as its submitter wrote it: every column its filters and its search read, its view, its pivot's
    relation and start, and row numbers (the submitter's numbering) only when no row rule limits them on the type. Anyone else is shown the objects alone."""
    from ontology_poc_generator import explorer   # the explorer reads this module's neighbours
    if user is None or user.get('role') == 'admin':
        return True
    if not isinstance(query, dict) or not isinstance(query.get('type'), str):
        return False
    filters, view, pivot = query.get('filters') or [], query.get('view'), query.get('pivot')
    if not isinstance(filters, list) or not isinstance(view or '', str) or not (pivot is None or pivot == '' or isinstance(pivot, dict)):   # a set kept as it was sent, before it was checked
        return False
    if pivot and not isinstance(pivot.get('relation'), str):
        return False
    type_row = element_row(conn, oa.type_id(query['type']))
    if type_row is None or not _visible(conn, type_row, user):
        return False
    hidden = hidden_columns(conn, type_row['element_id'], user)
    columns = {p['column'] for p in _content(type_row)['properties']}
    if any(not isinstance(f, dict) or not isinstance(f.get('field'), str) or f['field'] not in columns or f['field'] in hidden for f in filters):
        return False
    if query.get('search') and hidden:   # a word may match a column kept from them
        return False
    if query.get('rows') is not None and restriction(conn, type_row['element_id'], user) is not None:
        return False
    if query.get('view'):
        found = element_row(conn, explorer.view_id(query['view']))
        if found is None or not explorer.view_visible(conn, found, user):
            return False
    if pivot:
        found = element_row(conn, explorer.relation_id(pivot.get('relation')))
        return found is not None and explorer._relation_visible(conn, found, user) and set_readable(conn, pivot.get('source'), user)
    return True


def view(conn, batch: dict, user: dict | None, children: list[dict] | None = None) -> dict:
    """A batch as a page shows it (the caller has checked that this person may read it)."""
    children = _children(conn, batch['id']) if children is None else children
    action = element_row(conn, batch['action_id'])
    type_row = element_row(conn, batch['type_id'])
    t = _content(type_row)
    hidden = hidden_columns(conn, type_row['element_id'], user) if user is not None else set()
    cut = lambda values: {c: v for c, v in oa._of_type(t, values).items() if c not in hidden}
    dataset = current_dataset(conn, batch['dataset'])
    same_person = user is not None and batch['submitted_by_user_id'] is not None and user['id'] == batch['submitted_by_user_id']
    by_token = batch['token_id'] is not None
    pending = batch['state'] == 'pending'
    stored = json.loads(batch['set_json'])
    shown = {'set': stored, 'set_versions': json.loads(batch['set_versions_json'])} if set_readable(conn, stored, user) else {}   # else the objects alone
    return {'id': batch['id'], 'action': _content(action)['name'], 'type': t['english_name'], 'type_name': t['name'], 'kind': batch['op'], 'mode': batch['mode'],
            'state': batch['state'], 'count': batch['count'], **shown,
            'params': json.loads(batch['params_json']), 'reason': batch['reason'],
            'objects': [{'record': c['id'], 'key': json.loads(c['key_json']), 'state': c['state'], 'before': cut(json.loads(c['before_json'])), 'after': cut(json.loads(c['after_json']))} for c in children],
            'skipped': json.loads(batch['skipped_json']), 'dataset': batch['dataset'], 'dataset_version': batch['dataset_version'],
            'dataset_now': dataset['version'] if dataset else None, 'stale': pending and (dataset is None or dataset['version'] != batch['dataset_version']),
            'submitted_by': batch['submitted_by'], 'submitted_at': batch['submitted_at'], 'decided_by': batch['decided_by'], 'decided_at': batch['decided_at'],
            'note': batch['note'], 'why': batch['why'], 'new_version': batch['new_version'], 'undo_of': batch['undo_of'],
            'can_decide': pending and user is not None and user['role'] != 'viewer' and not (same_person and (two_person(conn)['active'] or by_token)),
            'can_withdraw': batch['state'] in ('pending', 'needs_look') and same_person,
            'can_undo': batch['state'] == 'approved' and user is not None and user['role'] != 'viewer' and _undone_by(conn, batch['id']) is None,
            **({'agent': True} if by_token else {})}


def _batch(conn, batch_id, user: dict | None) -> dict:
    """The batch, when this person may see its action; else 404 (as for a record)."""
    batch = _row(conn, batch_id)
    action = element_row(conn, batch['action_id']) if batch else None
    if action is None or not oa.action_visible(conn, action, user):
        raise TypeRefused(tr('没有这个批量', 'There is no such batch'), 404)
    return batch


def _read_back(conn, batch_id: int, user: dict | None, **more) -> dict:
    """The batch as read after its write (D-3)."""
    batch = _row(conn, batch_id)
    return {**view(conn, batch, user), **more}


def _one_read(fn):
    """A listing reads in one read transaction, so every statement of it sees the same version of the file; a caller already in one keeps its own."""
    def read(conn, *args, **kwargs):
        if conn.in_transaction:
            return fn(conn, *args, **kwargs)
        conn.execute('BEGIN')
        try:
            return fn(conn, *args, **kwargs)
        finally:
            if conn.in_transaction:
                conn.execute('COMMIT')
    read.__doc__ = fn.__doc__
    return read


@_one_read
def batches_of(conn, action: dict, user: dict | None) -> list[dict]:
    """The newest batches of an action that this person may read every object of."""
    out = []
    for batch in [b for b in (_row(conn, i) for (i,) in conn.execute('SELECT id FROM action_batch WHERE action_id = ? ORDER BY id DESC LIMIT ?', (action['element_id'], LISTED_BATCHES)))]:
        children = _children(conn, batch['id'])
        if _readable(conn, batch, user, children):
            out.append(view(conn, batch, user, children))
    return out


@_one_read
def open_batches(conn, user: dict | None) -> list[dict]:
    """The batches waiting for a person's look (pending, or needs another look) that they may read every object of, newest first."""
    if user is not None and user['role'] == 'viewer':
        return []
    out = []
    for (batch_id,) in conn.execute("SELECT id FROM action_batch WHERE state IN ('pending', 'needs_look') ORDER BY id DESC").fetchall():
        batch = _row(conn, batch_id)
        children = _children(conn, batch_id)
        if _readable(conn, batch, user, children):
            out.append(view(conn, batch, user, children))
    return out


def _undone_by(conn, batch_id: int) -> int | None:
    found = conn.execute("SELECT id FROM action_batch WHERE undo_of = ? AND state IN ('pending', 'needs_look', 'approved') ORDER BY id DESC LIMIT 1", (batch_id,)).fetchone()
    return found[0] if found else None


# --- writes --------------------------------------------------------------------------------------------------------------------------------------------

def _line(conn, who, batch: dict, change: str, text: str, **more) -> None:
    log_line(conn, _unsigned(who), batch['action_id'], change, after={'batch': batch['id'], 'text': text, **more})


def _insert_batch(conn, fields: dict) -> int:
    columns = list(fields)
    return conn.execute(f'INSERT INTO action_batch({", ".join(columns)}) VALUES ({", ".join("?" * len(columns))})', [fields[c] for c in columns]).lastrowid


def _refused(conn, who, element_id: str, message: str, attempt: dict, failed: list[dict], status: int, code: str):
    """The refused batch on the action's log (one line, naming up to MAX_LISTED objects with their codes), then the refusal. The line names the objects that
    failed and how many, never how many the set held: a reader a row rule limits reads it only when it names every failed object and each is one of theirs
    (line_readable), and the set's other objects may be rows kept from them."""
    listed = failed[:MAX_LISTED]
    said = tr(f'{len(failed)} 个对象没有通过检查，什么都没有提交', f'{objects_en(len(failed))} did not pass the checks, so nothing was submitted')
    conn.execute('BEGIN IMMEDIATE')
    try:
        log_line(conn, _unsigned(who), element_id, 'action_refused', after={'record': None, 'keys': [f['key'] for f in listed], 'failed': listed, 'failed_count': len(failed),
                                                                            'reason': said, 'attempt': attempt,
                                                                            'text': tr(f'{_unsigned(who)} 的批量提交被拒：{said}', f'{_unsigned(who)}: batch submit refused: {said}')})
        conn.execute('COMMIT')
    except BaseException:
        conn.execute('ROLLBACK')
        raise
    raise BatchRefused(message, status, code, {'failed': listed, 'failed_count': len(failed)})


def _request_hash(content: dict, query: dict, params, reason: str, mode: str) -> str:
    return hashlib.sha256(json.dumps({'action': content['name'], 'object_set': query, 'params': params, 'reason': reason, 'mode': mode}, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def submit(conn, payload, who: str | None, user: dict | None, inside=None) -> dict:
    """POST /api/workspace/actions/batch: see the module's words. The batch as read back, with replayed: true for a replay. `inside(conn, batch_id)`: run in the
    submit's write once the batch is in it (an agent's request keeps its line there, and may stop the write by raising: agent_requests.submit_batch)."""
    from ontology_poc_generator.explorer import normalize_query, select_some   # the explorer reads this module's neighbours
    payload = payload if isinstance(payload, dict) else {}
    row = oa._action_row(conn, payload.get('action'), user)
    content = _content(row)
    kind = oa.kind_of(content)
    if kind not in BATCH_KINDS:
        raise BatchRefused(tr('批量只运行改和删除的行为：新建和链一次只做一个对象', 'A batch runs only change and delete actions: a create or a chain is done one object at a time'), 400, 'batch_kind')
    mode = payload.get('mode') or 'all'
    if mode not in MODES:
        raise BatchRefused(tr('mode 只能是 all（有一个不行就都不提交）或 each（能提交的提交，其余列出来）', 'mode must be all (if one object fails, none is submitted) or each (the ones that pass go in, the rest are listed)'), 400, 'mode')
    key = payload.get('idempotency_key')
    if key is not None and (not isinstance(key, str) or not key.strip() or len(key) > MAX_KEY or '\n' in key):
        raise BatchRefused(tr(f'idempotency_key 要写 1 到 {MAX_KEY} 个字，不能换行', f'idempotency_key must be 1 to {MAX_KEY} characters, on one line'), 400, 'idempotency_key')
    query = normalize_query(payload.get('object_set'))
    if query['type'] != content['type']:
        raise BatchRefused(tr('对象集要是这个行为的对象类型', 'The object set must be of the action\'s object type'), 400, 'object_set')
    params, reason = payload.get('params'), oa._reason(payload)
    wanted = _request_hash(content, query, params, reason, mode)
    token = (user or {}).get('token_id')
    most = MAX_TOKEN_BATCH if token is not None else MAX_BATCH
    mine = ((user or {}).get('id'), token)
    attempt = {'op': 'submit', 'object_set': query, 'params': params, 'mode': mode}
    failed, done = [], None
    conn.execute('BEGIN IMMEDIATE')   # the set is read, checked and frozen in the submit's one write
    try:
        if key is not None:
            found = conn.execute('SELECT id, request_hash FROM action_batch WHERE submitted_by_user_id IS ? AND token_id IS ? AND idempotency_key = ?', (*mine, key)).fetchone()
            if found is not None:
                done = ('replay', found) if found[1] == wanted else ('conflict', None)
        if done is None:
            waiting = conn.execute("SELECT COUNT(*) FROM action_batch WHERE submitted_by_user_id IS ? AND state = 'pending'", (mine[0],)).fetchone()[0]
            if waiting >= MAX_PENDING:
                done = ('pending', waiting)
        if done is None:
            t = _content(element_row(conn, oa.type_id(content['type'])))
            seen: dict = {}

            def enough(rows):   # one object per key, as every key is resolved: read up to the first key past the cap, no further
                r = rows[-1]['rec']
                seen.setdefault(_key_tuple(t, r), {c: r.get(c) for c in t['key']})
                return len(seen) > most
            got = select_some(conn, user, query, enough)   # the submitter's rows (reader_rows): a row kept from them is not in their set
            keys = list(seen.values())
            if len(keys) > most:
                done = ('too_many', most)
            elif not keys:
                done = ('empty', 0)
        if done is None:
            dataset = current_dataset(conn, t['dataset'])
            index = oa.key_index(conn, t, dataset, user)   # one read of the dataset for every object's checks
            planned = []
            for k in keys:
                try:
                    planned.append(oa.check_submit(conn, row, {'action': content['name'], 'key': k, 'params': params, 'reason': payload.get('reason')}, who, user, index=index))
                except oa.SubmitRefused as no:
                    failed.append({'key': k, 'code': no.check or 'refused'})
                except TypeRefused:   # more than one row holds the key
                    failed.append({'key': k, 'code': 'ambiguous_key'})
            if (failed and mode == 'all') or not planned:
                done = ('checks', len(keys))
        if done is not None:
            conn.execute('ROLLBACK')
        else:
            versions = {e: element_row(conn, e)['version'] for e in dict.fromkeys(got['used']) if element_row(conn, e)}
            skipped = {}
            for f in failed:
                skipped[f['code']] = skipped.get(f['code'], 0) + 1
            batch_id = _insert_batch(conn, {
                'action_id': row['element_id'], 'action_version': row['version'], 'type_id': oa.type_id(content['type']), 'op': kind, 'mode': mode, 'set_json': json.dumps(query, ensure_ascii=False),
                'set_versions_json': json.dumps(versions, ensure_ascii=False), 'dataset': dataset['name'], 'dataset_version': dataset['version'],
                'params_json': json.dumps(params if params is not None else {}, ensure_ascii=False), 'reason': reason, 'count': len(planned), 'skipped_json': json.dumps(failed, ensure_ascii=False),
                'state': 'pending', 'submitted_by': who, 'submitted_by_user_id': mine[0], 'submitted_at': now_text(), 'token_id': token, 'idempotency_key': key, 'request_hash': wanted})
            for p in planned:
                record = oa.insert_record(conn, p['record'], who, user, {**p['log'], 'batch': batch_id})
                conn.execute('UPDATE action_record SET batch_id = ? WHERE id = ?', (batch_id, record))
            said = tr(f'，跳过 {len(failed)} 个', f', {len(failed)} skipped') if failed else ''
            _line(conn, who, {'id': batch_id, 'action_id': row['element_id']}, 'action_batch_submitted',
                  tr(f'{_unsigned(who)} 提交批量 #{batch_id}“{content["name"]}”：{len(planned)} 个对象{said}', f'{_unsigned(who)} submitted batch #{batch_id} "{content["name"]}": {objects_en(len(planned))}{said}')
                  + (tr(f'（{reason}）', f' ({reason})') if reason else ''),
                  mode=mode, set=query, versions=versions, count=len(planned), skipped=skipped, dataset_version=dataset['version'],
                  **({'idempotency': hashlib.sha256(key.encode()).hexdigest()[:16]} if key is not None else {}))
            more = inside(conn, batch_id) if inside else None
            conn.execute('COMMIT')
            if more:
                return _read_back(conn, batch_id, user, **more)
            return _read_back(conn, batch_id, user)
    except BaseException:
        if conn.in_transaction:
            conn.execute('ROLLBACK')
        raise
    what, value = done
    if what == 'replay':
        return _read_back_if_readable(conn, value[0], user, replayed=True)
    if what == 'conflict':
        raise BatchRefused(tr('这个 idempotency_key 已经用在另一个请求上：同一个键只能重放同一个请求', 'This idempotency_key was already used for another request: a key replays only the same request'), 409, 'idempotency_conflict')
    if what == 'pending':
        raise BatchRefused(tr(f'你已经有 {value} 个批量在等批准，最多 {MAX_PENDING} 个：等人处理了再提交', f'You already have {value} batches waiting for approval, and at most {MAX_PENDING} may wait: submit again once a person has dealt with some'), 409, 'pending_batches')
    if what == 'too_many':
        raise BatchRefused(tr(f'这个对象集有 {value} 个以上的对象，一个批量最多 {most} 个：请缩小对象集', f'This object set holds more than {objects_en(value)}, and a batch takes at most {most}: narrow the set'), 413, 'too_many')
    if what == 'empty':
        raise BatchRefused(tr('这个对象集里没有对象', 'This object set holds no objects'), 400, 'empty')
    message = tr(f'{len(failed)} 个对象没有通过检查（共 {value} 个），什么都没有提交', f'{len(failed)} of {objects_en(value)} did not pass the checks, so nothing was submitted')
    _refused(conn, who, row['element_id'], message, attempt, failed, 409, 'checks')


def _guards(conn, batch: dict, decision: str, user: dict | None, refuse) -> None:
    """What every decision on a batch checks first, as a single approval does (object_actions.decide)."""
    if batch['state'] != 'pending' and not (batch['state'] == 'needs_look' and decision == 'reject'):
        raise TypeRefused(tr('这个批量已经处理过了，不能再批准或驳回', 'This batch has already been handled and cannot be decided again'), 409)
    if user is not None and user['role'] == 'viewer':
        refuse(tr('查看者不能批准或驳回', 'A viewer cannot approve or reject'), 403)
    if two_person(conn)['active'] and user is not None and batch['submitted_by_user_id'] == user['id']:
        refuse(tr('这个批量是你自己提交的，要另一位建设者来批准或驳回；想收回可以撤回', 'You submitted this batch yourself, so another builder must approve or reject it. To take it back, withdraw it'), 403)
    if user is not None and batch['submitted_by_user_id'] == user['id'] and batch['token_id'] is not None:
        refuse(tr('这个批量是智能体用你的令牌提交的，要另一位建设者来批准或驳回；想收回可以撤回', 'An agent submitted this batch with your token, so another builder must approve or reject it. To take it back, withdraw it'), 403)


def _unreadable() -> str:
    """Why an approver who cannot read every object of a batch is refused: the same words whatever the objects, and no key, value or count of them."""
    return tr('这个批量碰到你不能读的对象：要由能读到其中每个对象的建设者来批准或驳回', 'This batch touches objects you may not read: a builder who may read every one of them must approve or reject it')


class _Moved(Exception):
    """Inside the approval's write: something the batch stands on moved (str(): why); the whole batch goes to needs another look."""


def _set_all(conn, batch: dict, children: list[dict], state: str, who, user, note, why, change: str, child_text, batch_text: str, **more) -> None:
    """Every child's state and line, then the batch's, as one write; 409 when the batch was handled in between."""
    conn.execute('BEGIN IMMEDIATE')
    try:
        _set_inside(conn, batch, children, state, who, user, note, why, change, child_text, batch_text, **more)
        conn.execute('COMMIT')
    except BaseException:
        conn.execute('ROLLBACK')
        raise


def _set_inside(conn, batch: dict, children: list[dict], state: str, who, user, note, why, change: str, child_text, batch_text: str, new_version: int | None = None, **more) -> None:
    if state in ('approved', 'rejected'):   # a decision: a custom role that withdrew decide_actions makes none (withdrawn, needs another look: no decider)
        withheld('decide_actions')
    for c in children:
        if c['state'] in ('pending', 'needs_look'):
            oa._write_state(conn, c, state, who, user, note, why, change, child_text(c), new_version)
    if conn.execute('UPDATE action_batch SET state = ?, decided_by = ?, decided_by_user_id = ?, decided_at = ?, note = ?, why = ?, new_version = ? WHERE id = ? AND state IN (?, ?)',
                    (state, who, (user or {}).get('id'), now_text(), note, why, new_version, batch['id'], 'pending', 'needs_look')).rowcount != 1:
        raise TypeRefused(tr('这个批量在你看过之后被处理了，请刷新', 'This batch was handled after you looked. Refresh'), 409)
    _line(conn, who, batch, f'action_batch_{state}', batch_text, count=batch['count'], decided_by=who, why=why, version=new_version, **more)


def decide(conn, payload, who: str | None, user: dict | None) -> dict:
    """POST /api/workspace/actions/batch/decide {id, decision: approve | reject, note?}: see the module's words. The batch as read back."""
    payload = payload if isinstance(payload, dict) else {}
    oa.expire_old(conn)
    batch = _batch(conn, payload.get('id'), user)
    decision, note = payload.get('decision'), payload.get('note')
    note = note.strip() if isinstance(note, str) else ''
    if decision not in ('approve', 'reject') or len(note) > oa.MAX_REASON or '\n' in note:
        raise TypeRefused(tr(f'要写 approve 或 reject，说明最多 {oa.MAX_REASON} 个字，不能换行', f'Write approve or reject; a note is at most {oa.MAX_REASON} characters, on one line'))
    attempt = {'op': 'approve' if decision == 'approve' else 'reject', 'batch': batch['id']}
    withheld('decide_actions')   # the function's own check, whatever route reached it (and again inside each write)

    def refuse(message, status=409):
        conn.execute('BEGIN IMMEDIATE')
        try:
            log_line(conn, _unsigned(who), batch['action_id'], 'action_refused', after={'batch': batch['id'], 'record': None, 'reason': message, 'attempt': attempt,
                                                                                      'text': tr(f'{_unsigned(who)} 对批量 #{batch["id"]} 的操作被拒：{message}', f'{_unsigned(who)}: {attempt["op"]} of batch #{batch["id"]} refused: {message}')})
            conn.execute('COMMIT')
        except BaseException:
            conn.execute('ROLLBACK')
            raise
        raise TypeRefused(message, status)
    _guards(conn, batch, decision, user, refuse)
    action = element_row(conn, batch['action_id'])
    content = _content(action)
    type_row = element_row(conn, batch['type_id'])
    t = _content(type_row)
    children = _children(conn, batch['id'])
    dataset = current_dataset(conn, batch['dataset'])
    every = oa.key_index(conn, t, dataset) if dataset else {}   # every row: what the approval stands on
    if not objects_readable(conn, type_row, _objects(children, json.loads(batch['skipped_json'])), user, every):
        raise TypeRefused(_unreadable(), 403)   # no line: a line would be read by those who read every object, and say nothing they do not know
    op = batch['op'] if batch['undo_of'] is None else oa._op(children[0]) if children else batch['op']
    if decision == 'approve' and op == 'create' and restriction(conn, type_row['element_id'], user) is not None:   # O6: a create is approved against every row
        refuse(tr('行规则只让你看到这里的一部分行：会新建对象的批量要对照全部的行来批准，要由不受行规则限制的建设者或管理员批准；你可以驳回',
                  'A row rule lets you read only some of the rows here: a batch that creates objects is approved against every row, so a builder or an admin no row rule limits must approve it. You may reject it'), 403)
    shown = lambda c: oa._object_text(t, json.loads(c['key_json']))
    if decision == 'reject':
        _set_all(conn, batch, children, 'rejected', who, user, note, None, 'action_rejected',
                 lambda c: tr(f'{who} 驳回了 #{c["id"]}（{c["submitted_by"]} 提交）：{shown(c)}', f'{who} rejected #{c["id"]} (submitted by {c["submitted_by"]}): {shown(c)}') + (tr(f'，{note}', f', {note}') if note else ''),
                 tr(f'{_unsigned(who)} 驳回了批量 #{batch["id"]}（{batch["submitted_by"]} 提交）：{batch["count"]} 个对象', f'{_unsigned(who)} rejected batch #{batch["id"]} (submitted by {batch["submitted_by"]}): {objects_en(batch["count"])}') + (tr(f'，{note}', f', {note}') if note else ''))
        return _read_back(conn, batch['id'], user)
    refuse_dataset(conn, user, [batch['dataset']], BatchRefused, code=lambda code: code)   # the approver writes the rows: the edit list of every type on the dataset (rights.may_write_dataset)
    if action['state'] != 'confirmed':
        refuse(tr(f'这个行为现在{oa.STATE_WORDS.get(action["state"], action["state"])}，不能批准：先让它回到已确认', f'This action {oa.STATE_WORDS.get(action["state"], action["state"])}, so this cannot be approved: get it confirmed again first'))
    if type_row['state'] != 'confirmed':
        refuse(tr(f'“{t["name"]}”现在不是已确认的状态，不能批准', f'"{t["name"]}" is not confirmed now, so this cannot be approved'))
    if op == 'edit':
        clash = conflict_with_actions(conn, batch['type_id'], content['properties'])
        if clash:
            refuse(clash)
    return _approve(conn, batch, children, action, content, type_row, t, op, who, user, note)


def _approve(conn, batch: dict, children: list[dict], action: dict, content: dict, type_row: dict, t: dict, op: str, who, user, note: str) -> dict:
    signer = _unsigned(who)
    planned, mailed = [], 0
    conn.execute('BEGIN IMMEDIATE')   # one write: the new version, every child's state, the write-backs, the notice and the batch's state (the caller holds the upload lock)
    try:
        withheld('decide_actions')   # the approver's custom role, inside the write: nothing of it is kept when refused
        refuse_dataset(conn, user, [batch['dataset']], BatchRefused, code=lambda code: code)   # again under the lock: an edit list set since decide looked holds
        dataset = current_dataset(conn, batch['dataset'])
        moved = []
        if action['version'] != batch['action_version']:
            moved.append(tr('行为定义在提交后变了，现在的定义不是提交时的那一版', 'the action definition changed after the submission'))
        if dataset is None:
            moved.append(tr(f'数据集“{batch["dataset"]}”已经不在了', f'the dataset "{batch["dataset"]}" is gone'))
        elif dataset['version'] != batch['dataset_version']:
            moved.append(tr(f'{dataset["name"]} 现在是第 {dataset["version"]} 版，提交时读的是第 {batch["dataset_version"]} 版', f'{dataset["name"]} is now version {dataset["version"]}; the submission read version {batch["dataset_version"]}'))
        if moved:
            raise _Moved(tr('；', '; ').join(moved))
        every = oa.key_index(conn, t, dataset)
        for c in children:
            key, before, after = json.loads(c['key_json']), json.loads(c['before_json']), json.loads(c['after_json'])
            shown = oa._object_text(t, key)
            found = every.get(_key_tuple(t, key), [])
            if len(found) > 1:   # the key check no longer holds: as a single approval, a row the submitter may not read is told to the approver only (O5)
                if any(not oa._may_read(conn, type_row, r, user) for r in found):
                    raise TypeRefused(_unreadable(), 403)
                if any(oa._kept_from_submitter(conn, c, type_row, r) for r in found):
                    raise _Held(tr(f'{shown} 的主键现在不止一行有，其中有提交人看不到的行', f'{shown}: more than one row holds its key now, one of them a row the submitter cannot read'), c)
                raise _Moved(tr(f'{shown} 的主键现在不止一行有', f'{shown}: more than one row holds its key now'))
            found = found[0] if found else None
            if op == 'create':
                if found is not None:
                    if oa._kept_from_submitter(conn, c, type_row, found):   # O5: told to the approver only; the batch waits for their rejection
                        raise _Held(tr(f'{shown} 的主键被一行提交人看不到的数据占着', f'{shown}: its key is held by a row the submitter cannot read'), c)
                    raise _Moved(tr(f'{shown} 提交后已经有了：新建不会改写它', f'{shown} exists now, since the submission: create does not overwrite it'))
                written = after
            else:
                if found is None:
                    raise _Moved(tr(f'{shown} 已经不在数据里了', f'{shown} is no longer in the data'))
                drift = oa._moved(conn, t, list(before) if op == 'edit' else list(dict.fromkeys([*before, *found])), before, found, tr('提交时', 'when submitted'))
                if drift:
                    raise _Moved(tr('；', '; ').join(drift))
                unmet = oa.order_failed(conn, content, t['key'], found) if c.get('undo_of') is None else None
                if unmet is not None:
                    raise _Moved(oa._order_text(unmet, shown))
                written = {}
                if op == 'edit':
                    written, wrong = oa._check_values(conn, content, t, after)
                    if wrong:
                        raise _Moved(tr(f'{shown} 现在写不进去：{wrong}', f'{shown} cannot be written now: {wrong}'))
            row_now = {**written, **key} if op == 'create' else found if op == 'delete' else {**found, **written}
            planned.append((c, key, before, after, found, written, row_now))
        if op == 'delete':
            gone = {_key_tuple(t, key) for _, key, *_ in planned}
            rows = [r for r in dataset_records(conn, dataset, reader_rows.whole_marker(dataset, 'write')) if _key_of(r, t['key']) not in gone]   # every other row
            plan = plan_upload(conn, dataset['name'], rows, mode='overwrite')
        else:
            rows = [{**{k: (found or key)[k] for k in t['key']}, **written} for _, key, _, _, found, written, _ in planned]
            plan = plan_upload(conn, dataset['name'], rows, mode='update_by_key', key_columns=t['key'])
            if op == 'create' and plan['changes'].get('added') != len(planned):
                raise ValueError(tr('新对象没有全部加进去', 'not every new object was added'))
        one = len(planned) == 1
        plan['changes'] = {**plan['changes'], 'action': {'id': content['name'], **({'record': planned[0][0]['id']} if one else {}), **({'kind': op} if op != 'edit' else {}),
                                                          'submitted_by': batch['submitted_by'], 'approved_by': who, 'batch': batch['id'], 'records': len(planned)}}
        done = apply_upload(conn, plan, signer, origin=f'action:{content["name"]}')
        if not done['created']:
            raise ValueError(tr('写入没有改变任何数据', 'The write changed no data'))
        version = done['dataset']['version']
        carry_model_marks(conn, done['dataset'], [dataset], signer)   # a column that held what a model wrote still does (D-1)
        from ontology_poc_generator.writeback import queue as queue_writeback   # in this write: a write that fails queues nothing; one send per object, after the commit
        for c, key, before, after, found, written, row_now in planned:
            queue_writeback(conn, action, c, row_now, version, who, user)
            what = oa.approved_what(conn, op, content, t, oa._object_text(t, key), before, after, found, row_now)
            oa._write_state(conn, c, 'approved', who, user, note, None, 'action_approved',
                            tr(f'{who} 批准了 #{c["id"]}（{c["submitted_by"]} 提交）：{what}；{dataset["name"]} 有了第 {version} 版', f'{who} approved #{c["id"]} (submitted by {c["submitted_by"]}): {what}; {dataset["name"]} now has version {version}'), version)
        from ontology_poc_generator.notices import counts_readable, deliver, email_queued, spec_of   # notices reads this module's records
        mailed = 0
        for c, key, before, after, found, written, row_now in planned:   # each object told as its own approval tells it: its conditions on its row, to who may read it
            what = oa.approved_what(conn, op, content, t, oa._object_text(t, key), before, after, found, row_now)
            deliver(conn, action, c['id'], row_now, lambda what=what, c=c: tr(f'“{content["name"]}”：{what}（{c["submitted_by"]} 提交，{who} 批准）',
                                                                            f'"{content["name"]}": {what} (submitted by {c["submitted_by"]}, approved by {who})'),
                    user, columns=oa._named_columns(content, t, row_now if op != 'delete' else found))
            mailed += email_queued(conn, c['id'])
        queued = mailed if counts_readable(conn, t['english_name'], spec_of(conn, action['element_id']), user) else None
        if conn.execute("UPDATE action_batch SET state = 'approved', decided_by = ?, decided_by_user_id = ?, decided_at = ?, note = ?, new_version = ? WHERE id = ? AND state = 'pending'",
                        (who, (user or {}).get('id'), now_text(), note, version, batch['id'])).rowcount != 1:
            raise TypeRefused(tr('这个批量在你看过之后被处理了，请刷新', 'This batch was handled after you looked. Refresh'), 409)
        _line(conn, who, batch, 'action_batch_approved', tr(f'{signer} 批准了批量 #{batch["id"]}（{batch["submitted_by"]} 提交）：{len(planned)} 个对象；{dataset["name"]} 有了第 {version} 版',
                                                            f'{signer} approved batch #{batch["id"]} (submitted by {batch["submitted_by"]}): {objects_en(len(planned))}; {dataset["name"]} now has version {version}'),
              count=len(planned), decided_by=who, version=version)
        conn.execute('COMMIT')
    except _Moved as exc:
        conn.execute('ROLLBACK')
        why = tr(f'数据在提交后变了：{exc}；整个批量都没有写入', f'The data changed after the submission: {exc}; nothing in the batch was written')
        _set_all(conn, batch, children, 'needs_look', who, user, note, why, 'action_needs_look', lambda c: tr(f'{who} 要批准 #{c["id"]}，但{why}', f'{who} tried to approve #{c["id"]}, but {why}'),
                 tr(f'{signer} 要批准批量 #{batch["id"]}，但{why}', f'{signer} tried to approve batch #{batch["id"]}, but {why}'))
        return _read_back(conn, batch['id'], user)
    except _Held as exc:
        conn.execute('ROLLBACK')
        oa._held(conn, exc.child, who, user, str(exc))   # raises 409 to the approver; an admin-only line; the batch waits for their rejection
    except (TypeRefused, RightsRefused):   # a refusal of this person (their custom role): the batch stays as it was, not sent back as a failed write
        conn.execute('ROLLBACK')
        raise
    except ValueError as exc:
        conn.execute('ROLLBACK')
        why = tr(f'写入失败：{exc}；整个批量都没有写入', f'The write failed: {exc}; nothing in the batch was written')
        _set_all(conn, batch, children, 'needs_look', who, user, note, why, 'action_failed', lambda c: tr(f'{who} 批准 #{c["id"]} 失败：{why}', f'{who} approved #{c["id"]} but it failed: {why}'),
                 tr(f'{signer} 批准批量 #{batch["id"]} 失败：{why}', f'{signer} approved batch #{batch["id"]} but it failed: {why}'))
        raise TypeRefused(why, 409) from None
    except BaseException:
        conn.execute('ROLLBACK')
        raise
    from ontology_poc_generator import notice_email
    if mailed:   # sent by the service's sender after the commit, outside the lock
        notice_email.wake(conn)
    problem = recheck_after_write(conn, dataset['name'], signer)   # once, as after an upload, once the version stands
    return _read_back(conn, batch['id'], user, recheck_error=problem, email_queued=queued)


class _Held(Exception):
    """O5 inside the approval: a key a create would take is held by a row the submitter cannot read (str(): the truth, for the approver; `child`: the one it is about)."""

    def __init__(self, message: str, child: dict):
        super().__init__(message)
        self.child = child


def withdraw(conn, payload, who: str | None, user: dict | None) -> dict:
    """POST /api/workspace/actions/batch/withdraw {id}: the person who submitted a batch takes the whole of it back (pending or needing another look)."""
    payload = payload if isinstance(payload, dict) else {}
    batch = _batch(conn, payload.get('id'), user)
    if user is None or batch['submitted_by_user_id'] != user['id']:
        raise TypeRefused(tr('只有提交的人可以撤回', 'Only the person who submitted it can withdraw it'), 403)
    if batch['state'] not in ('pending', 'needs_look'):
        raise TypeRefused(tr('这个批量已经处理过了', 'This batch has already been handled'), 409)
    _set_all(conn, batch, _children(conn, batch['id']), 'withdrawn', who, user, None, None, 'action_withdrawn', lambda c: tr(f'{who} 撤回了 #{c["id"]}', f'{who} withdrew #{c["id"]}'),
             tr(f'{_unsigned(who)} 撤回了批量 #{batch["id"]}', f'{_unsigned(who)} withdrew batch #{batch["id"]}'))
    return _read_back_if_readable(conn, batch['id'], user)


def _read_back_if_readable(conn, batch_id: int, user: dict | None, **more) -> dict:
    """The batch as read back to who may still read every object of it; to its submitter whose row rule has narrowed since, its id and state alone."""
    batch = _row(conn, batch_id)
    if _readable(conn, batch, user):
        return {**view(conn, batch, user), **more}
    return {'id': batch['id'], 'state': batch['state'], **more}


def expire_old(conn, cutoff: str) -> None:
    """A pending batch nobody decided in EXPIRE_DAYS ends as expired, its children with it (object_actions.expire_old, with its cutoff)."""
    for (batch_id,) in conn.execute("SELECT id FROM action_batch WHERE state = 'pending' AND submitted_at < ?", (cutoff,)).fetchall():
        conn.execute('BEGIN IMMEDIATE')
        try:
            batch = _row(conn, batch_id)
            if conn.execute("UPDATE action_batch SET state = 'expired', decided_at = ? WHERE id = ? AND state = 'pending'", (now_text(), batch_id)).rowcount:
                for c in _children(conn, batch_id):
                    if conn.execute("UPDATE action_record SET state = 'expired', decided_at = ? WHERE id = ? AND state = 'pending'", (now_text(), c['id'])).rowcount:
                        oa.expired_line(conn, c)
                log_line(conn, 'system', batch['action_id'], 'action_batch_expired', after={'batch': batch_id, 'count': batch['count'], 'text': tr(
                    f'批量 #{batch_id}（{batch["submitted_by"]} 提交）{oa.EXPIRE_DAYS} 天没人处理，过期了', f'Batch #{batch_id} (submitted by {batch["submitted_by"]}) expired after {oa.EXPIRE_DAYS} days without anyone acting on it')}, user_id=None)
            conn.execute('COMMIT')
        except BaseException:
            conn.execute('ROLLBACK')
            raise


def undo(conn, payload, who: str | None, user: dict | None) -> dict:
    """POST /api/workspace/actions/batch/undo {id, reason?}: a new batch ('all') of each child's undo (object_actions.check_undo), for another builder to approve
    once. Refused when the batch is not approved, an undo of it waits or was approved, or any child cannot be undone (listing up to MAX_LISTED with codes)."""
    payload = payload if isinstance(payload, dict) else {}
    batch = _batch(conn, payload.get('id'), user)
    children = _children(conn, batch['id'])
    if not _readable(conn, batch, user, children):
        raise TypeRefused(_unreadable(), 403)
    if batch['state'] != 'approved':
        raise BatchRefused(tr('只有已批准的批量可以撤销', 'Only an approved batch can be undone'), 409, 'not_approved')
    if _undone_by(conn, batch['id']) is not None:
        raise BatchRefused(tr(f'批量 #{batch["id"]} 已经撤销过，或者有一个撤销在等批准', f'Batch #{batch["id"]} has already been undone, or an undo is waiting for approval'), 409, 'undone')
    action = element_row(conn, batch['action_id'])
    t = _content(element_row(conn, batch['type_id']))
    reason = oa._reason(payload)
    failed, planned = [], []
    conn.execute('BEGIN IMMEDIATE')
    try:
        dataset = current_dataset(conn, batch['dataset'])
        index = oa.key_index(conn, t, dataset, user) if dataset else {}
        for c in children:
            try:
                planned.append(oa.check_undo(conn, c, payload, who, user, index=index))
            except oa.SubmitRefused as no:
                failed.append({'key': json.loads(c['key_json']), 'code': no.check or 'refused'})
        if failed or not planned or dataset is None:
            conn.execute('ROLLBACK')
        else:
            op = planned[0]['record']['op']
            batch_id = _insert_batch(conn, {
                'action_id': batch['action_id'], 'action_version': action['version'], 'type_id': batch['type_id'], 'op': op, 'mode': 'all', 'set_json': batch['set_json'],
                'set_versions_json': batch['set_versions_json'], 'dataset': dataset['name'], 'dataset_version': dataset['version'], 'params_json': '{}',
                'reason': reason or tr(f'撤销批量 #{batch["id"]}', f'Undo batch #{batch["id"]}'), 'count': len(planned), 'skipped_json': '[]', 'state': 'pending', 'submitted_by': who,
                'submitted_by_user_id': (user or {}).get('id'), 'submitted_at': now_text(), 'token_id': (user or {}).get('token_id'), 'undo_of': batch['id']})
            for p in planned:
                record = oa.insert_record(conn, p['record'], who, user, {**p['log'], 'batch': batch_id})
                conn.execute('UPDATE action_record SET batch_id = ? WHERE id = ?', (batch_id, record))
            _line(conn, who, {'id': batch_id, 'action_id': batch['action_id']}, 'action_batch_submitted',
                  tr(f'{_unsigned(who)} 提交撤销批量 #{batch["id"]}：{len(planned)} 个对象', f'{_unsigned(who)} submitted an undo of batch #{batch["id"]}: {objects_en(len(planned))}'),
                  mode='all', undo_of=batch['id'], count=len(planned), skipped={}, dataset_version=dataset['version'])
            conn.execute('COMMIT')
            return _read_back(conn, batch_id, user)
    except BaseException:
        if conn.in_transaction:
            conn.execute('ROLLBACK')
        raise
    message = tr(f'{len(failed)} 个对象不能直接撤销（共 {len(children)} 个），什么都没有提交', f'{len(failed)} of {objects_en(len(children))} cannot be undone directly, so nothing was submitted')
    _refused(conn, who, batch['action_id'], message, {'op': 'undo', 'batch': batch['id']}, failed, 409, 'checks')
