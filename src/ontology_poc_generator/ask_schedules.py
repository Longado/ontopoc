"""Scheduled questions: a saved question, or a board, worked out again on a clock (hourly, daily at a time, weekly on a day and time, in a named time zone) and the
answer pushed to each subscriber, in the app, by e-mail, or both.

What is pushed is never the stored answer and never the answer of the person who made the schedule. Each run works the question or the board out again for each
subscriber, under that subscriber's own access (their row rules, hidden columns, the types they may use, the definitions confirmed now), with no model call: a
question from its stored plan or its query text (ask_threads._again, workspace_questions.run_text), a board through its components (dashboards.evaluate). A
subscriber who may no longer read the question or the board, or for whom it gives no answer, is skipped: the run history says that, with a reason code that names
nothing that is hidden, and the audit log keeps the counts per reason, never a name of what was kept.

Who may do what. A schedule is made, changed, paused, resumed and deleted by a person who may edit what it repeats (the asker of a question, the owner or an
editor of a board, an admin), never by a token. Anyone who may read the question or the board subscribes themselves; subscribing someone else needs the right to
edit it (and a role above viewer). Every change is a line in the audit log under the person's name.

The clock is workspace_schedules': the latest slot at or before now is compared with `last_slot`, the latest slot already acted on. A paused schedule does not
run; resuming it moves `last_slot` to now, so the slots that passed while it was paused are not run afterwards. The run history is the notices' own record
(notify_run with the subject asksched:<id> and one notify_delivery per person and channel), so an e-mail's tries and outcome are the e-mail sender's.
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from ontology_poc_generator import model_text, notice_email
from ontology_poc_generator.accounts import list_users, transaction
from ontology_poc_generator.lang import tr
from ontology_poc_generator.name_text import refusal, refused_in_name, keeping, stored_form, unchanged
from ontology_poc_generator.notices import CHANNEL_WORDS, CHANNELS, close_run, kept_in_both, open_run, run_counts, send, skip
from ontology_poc_generator.object_types import TypeRefused
from ontology_poc_generator.reader_rows import acting_as
from ontology_poc_generator.workspace_schedules import _TIME, WEEKDAYS, WEEKDAYS_EN, next_slot, slot_at_or_before
from ontology_poc_generator.workspace_store import log_line, now_text

KINDS = ('question', 'board')
CADENCES = ('hourly', 'daily', 'weekly')
MAX_NAME, RUNS_SHOWN, MAX_SUBSCRIBERS, MAX_GROUPS = 60, 20, 50, 5
SUBJECT = 'asksched:'
ANSWERED = ('answered', 'no_data')

SCHEMA = (
    '''CREATE TABLE IF NOT EXISTS ask_schedule (
        id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, kind TEXT NOT NULL CHECK (kind IN ('question', 'board')), target_id INTEGER NOT NULL,
        cadence TEXT NOT NULL CHECK (cadence IN ('hourly', 'daily', 'weekly')), minute INTEGER, hour INTEGER, weekday INTEGER, tz TEXT NOT NULL,
        channel TEXT NOT NULL CHECK (channel IN ('in_app', 'email', 'both')), paused INTEGER NOT NULL DEFAULT 0, last_slot TEXT, owner_id INTEGER, owner TEXT NOT NULL,
        version INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL, updated_at TEXT NOT NULL)''',
    '''CREATE TABLE IF NOT EXISTS ask_schedule_sub (
        schedule_id INTEGER NOT NULL, user_id INTEGER NOT NULL, by_user_id INTEGER, at TEXT NOT NULL, PRIMARY KEY (schedule_id, user_id))''',
    # what an in-app push read, kept beside its notice (notice_link): the types, their hidden columns and the reader's row rule then, and the board's tiles shown
    '''CREATE TABLE IF NOT EXISTS ask_schedule_read (
        notice_id INTEGER PRIMARY KEY, schedule_id INTEGER NOT NULL, user_id INTEGER NOT NULL, reads_json TEXT NOT NULL)''',
)


def _now() -> datetime:
    """The clock of every default `now` here: a test sets it, so the service and the test count slots from one moment."""
    return datetime.now(timezone.utc)


def has_schema(conn) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'ask_schedule_sub'").fetchone() is not None


def has_read_table(conn) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'ask_schedule_read'").fetchone() is not None


def ensure_schema(conn) -> None:
    """Made the first time a schedule is, inside the caller's write (never committing it)."""
    for statement in SCHEMA:
        conn.execute(statement)


def _refused(message: str, status: int = 400) -> TypeRefused:
    return TypeRefused(message, status)


# --- who -----------------------------------------------------------------------------------------------------------------------------------------------

def _is_admin(user: dict | None) -> bool:
    return user is None or user.get('role') == 'admin'   # no sign-in (a local service) acts as the admin


def _is_token(user: dict | None) -> bool:
    return user is not None and user.get('token_id') is not None


def _need_person(user: dict | None) -> None:
    if _is_token(user):
        raise _refused(tr('定时问题要由本人在页面上建立、修改或订阅，令牌不能做', 'A scheduled question is made, changed or subscribed by a person at the page; a token may not'), 403)


def _signer(user: dict | None) -> str:
    return (user or {}).get('display_name') or tr('本机', 'This machine')


def _same(user: dict | None, user_id) -> bool:
    return user is not None and user.get('id') is not None and user['id'] == user_id


# --- what a schedule repeats: a saved question, or a board -------------------------------------------------------------------------------------------

def _question_row(conn, question_id) -> tuple | None:
    if isinstance(question_id, bool) or not isinstance(question_id, int):
        return None
    return conn.execute('SELECT id, user_id, question, answer_json FROM qa_question WHERE id = ?', (question_id,)).fetchone()


def _question_readable(conn, user: dict | None, row: tuple) -> bool:
    """The asker, an admin, and a member who may read the thread it is a turn of and the turn's words (ask_threads._question_shown)."""
    if _is_admin(user) or _same(user, row[1]):
        return True
    from ontology_poc_generator import ask_threads
    if not ask_threads._made(conn):
        return False
    turn = conn.execute('SELECT thread_id FROM qa_thread_turn WHERE question_id = ?', (row[0],)).fetchone()
    if turn is None or ask_threads._row(conn, user, turn[0]) is None:
        return False
    return ask_threads._question_shown(conn, user, row[1], json.loads(row[3]), row[2])


def _board(conn, user: dict | None, board_id) -> dict | None:
    """The board as this person may open it, or None."""
    from ontology_poc_generator import dashboards
    if not dashboards.has_schema(conn):
        return None
    try:
        return dashboards._found(conn, user, board_id)
    except dashboards.DashboardRefused:
        return None


def title_of(conn, s: dict) -> str | None:
    """The question's words or the board's name: from the stored row, for whoever is told the schedule exists (the caller has checked they may read it)."""
    if s['kind'] == 'question':
        row = _question_row(conn, s['target_id'])
        return row[2] if row else None
    from ontology_poc_generator import dashboards
    if not dashboards.has_schema(conn):
        return None
    row = conn.execute('SELECT name FROM dashboard WHERE id = ?', (s['target_id'],)).fetchone()
    return row[0] if row else None


def may_read(conn, user: dict | None, s: dict) -> bool:
    if s['kind'] == 'question':
        row = _question_row(conn, s['target_id'])
        return row is not None and _question_readable(conn, user, row)
    return _board(conn, user, s['target_id']) is not None


def _may_edit_target(conn, user: dict | None, kind: str, target_id) -> bool:
    """The right to edit what is repeated: the asker of a question, the owner or an editor of a board, an admin."""
    if _is_admin(user):
        return True
    if kind == 'question':
        row = _question_row(conn, target_id)
        return row is not None and _same(user, row[1])
    from ontology_poc_generator import dashboards
    record = _board(conn, user, target_id)
    if user.get('role') == 'viewer':   # a board's owner demoted to viewer edits nothing of it (_owns looks at the id only)
        return False
    return record is not None and (dashboards._owns(user, record) or dashboards._editor(conn, user, record))


def _may_edit(conn, user: dict | None, s: dict) -> bool:
    return _may_edit_target(conn, user, s['kind'], s['target_id'])


# --- reading ---------------------------------------------------------------------------------------------------------------------------------------------

def _rows(conn, where: str = '', args: tuple = ()) -> list[dict]:
    if not has_schema(conn):
        return []
    cursor = conn.execute(f'SELECT * FROM ask_schedule {where} ORDER BY id', args)
    names = [c[0] for c in cursor.description]
    return [dict(zip(names, r)) for r in cursor.fetchall()]


def _one(conn, schedule_id) -> dict | None:
    if isinstance(schedule_id, bool) or not isinstance(schedule_id, int):
        return None
    found = _rows(conn, 'WHERE id = ?', (schedule_id,))
    return found[0] if found else None


def _found(conn, user: dict | None, payload: dict) -> dict:
    """The schedule this person is told exists (they may read what it repeats, or are an admin), else 404."""
    s = _one(conn, payload.get('id'))
    if s is None or not (_is_admin(user) or may_read(conn, user, s)):
        raise _refused(tr('没有这个定时问题', 'There is no such scheduled question'), 404)
    return s


def _subscribers(conn, schedule_id: int) -> list[int]:
    return [u for (u,) in conn.execute('SELECT user_id FROM ask_schedule_sub WHERE schedule_id = ? ORDER BY user_id', (schedule_id,))]


def cadence_text(s: dict) -> str:
    if s['cadence'] == 'hourly':
        when = tr(f'每小时的第 {s["minute"]} 分', f'At minute {s["minute"]} of every hour')
    else:
        clock = f'{s["hour"]:02d}:{s["minute"]:02d}'
        when = tr(f'每天 {clock}', f'Every day at {clock}') if s['cadence'] == 'daily' else tr(f'每{WEEKDAYS[s["weekday"]]} {clock}', f'Every {WEEKDAYS_EN[s["weekday"]]} at {clock}')
    return tr(f'{when}（{s["tz"]}）', f'{when} ({s["tz"]})')


def _last_run(conn, s: dict, user: dict | None, editor: bool) -> dict | None:
    for run in _runs(conn, s, user, editor, 1):
        return run
    return None


def view(conn, s: dict, user: dict | None, now: datetime | None = None, with_runs: bool = False) -> dict:
    now = now or _now()
    editor = _may_edit(conn, user, s)
    admin = _is_admin(user)
    names = {u['id']: u['display_name'] for u in list_users(conn)}
    subscribed = user is not None and conn.execute('SELECT 1 FROM ask_schedule_sub WHERE schedule_id = ? AND user_id = ?', (s['id'], user.get('id'))).fetchone() is not None
    upcoming = None if s['paused'] else next_slot(s, now)
    title = title_of(conn, s)
    out = {'id': s['id'], 'name': s['name'], 'kind': s['kind'], 'target_id': s['target_id'], 'target_title': title, 'cadence': s['cadence'], 'minute': s['minute'], 'hour': s['hour'],
           'weekday': s['weekday'], 'tz': s['tz'], 'when': cadence_text(s), 'channel': s['channel'], 'channel_text': CHANNEL_WORDS[s['channel']],
           'state': 'paused' if s['paused'] else 'running', 'paused': bool(s['paused']), 'next_at': upcoming.isoformat(timespec='seconds') if upcoming else None,
           'owner': s['owner'], 'mine': _same(user, s['owner_id']), 'can_edit': editor or admin, 'subscribed': subscribed,
           'subscribers': [{'id': i, 'name': names.get(i, f'#{i}')} for i in _subscribers(conn, s['id'])] if (editor or admin) else [], 'version': s['version'], 'last': _last_run(conn, s, user, editor or admin)}
    if with_runs:
        out['runs'] = _runs(conn, s, user, editor or admin, RUNS_SHOWN)
    return out


def counts(schedules: list[dict]) -> dict:
    """All, running and paused: of the schedules this person is shown."""
    paused = sum(1 for s in schedules if s['paused'])
    return {'all': len(schedules), 'running': len(schedules) - paused, 'paused': paused}


def listing(conn, user: dict | None, now: datetime | None = None) -> dict:
    """GET /api/workspace/ask-schedules: the schedules of what this person may read, with the counts of those shown. One read, nothing written."""
    own = not conn.in_transaction
    if own:
        conn.execute('BEGIN')
    try:
        shown = [s for s in _rows(conn) if _is_admin(user) or may_read(conn, user, s)]
        return {'schedules': [view(conn, s, user, now) for s in shown], 'counts': counts(shown), 'can_create': user is None or (user.get('id') is not None and not _is_token(user))}
    finally:
        if own:
            conn.execute('COMMIT')


def detail(conn, user: dict | None, schedule_id: int, now: datetime | None = None) -> dict:
    own = not conn.in_transaction
    if own:
        conn.execute('BEGIN')
    try:
        return view(conn, _found(conn, user, {'id': schedule_id}), user, now, with_runs=True)
    finally:
        if own:
            conn.execute('COMMIT')


def _runs(conn, s: dict, user: dict | None, editor: bool, limit: int) -> list[dict]:
    """The pushes of each run: for someone who may edit the schedule every person's, for anyone else only their own. {id, at, trigger, outcome, counts, pushes}; a push is
    {user, name, channel, outcome, reason, tries, at}. A person's skip says a reason code, never what was kept from them."""
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'notify_run'").fetchone():
        return []
    names = {u['id']: u['display_name'] for u in list_users(conn)}
    out = []
    migrated = any(row[1] == 'tries' for row in conn.execute('PRAGMA table_info(notify_delivery)'))
    for run_id, at, trigger, outcome in conn.execute("SELECT id, at, trigger, outcome FROM notify_run WHERE kind = 'watch' AND subject = ? ORDER BY id DESC LIMIT ?", (f'{SUBJECT}{s["id"]}', limit)):
        where, args = ('', ()) if editor else (' AND user_id = ?', ((user or {}).get('id'),))
        pushes = [{'user': uid, 'name': names.get(uid, f'#{uid}'), 'channel': channel, 'outcome': o, 'reason': reason, 'tries': tries or 0, 'at': pat}
                  for uid, channel, o, reason, tries, pat in conn.execute(f'SELECT user_id, channel, outcome, reason, {"tries" if migrated else "0"}, at FROM notify_delivery WHERE run_id = ?{where} ORDER BY id', (run_id, *args))]
        if not editor and not pushes:
            continue
        if not editor:   # what a run came to for them: from their own pushes, never from what others were sent
            outcome = 'sent' if any(p['outcome'] in ('sent', 'queued', 'sending') for p in pushes) else 'nobody'
        out.append({'id': run_id, 'at': at, 'trigger': trigger, 'outcome': outcome, 'counts': run_counts(conn, run_id) if editor else None, 'pushes': pushes})
    return out


# --- making and changing ---------------------------------------------------------------------------------------------------------------------------

def _clock(payload: dict, old: dict | None = None) -> dict:
    cadence = payload.get('cadence', old['cadence'] if old else None)
    if cadence not in CADENCES:
        raise _refused(tr('什么时候跑只有每小时、每天、每周', 'The clock is hourly, daily or weekly'))
    tz = payload.get('tz', old['tz'] if old else 'UTC')
    try:
        ZoneInfo(str(tz))
    except (ZoneInfoNotFoundError, ValueError, OSError):
        raise _refused(tr('时区要写成 Asia/Shanghai、Asia/Taipei、UTC 这样的名字', 'The time zone must be a name like Asia/Shanghai, Asia/Taipei or UTC')) from None
    minute = hour = weekday = None
    if cadence == 'hourly':
        minute = payload.get('minute', old['minute'] if old and old['cadence'] == 'hourly' else 0)
        if isinstance(minute, bool) or not isinstance(minute, int) or not 0 <= minute <= 59:
            raise _refused(tr('每小时的第几分要写成 0 到 59', 'The minute of the hour must be 0 to 59'))
    else:
        fallback = f'{old["hour"]:02d}:{old["minute"]:02d}' if old and old['hour'] is not None else None
        found = _TIME.fullmatch(str(payload.get('time') or fallback or ''))
        if not found:
            raise _refused(tr('时间要写成 08:30 这样', 'The time must look like 08:30'))
        hour, minute = int(found.group(1)), int(found.group(2))
        if cadence == 'weekly':
            weekday = payload.get('weekday', old['weekday'] if old else None)
            if isinstance(weekday, bool) or not isinstance(weekday, int) or not 0 <= weekday <= 6:
                raise _refused(tr('星期要写成 0（周一）到 6（周日）', 'The weekday must be 0 (Monday) to 6 (Sunday)'))
    return {'cadence': cadence, 'minute': minute, 'hour': hour, 'weekday': weekday, 'tz': str(tz)}


def _channel(payload: dict, old: dict | None = None) -> str:
    channel = payload.get('channel', old['channel'] if old else 'in_app')
    if channel not in CHANNELS:
        raise _refused(tr('通知方式只能是 in_app、email 或 both', 'The channel must be in_app, email or both'))
    return channel


def _clip(text: str) -> str:
    """The words of a question or the name of a board as a schedule's name when none is typed: whitespace collapsed, clipped to MAX_NAME with an ellipsis."""
    text = ' '.join(text.split())
    return text if len(text) <= MAX_NAME else text[:MAX_NAME - 1].rstrip() + '…'


def _name(payload: dict, fallback: str) -> str:
    name = payload.get('name') if payload.get('name') is not None else fallback
    name = name.strip() if isinstance(name, str) else ''
    if not name or len(name) > MAX_NAME or not name.isprintable():
        raise _refused(tr(f'定时问题的名字要写 1 到 {MAX_NAME} 个字，不能换行', f'A scheduled question name must be 1 to {MAX_NAME} characters, on one line'))
    if (code := refused_in_name(name, 'name')):
        raise _refused(refusal(tr('定时问题的名字', 'The scheduled question name'), code))
    return name if unchanged(name, 'name') else stored_form(name)   # NFC with one space; the old name as it was written


def _write(conn, fn):
    """`fn` in one write: the transaction (BEGIN IMMEDIATE) unless the caller holds one, with the tables made first in both cases."""
    if conn.in_transaction:
        ensure_schema(conn)
        return fn()
    with transaction(conn):
        ensure_schema(conn)
        return fn()


def _gone() -> TypeRefused:
    return _refused(tr('没有这个定时问题', 'There is no such scheduled question'), 404)


def _changed(conn, ident: int) -> TypeRefused:
    """What a write that changed no row says: the row is gone (404) or another change got there first (409)."""
    return _gone() if _one(conn, ident) is None else _refused(tr('这个定时问题在你打开之后被改了，请刷新后再改', 'This scheduled question was changed after you opened it. Refresh and edit again'), 409)


def _stamp_slot(s: dict, now: datetime) -> str:
    slot = slot_at_or_before(s, now)
    return slot.isoformat()


def create(conn, user: dict | None, payload: dict, now: datetime | None = None) -> dict:
    """{kind (question|board), target (the question's or the board's id), name?, cadence, minute | time + weekday, tz, channel, subscribers?: [user ids]}. The maker is subscribed.
    The first run is the next slot."""
    _need_person(user)
    now = now or _now()
    kind, target = payload.get('kind'), payload.get('target')
    if kind not in KINDS:
        raise _refused(tr('定时的对象只能是已保存的问题或看板', 'A schedule repeats a saved question or a board'))
    if isinstance(target, bool) or not isinstance(target, int):
        raise _refused(tr('target 要写成问题或看板的编号', 'target must be the number of the question or board'))
    draft = {'kind': kind, 'target_id': target}
    if title_of(conn, draft) is None or not (_is_admin(user) or may_read(conn, user, draft)):
        raise _refused(tr('没有这个问题或看板', 'There is no such question or board'), 404)
    if not _may_edit_target(conn, user, kind, target):
        raise _refused(tr('只有这个问题的提问人、看板的所有者或编辑者，或管理员，能给它定时', 'Only the asker of a question, the owner or an editor of a board, or an admin, can schedule it'), 403)
    name = _name(payload, _clip(title_of(conn, draft) or ''))
    clock, channel = _clock(payload), _channel(payload)
    people = _people_to_add(conn, user, payload.get('subscribers'), draft)
    signer = _signer(user)

    def write():
        at = now_text()
        slot = _stamp_slot({**clock, 'id': None}, now)
        schedule_id = conn.execute('INSERT INTO ask_schedule(name, kind, target_id, cadence, minute, hour, weekday, tz, channel, paused, last_slot, owner_id, owner, version, created_at, updated_at) '
                                   'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, 1, ?, ?)',
                                   (name, kind, target, clock['cadence'], clock['minute'], clock['hour'], clock['weekday'], clock['tz'], channel, slot, (user or {}).get('id'), signer, at, at)).lastrowid
        for person in {(user or {}).get('id'), *people} - {None}:
            conn.execute('INSERT OR IGNORE INTO ask_schedule_sub(schedule_id, user_id, by_user_id, at) VALUES (?, ?, ?, ?)', (schedule_id, person, (user or {}).get('id'), at))
        log_line(conn, signer, f'ask_schedule:{schedule_id}', 'ask_schedule_created', None, {'name': name, 'kind': kind, 'target': target, **clock, 'channel': channel}, user_id=(user or {}).get('id'))
        return schedule_id
    schedule_id = _write(conn, write)
    return view(conn, _one(conn, schedule_id), user, now)


def _people_to_add(conn, user: dict | None, wanted, draft: dict) -> list[int]:
    if wanted in (None, []):
        return []
    if not isinstance(wanted, list) or len(wanted) > MAX_SUBSCRIBERS or not all(isinstance(i, int) and not isinstance(i, bool) for i in wanted):
        raise _refused(tr(f'订阅的人要写成账号 id 的列表，最多 {MAX_SUBSCRIBERS} 个', f'Subscribers must be a list of account ids, at most {MAX_SUBSCRIBERS}'))
    _may_subscribe_others(conn, user, draft)
    active = {u['id'] for u in list_users(conn) if not u['disabled']}
    if not set(wanted) <= active:
        raise _refused(tr('订阅的人里有的账号不存在或已停用', 'Some of those accounts do not exist or are disabled'))
    return sorted(set(wanted))


def _may_subscribe_others(conn, user: dict | None, s: dict) -> None:
    if not _may_edit(conn, user, s) or (user is not None and user.get('role') == 'viewer'):
        raise _refused(tr('替别人订阅需要有编辑它的权利', 'Subscribing someone else needs the right to edit it'), 403)


def _owned(conn, user: dict | None, payload: dict) -> dict:
    s = _found(conn, user, payload)
    if not (_is_admin(user) or _may_edit(conn, user, s)):
        raise _refused(tr('只有能编辑它的人或管理员能改、暂停、恢复或删除这个定时问题', 'Only someone who may edit it, or an admin, can change, pause, resume or delete this scheduled question'), 403)
    return s


def update(conn, user: dict | None, payload: dict, now: datetime | None = None) -> dict:
    _need_person(user)
    now = now or _now()
    signer = _signer(user)

    def write():   # read, check and write in one transaction: the version is the one the row has when it is written
        s = _owned(conn, user, payload)
        if payload.get('version') != s['version']:
            raise _refused(tr('这个定时问题在你打开之后被改了，请刷新后再改', 'This scheduled question was changed after you opened it. Refresh and edit again'), 409)
        with keeping(s):   # a name it already holds is not refused again by a newer rule
            name, clock, channel = _name(payload, s['name']), _clock(payload, s), _channel(payload, s)
        slot = _stamp_slot({**clock, 'id': s['id']}, now)   # counted from now: the slots before it are not run
        done = conn.execute('UPDATE ask_schedule SET name = ?, cadence = ?, minute = ?, hour = ?, weekday = ?, tz = ?, channel = ?, last_slot = ?, version = version + 1, updated_at = ? WHERE id = ? AND version = ?',
                            (name, clock['cadence'], clock['minute'], clock['hour'], clock['weekday'], clock['tz'], channel, slot, now_text(), s['id'], s['version']))
        if done.rowcount != 1:
            raise _changed(conn, s['id'])
        log_line(conn, signer, f'ask_schedule:{s["id"]}', 'ask_schedule_changed', {'name': s['name'], 'cadence': s['cadence'], 'tz': s['tz'], 'channel': s['channel']},
                 {'name': name, **clock, 'channel': channel}, user_id=(user or {}).get('id'))
        return s['id']
    ident = _write(conn, write)
    return view(conn, _one(conn, ident), user, now)


def delete(conn, user: dict | None, payload: dict) -> dict:
    _need_person(user)

    def write():
        s = _owned(conn, user, payload)
        if conn.execute('DELETE FROM ask_schedule WHERE id = ?', (s['id'],)).rowcount != 1:
            raise _gone()
        conn.execute('DELETE FROM ask_schedule_sub WHERE schedule_id = ?', (s['id'],))
        if has_read_table(conn):
            conn.execute('DELETE FROM ask_schedule_read WHERE schedule_id = ?', (s['id'],))
        log_line(conn, _signer(user), f'ask_schedule:{s["id"]}', 'ask_schedule_deleted', {'name': s['name']}, None, user_id=(user or {}).get('id'))
    _write(conn, write)
    return {'ok': True}


def pause(conn, user: dict | None, payload: dict, now: datetime | None = None, resume: bool = False) -> dict:
    """Pause a schedule (it does not run) or resume it. Resuming does not run the slots that passed while it was paused: it counts from now."""
    _need_person(user)
    now = now or _now()

    def write():
        s = _owned(conn, user, payload)
        if resume:
            done = conn.execute('UPDATE ask_schedule SET paused = 0, last_slot = ?, version = version + 1, updated_at = ? WHERE id = ? AND version = ?', (_stamp_slot(s, now), now_text(), s['id'], s['version']))
        else:
            done = conn.execute('UPDATE ask_schedule SET paused = 1, version = version + 1, updated_at = ? WHERE id = ? AND version = ?', (now_text(), s['id'], s['version']))
        if done.rowcount != 1:
            raise _changed(conn, s['id'])
        log_line(conn, _signer(user), f'ask_schedule:{s["id"]}', 'ask_schedule_resumed' if resume else 'ask_schedule_paused', None, {'name': s['name']}, user_id=(user or {}).get('id'))
        return s['id']
    ident = _write(conn, write)
    return view(conn, _one(conn, ident), user, now)


def subscribe(conn, user: dict | None, payload: dict) -> dict:
    """{id, on, user_id?}: yourself (anyone who may read it), or someone else (the right to edit it)."""
    _need_person(user)
    s = _found(conn, user, payload)
    on = payload.get('on')
    if not isinstance(on, bool) or user is None or user.get('id') is None:
        raise _refused(tr('on 要写 true 或 false', 'on must be true or false'))
    who = payload.get('user_id', user['id'])
    if isinstance(who, bool) or not isinstance(who, int):
        raise _refused(tr('user_id 要写账号的编号', 'user_id must be an account id'))
    if who != user['id']:
        _may_subscribe_others(conn, user, s)
        if not any(u['id'] == who and (not u['disabled'] or not on) for u in list_users(conn)):   # a disabled account can be taken off, not put on
            raise _refused(tr('没有这个账号，或它已停用', 'There is no such account, or it is disabled'), 404)
    elif on and not may_read(conn, user, s) and not _is_admin(user):
        raise _refused(tr('没有这个定时问题', 'There is no such scheduled question'), 404)

    def write():
        if on:
            conn.execute('INSERT OR IGNORE INTO ask_schedule_sub(schedule_id, user_id, by_user_id, at) VALUES (?, ?, ?, ?)', (s['id'], who, user['id'], now_text()))
        else:
            conn.execute('DELETE FROM ask_schedule_sub WHERE schedule_id = ? AND user_id = ?', (s['id'], who))
        log_line(conn, user['display_name'], f'ask_schedule:{s["id"]}', 'ask_schedule_subscribed' if on else 'ask_schedule_unsubscribed', None,
                 {'name': s['name'], 'user': who}, user_id=user['id'])
    _write(conn, write)
    return view(conn, s, user)


def notice_link(conn, name: str, user: dict | None, notice_id: int | None = None) -> dict | None:
    """The schedule a notice came from, while this person may still read what it repeats and what the push read is still theirs as it was: no query runs here. The push
    kept the types it read, the columns kept from the reader then, their row rule then and the board's tiles shown (`ask_schedule_read`); a type they may not see now, a
    column newly kept from them, a different row rule, a tile the board no longer has, or no record at all, takes the notice away."""
    try:
        s = _one(conn, int(name[len(SUBJECT):]))
    except ValueError:
        return None
    if s is None or not may_read(conn, user, s):
        return None
    if user is None or user.get('id') is None:
        return {'id': s['id'], 'name': s['name']}
    if not has_read_table(conn):   # nothing was kept for any push: none can be shown
        return None
    row = conn.execute('SELECT reads_json FROM ask_schedule_read WHERE notice_id = ? AND user_id = ?', (notice_id, user['id'])).fetchone() if notice_id is not None else None
    if row is None:
        return None
    return {'id': s['id'], 'name': s['name']} if _reads_hold(conn, user, s, json.loads(row[0])) else None


def _reads_hold(conn, user: dict, s: dict, reads: dict) -> bool:
    from ontology_poc_generator import workspace_questions as wq
    from ontology_poc_generator.object_types import type_id
    from ontology_poc_generator.row_rules import restriction
    from ontology_poc_generator.type_access import hidden_columns
    for english, then in reads['types'].items():
        if not wq._may_see(conn, user, type_id(english)):
            return False
        if not hidden_columns(conn, type_id(english), user) <= set(then['hidden']) or wq._limit_list(restriction(conn, type_id(english), user)) != then['rule']:
            return False
    if s['kind'] == 'board' and reads.get('tiles'):
        record = _board(conn, user, s['target_id'])
        if record is None or not set(reads['tiles']) <= {c['id'] for c in record['spec']['components']} or record['version'] != reads.get('version'):   # edited since, even in place
            return False
    return True


def _read_of(conn, person: dict, english_types, tiles=None, version=None) -> dict:
    """What a push read for this person: each type with the columns kept from them and their row rule now, and the tiles of a board it showed."""
    from ontology_poc_generator import workspace_questions as wq
    from ontology_poc_generator.object_types import type_id
    from ontology_poc_generator.row_rules import restriction
    from ontology_poc_generator.type_access import hidden_columns
    types = {e: {'hidden': sorted(hidden_columns(conn, type_id(e), person)), 'rule': wq._limit_list(restriction(conn, type_id(e), person))} for e in sorted(set(english_types))}
    return {'types': types, 'tiles': sorted(tiles or []), 'version': version}


# --- one person's answer ---------------------------------------------------------------------------------------------------------------------------

def _facts(result: dict) -> list[tuple[str, object]]:
    """The numbers of an answer as lines: ('total', n), ('measure', (field, op, value)), ('share', (matched, total)), ('group', (label, value)). Whatever the answer holds is
    the subscriber's own (it was worked out under their access); nothing here reads a column's name from anywhere else."""
    answer = result.get('answer')
    if not isinstance(answer, dict):
        return []
    out = []
    if isinstance(answer.get('total'), (int, float)) and not isinstance(answer.get('total'), bool):
        out.append(('total', answer['total']))
    measure = answer.get('measure')
    if isinstance(measure, dict) and measure.get('value') is not None:
        out.append(('measure', (measure.get('field'), measure.get('op'), measure['value'])))
    if 'matched' in answer and isinstance(answer.get('total'), (int, float)):
        out.append(('share', (answer['matched'], answer['total'])))
    model_made = result.get('groups_model_written') or answer.get('groups_model_written') or result.get('ai_generated')   # group labels a model wrote are not pushed as a person's confirmed words (model_text.LABELS)
    for group in [] if model_made else (answer.get('groups') or [])[:MAX_GROUPS]:
        if isinstance(group, (list, tuple)) and len(group) >= 2:
            out.append(('group', (group[0], group[1])))
    return out


def _fact_line(kind: str, value) -> str:
    if kind == 'total':
        return tr(f'共 {value}', f'Total: {value}')
    if kind == 'measure':
        field, op, number = value
        return tr(f'{field}（{"合计" if op == "sum" else "平均"}）：{number}', f'{field} ({"sum" if op == "sum" else "average"}): {number}')
    if kind == 'share':
        return tr(f'符合的 {value[0]} / {value[1]}', f'Matching: {value[0]} of {value[1]}')
    return f'{value[0]}: {value[1]}'


def _question_answer(conn, person: dict, s: dict) -> tuple[str, list[str]] | str:
    """(title, lines) or a skip reason code."""
    from ontology_poc_generator import ask_threads
    from ontology_poc_generator import workspace_questions as wq
    row = _question_row(conn, s['target_id'])
    if row is None or not _question_readable(conn, person, row):
        return 'no_access'
    record, question = json.loads(row[3]), row[2]
    try:
        if record.get('writes') == 'steps' and record.get('trace'):
            got = ask_threads._again(conn, person, record, question)
            if got.get('shown') == 'hidden':
                return 'no_access'
        elif isinstance(record.get('query_text'), str) and record['query_text'].strip():
            got = wq.run_text(conn, person, record['query_text'])
        else:
            return 'no_answer'
    except (wq.QaRefused, TypeRefused):
        return 'no_access'
    if got.get('status') not in ANSWERED:
        return 'no_answer'
    facts = _facts(got) or ([('total', 0)] if got.get('status') == 'no_data' else [])
    if not facts:
        return 'no_answer'
    named = [t['id'] for t in got.get('types') or record.get('types') or [] if isinstance(t, dict) and t.get('id')]
    walked = wq.walked_types(conn, [d['id'] for d in got.get('definitions') or record.get('definitions') or [] if isinstance(d, dict) and 'id' in d])
    return question, facts, _read_of(conn, person, [*named, *walked])


def _component_lines(component: dict) -> tuple[str, list[tuple[str, object]]] | None:
    """(title, facts) of one board component that came out for this person, else None: a component that did not is not named."""
    if component.get('status') != 'ok':
        return None
    result = component.get('result') or {}
    if component['chart'].get('kind') == 'query':
        return component['title'], _facts(result)
    facts = []
    if 'value' in result and result['value'] is not None and not isinstance(result['value'], (dict, list)):
        facts.append(('total', result['value']))
    for group in [] if (result.get('groups_model_written') or result.get('ai_generated')) else (result.get('groups') or [])[:MAX_GROUPS]:
        if isinstance(group, dict) and 'label' in group:
            facts.append(('group', (group['label'], group.get('value'))))
    if not facts and isinstance(result.get('rows'), int):
        facts.append(('total', result['rows']))
    return component['title'], facts


def _tile_types(conn, tile: dict, result: dict) -> list[str]:
    """The English names of every type a board tile read: its type, a pivot's source and the other end of its relation, the other end of a grouping through a relation,
    and the types behind its views and derived properties (and, for a query card, those of the definitions its answer stood on)."""
    from ontology_poc_generator import workspace_questions as wq
    from ontology_poc_generator import ai_properties
    from ontology_poc_generator.derived_properties import derived_id
    from ontology_poc_generator.object_relations import relation_id
    from ontology_poc_generator.object_types import _content, element_row
    from ontology_poc_generator.object_views import view_id
    out, ids, relations = [], [], []
    query, chart = tile.get('query'), tile.get('chart') or {}
    if query:
        out.append(query['type'])
        queries = [query, *([query['pivot']['source']] if query.get('pivot') else [])]
        for q in queries:
            out.append(q['type'])
            if q.get('view'):
                ids.append(view_id(q['view']))
            ids += [derived_id(q['type'], f['field'][len('derived:'):]) for f in q.get('filters') or [] if isinstance(f.get('field'), str) and f['field'].startswith('derived:')]
            if q.get('search'):   # a search reads every derived field of the type but a model's text (explorer._select), and so what each walks
                ids += [r[0] for r in conn.execute('SELECT element_id, content_json FROM element_state WHERE element_id LIKE ?', (f'{derived_id(q["type"], "")}%',))
                        if not ai_properties.is_text(json.loads(r[1] or '{}'))]
        if query.get('pivot'):
            relations.append(query['pivot']['relation'])
        for field in (chart.get('group'), chart.get('measure')):
            if isinstance(field, str) and field.startswith('via:'):
                relations.append(field.split(':')[1])
            elif isinstance(field, str) and field.startswith('derived:'):
                ids.append(derived_id(query['type'], field[len('derived:'):]))
    else:
        out += [t['id'] for t in result.get('types') or [] if isinstance(t, dict) and t.get('id')]
        ids += [d['id'] for d in result.get('definitions') or [] if isinstance(d, dict) and d.get('id')]
    for name in relations:
        row = element_row(conn, relation_id(name))
        if row is not None and row.get('content_json'):
            out += [_content(row)['from'], _content(row)['to']]
    return list(dict.fromkeys([*out, *wq.walked_types(conn, ids)]))


def _board_answer(conn, person: dict, s: dict) -> tuple[str, list] | str:
    from ontology_poc_generator import dashboards
    record = _board(conn, person, s['target_id'])
    if record is None:
        return 'no_access'
    components = dashboards.evaluate(conn, person, record['spec'], dashboards._picked(record['spec'], None), dashboards._values(record['spec'], None), author=False)
    shown = [c for c in (_component_lines(c) for c in components) if c is not None]
    if not shown:
        return 'no_answer'
    by_id = {c['id']: c for c in record['spec']['components']}
    done = [c for c in components if c.get('status') == 'ok']   # only the tiles that were read: a tile that was not is not what the notice holds
    types = [t for c in done for t in _tile_types(conn, by_id[c['id']], c.get('result') or {})]
    return record['name'], shown, _read_of(conn, person, types, [c['id'] for c in done], record['version'])


def _text(kind: str, title: str, body) -> str:
    """The push in the language being spoken: the question or the board, then each line."""
    if kind == 'question':
        lines = [_fact_line(k, v) for k, v in body]
        return '\n'.join([tr(f'定时问题“{title}”的最新回答（按你能看到的数据算）：', f'Latest answer to "{title}" (worked out on the data you may see):'), *lines])
    lines = [f'{t}: ' + '; '.join(_fact_line(k, v) for k, v in facts) if facts else t for t, facts in body]
    return '\n'.join([tr(f'看板“{title}”的最新数字（按你能看到的数据算）：', f'Latest numbers of the board "{title}" (worked out on the data you may see):'), *lines])


def answer_for(conn, person: dict, s: dict) -> tuple[str, object, dict] | str:
    with acting_as(person):   # this person's work, whoever's clock set it off (reader_rows)
        return _question_answer(conn, person, s) if s['kind'] == 'question' else _board_answer(conn, person, s)


# --- running -----------------------------------------------------------------------------------------------------------------------------------------

def run(conn, s: dict, slot: datetime | None, now: datetime | None = None, trigger: str = 'clock') -> dict:
    """Work the schedule out once for each subscriber, under their own access, and tell them. One write: the run, the notices, the e-mail queued, a line of the log."""
    subject = f'OntoPoc: {s["name"]}'

    def write():
        ensure_schema(conn)   # a workspace made before the table of what a push read gets it now
        run_id = open_run(conn, 'watch', f'{SUBJECT}{s["id"]}', None, trigger)
        if now is not None:
            conn.execute('UPDATE notify_run SET at = ? WHERE id = ?', (now.astimezone(timezone.utc).isoformat(timespec='seconds'), run_id))
        wanted = set(_subscribers(conn, s['id']))
        people = [p for p in list_users(conn) if p['id'] in wanted]
        told, skipped = 0, {}
        gone = title_of(conn, s) is None
        for person in people:
            if gone or person['disabled']:
                reason = 'no_access'
            else:
                answer = answer_for(conn, person, s)
                reason = answer if isinstance(answer, str) else None
            if reason is not None:
                skip(conn, run_id, person['id'], reason)
                skipped[reason] = skipped.get(reason, 0) + 1
                continue
            title, body, reads = answer
            text = kept_in_both(lambda: _text(s['kind'], title, body))
            if model_text.ENABLED:   # tests only: a notice is read by the person later (model_text.py)
                model_text.check('record', 'notice/scheduled', {'text': text})
            reached = send(conn, run_id, person, s['channel'], f'{SUBJECT}{s["id"]}', None, text, subject)
            told += reached
            if s['channel'] in ('in_app', 'both'):   # what it read, kept beside the notice it made (notice_link)
                notice = conn.execute('SELECT MAX(id) FROM notice WHERE user_id = ? AND action_name = ?', (person['id'], f'{SUBJECT}{s["id"]}')).fetchone()[0]
                conn.execute('INSERT OR REPLACE INTO ask_schedule_read(notice_id, schedule_id, user_id, reads_json) VALUES (?, ?, ?, ?)', (notice, s['id'], person['id'], json.dumps(reads, ensure_ascii=False)))
        outcome = close_run(conn, run_id, 'sent' if told else 'nobody', detail={'slot': slot.isoformat() if slot else None})
        # the audit log: that it ran, to how many, and the skips by reason code: never a name of what was kept from anyone
        log_line(conn, 'system', f'ask_schedule:{s["id"]}', 'ask_schedule_run', None, {'run': run_id, 'trigger': trigger, 'outcome': outcome, 'told': told, 'skipped': skipped}, user_id=None)
        return run_id
    run_id = _write(conn, write)
    notice_email.wake(conn)
    return {'id': run_id}


def due(conn, s: dict, now: datetime) -> datetime | None:
    """The slot to run, when the clock has passed one the schedule has not acted on; moves `last_slot` to it, so the same moment is never acted on twice. A paused schedule has none."""
    if s['paused']:
        return None
    slot = slot_at_or_before(s, now)
    if s['last_slot'] and slot <= datetime.fromisoformat(s['last_slot']).astimezone(timezone.utc):
        return None
    conn.execute('UPDATE ask_schedule SET last_slot = ? WHERE id = ?', (slot.isoformat(), s['id']))
    return slot


def tick(conn, now: datetime | None = None) -> list[int]:
    """Once a minute: run every schedule that is due. Returns the ids of the runs. A failure of one schedule is printed and does not stop the others; its slot is spent, so
    it does not come back every minute."""
    now = now or _now()
    if not has_schema(conn):
        return []
    runs = []
    for (ident,) in conn.execute('SELECT id FROM ask_schedule WHERE paused = 0 ORDER BY id').fetchall():
        try:
            with transaction(conn):
                found = _rows(conn, 'WHERE id = ? AND paused = 0', (ident,))
                if not found:
                    continue
                s = found[0]
                slot = due(conn, s, now)
            if slot is None:
                continue
            runs.append(run(conn, s, slot, now)['id'])
        except Exception as exc:
            print(f'scheduled question {ident} stopped with {type(exc).__name__}: {exc}', file=sys.stderr, flush=True)
    return runs
