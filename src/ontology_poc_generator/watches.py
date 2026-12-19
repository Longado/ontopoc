"""Watchers: a person watches a confirmed number (the count, sum, average, smallest or largest of a property or a derived property of an object type, optionally
within a named view) and is told when it crosses a threshold or moves by more than an amount.

A builder defines a watch and names who hears (in-app, by e-mail, or both); anyone may subscribe to a watch they may read (its type, its view and the property
it measures, as the type pages decide). When data refreshes (a new version of a dataset the watch reads, from an upload, a pull, a pipeline run, an approved
change or a schedule: object_types.one_telling) or a builder asks, the watcher works the number out again, for each person over the rows they may read
(explorer.explore_chart, as a board card), and tells each person whose number crossed the threshold since their last one (a threshold that already held is not
told again), or moved by more than the amount. It never acts: it writes its run record (notify_run, with each person's number), the notices and e-mails it
sends (notify_delivery) and a line in the audit log, and nothing else.

When a definition it reads (the type, the view, the derived property) is not confirmed now, it gives no number: it tells each person that what they watch is
waiting for confirmation, by the refusal rule of questions (builders and admins read which definition and who can confirm it; a viewer reads only that it
waits, workspace_questions.VIEWERS_TOLD_WHAT_WAITS), once per wait.
"""
from __future__ import annotations

import json
import sys

from ontology_poc_generator import notice_email
from ontology_poc_generator.accounts import list_users
from ontology_poc_generator.derived_properties import derived_id, derived_visible
from ontology_poc_generator.explorer import explore_chart, normalize_chart, normalize_query
from ontology_poc_generator.lang import TrMap, tr
from ontology_poc_generator.name_text import refusal, refused_in_name, keeping, stored_form, twin, unchanged
from ontology_poc_generator.notices import CHANNEL_WORDS, CHANNELS, COMPARE_SIGNS, close_run, ensure_schema, has_schema, kept_in_both, open_run, run_counts, send, skip
from ontology_poc_generator.object_types import (TypeRefused, _confirmers, _content, _label, _visible, element_row, presented_row, reads_hidden, type_id, waiting_for_viewer,
                                                 was_confirmed)
from ontology_poc_generator.object_views import view_id, view_visible, view_waiting_for_viewer
from ontology_poc_generator.reader_rows import acting_as
from ontology_poc_generator.row_rules import restriction
from ontology_poc_generator.type_access import hidden_columns
from ontology_poc_generator.workspace_store import log_line, now_text

FNS = ('count', 'sum', 'avg', 'min', 'max')
THRESHOLDS = ('gt', 'ge', 'lt', 'le')
MAX_NAME, MAX_RECIPIENTS, RUNS_SHOWN = 40, 20, 20
FN_WORDS = TrMap({'count': ('个数', 'the number'), 'sum': ('合计', 'the sum'), 'avg': ('平均', 'the average'), 'min': ('最小值', 'the smallest'), 'max': ('最大值', 'the largest')})


def _rows(conn, where: str = '', args: tuple = ()) -> list[dict]:
    if not has_schema(conn):   # no watch was ever made here
        return []
    cursor = conn.execute(f'SELECT * FROM watch {where} ORDER BY id', args)
    names = [c[0] for c in cursor.description]
    return [{**dict(zip(names, r)), 'spec': json.loads(r[names.index('spec_json')])} for r in cursor]


def _one(conn, watch_id) -> dict | None:
    if not isinstance(watch_id, int) or isinstance(watch_id, bool):
        return None
    found = _rows(conn, 'WHERE id = ?', (watch_id,))
    return found[0] if found else None


def _is_builder(user: dict | None) -> bool:
    return user is None or user['role'] in ('builder', 'admin')


def _may_change(user: dict | None, w: dict) -> bool:
    return user is None or user['role'] == 'admin' or w['owner_id'] == user.get('id')


# --- what it reads ------------------------------------------------------------------------------------------------------------------------------------

def _definitions(conn, spec: dict) -> list[dict | None]:
    """The rows of what the number stands on: its type (as every reader presents it), its view and its derived property."""
    rows = [presented_row(conn, element_row(conn, type_id(spec['type'])))]
    if spec['view']:
        rows.append(element_row(conn, view_id(spec['view'])))
    if spec['measure'] and spec['measure'].startswith('derived:'):
        rows.append(element_row(conn, derived_id(spec['type'], spec['measure'][len('derived:'):])))
    return rows


def _waiting(conn, spec: dict) -> list[dict]:
    """The definitions it reads that are not confirmed now (one that is gone counts as waiting too: it cannot be confirmed, so it is the first one named)."""
    return [r for r in _definitions(conn, spec) if r is None or r['state'] != 'confirmed']


def readable(conn, spec: dict, user: dict | None) -> bool:
    """Whether this person may read the watch: its type, its view and its derived property as their own pages decide (or, for a viewer, one that waits for a
    confirmer after it was confirmed), and not a property kept from them."""
    type_row = element_row(conn, type_id(spec['type']))
    if type_row is None or not (_visible(conn, type_row, user) or waiting_for_viewer(conn, type_row, user)):
        return False
    measure = spec['measure']
    if measure and not measure.startswith('derived:') and measure in hidden_columns(conn, type_row['element_id'], user):
        return False
    if spec['view']:
        row = element_row(conn, view_id(spec['view']))
        if row is None or not (view_visible(conn, row, user) or view_waiting_for_viewer(conn, row, user)):
            return False
    if measure and measure.startswith('derived:'):
        row = element_row(conn, derived_id(spec['type'], measure[len('derived:'):]))
        if row is None:
            return False
        waits = user is not None and user['role'] == 'viewer' and row['state'] != 'confirmed' and was_confirmed(conn, row['element_id'])
        if not (derived_visible(conn, row, user) or (waits and not reads_hidden(conn, row['element_id'], user, _content(row)))):
            return False
    return True


def _datasets(conn, spec: dict) -> set[str]:
    out = set()
    for row in _definitions(conn, spec):
        if row is None or not row.get('content_json'):
            continue
        content = _content(row)
        for english in content.get('types') or [content.get('type') if row['element_id'].startswith('derived:') else None]:
            t = element_row(conn, type_id(english)) if english else None
            if t is not None:
                out.add(_content(t)['dataset'])
        if 'dataset' in content and row['element_id'].startswith('objtype:'):
            out.add(content['dataset'])
    return out


# --- words --------------------------------------------------------------------------------------------------------------------------------------------

def _number_text(value) -> str:
    if value is None:
        return tr('（没有）', '(none)')
    if isinstance(value, float):
        value = round(value, 6)
        if value.is_integer():
            value = int(value)
    return str(value)


def when_text(when: dict) -> str:
    if when['op'] == 'changed':
        return tr(f'变化超过 {_number_text(when["by"])} 时', f'when it moves by more than {_number_text(when["by"])}')
    return tr(f'{COMPARE_SIGNS[when["op"]]} {_number_text(when["value"])} 时', f'when it is {COMPARE_SIGNS[when["op"]]} {_number_text(when["value"])}')


def _measure_name(conn, spec: dict) -> str | None:
    measure = spec['measure']
    if not measure:
        return None
    if measure.startswith('derived:'):
        row = element_row(conn, derived_id(spec['type'], measure[len('derived:'):]))
        return _content(row)['name'] if row else measure
    row = element_row(conn, type_id(spec['type']))
    return next((p['name'] for p in _content(row)['properties'] if p['column'] == measure), measure) if row else measure


def _what(conn, spec: dict) -> str:
    row = element_row(conn, type_id(spec['type']))
    type_name = _content(row)['name'] if row else spec['type']
    word = FN_WORDS[spec['fn']]
    measure = _measure_name(conn, spec)
    where = tr(f'{type_name}（视图“{spec["view"]}”）', f'{type_name} (view "{spec["view"]}")') if spec['view'] else type_name
    return tr(f'{where}的{measure}{word}' if measure else f'{where}的{word}', f'{word} of {measure} of {where}' if measure else f'{word} of {where}')


def _waiting_text(conn, w: dict, rows: list, person: dict | None) -> str:
    """What a person is told of a watch whose definitions wait, by the refusal rule of questions."""
    from ontology_poc_generator.workspace_questions import VIEWERS_TOLD_WHAT_WAITS
    name = w['name']
    first = next((r for r in rows if r is not None), None)
    if first is None or (person is not None and person['role'] == 'viewer' and not VIEWERS_TOLD_WHAT_WAITS):
        return tr(f'提醒“{name}”看的数在等一个定义被确认，这次没有给数。', f'The number the watch "{name}" follows is waiting for a definition to be confirmed, so no number is given this time.')
    who = tr('、', ', ').join(_confirmers(conn, first, person)[1]) or tr('有权限确认的人', 'someone who may confirm')
    label = _label(conn, first['element_id'])
    return tr(f'提醒“{name}”看的定义在等确认：{label}现在不是已确认的状态，{who} 可以确认它。这次没有给数。',
              f'The definition the watch "{name}" follows is waiting for confirmation: {label} is not confirmed now, and {who} can confirm it. No number is given this time.')


# --- defining one -------------------------------------------------------------------------------------------------------------------------------------

def _clean(conn, payload: dict, user: dict | None) -> tuple[str, dict]:
    name = payload.get('name').strip() if isinstance(payload.get('name'), str) else ''
    if not name or len(name) > MAX_NAME or not name.isprintable():
        raise TypeRefused(tr(f'提醒的名字要写 1 到 {MAX_NAME} 个字，不能换行', f'A watch name must be 1 to {MAX_NAME} characters, on one line'))
    if (code := refused_in_name(name, 'name')):
        raise TypeRefused(refusal(tr('提醒的名字', 'The watch name'), code))
    name = name if unchanged(name, 'name') else stored_form(name)   # NFC with one space; the old watch's own name as it was written
    fn = payload.get('fn') or 'count'
    if fn not in FNS:
        raise TypeRefused(tr('统计方式只能是 count、sum、avg、min、max', 'The statistic must be count, sum, avg, min or max'))
    query = normalize_query({'type': payload.get('type'), 'view': payload.get('view') or None})
    chart = normalize_chart({'kind': 'number', 'measure': payload.get('measure') or None, 'fn': fn})
    spec = {'type': query['type'], 'view': query['view'], 'measure': chart['measure'], 'fn': fn}
    got = explore_chart(conn, user, query, chart)   # works out for this person now, or says why not
    if _waiting(conn, spec) or not got['standing']['confirmed']:
        raise TypeRefused(tr('只能提醒已确认的数：它读的类型、视图或派生属性现在还没有确认', 'A watch follows a confirmed number only: the type, view or derived property it reads is not confirmed now'), 409)
    when = payload.get('when')
    from ontology_poc_generator.notices import _number
    if not isinstance(when, dict) or when.get('op') not in (*THRESHOLDS, 'changed'):
        raise TypeRefused(tr('什么时候提醒要写 {op: gt|ge|lt|le, value} 或 {op: changed, by}', 'When to tell must be {op: gt|ge|lt|le, value} or {op: changed, by}'))
    amount = _number(when.get('by') if when['op'] == 'changed' else when.get('value'))
    if amount is None or (when['op'] == 'changed' and amount < 0):
        raise TypeRefused(tr('提醒的界限要写一个数（变化量不能是负数）', 'The threshold must be a number (an amount of change cannot be negative)'))
    amount = int(amount) if amount.is_integer() else amount
    spec['when'] = {'op': 'changed', 'by': amount} if when['op'] == 'changed' else {'op': when['op'], 'value': amount}
    channel = payload.get('channel') or 'in_app'
    if channel not in CHANNELS:
        raise TypeRefused(tr('通知方式只能是 in_app、email 或 both', 'The channel must be in_app, email or both'))
    spec['channel'] = channel
    recipients = payload.get('recipients') or []
    active = {u['id'] for u in list_users(conn) if not u['disabled']}
    if not isinstance(recipients, list) or len(recipients) > MAX_RECIPIENTS or not all(isinstance(i, int) and not isinstance(i, bool) and i in active for i in recipients):
        raise TypeRefused(tr(f'通知的人要写在用账号的 id，最多 {MAX_RECIPIENTS} 个', f'Recipients must be ids of active accounts, at most {MAX_RECIPIENTS}'))
    spec['recipients'] = sorted(set(recipients))
    return name, spec


def _found(conn, payload: dict, user: dict | None) -> dict:
    w = _one(conn, payload.get('id'))
    if w is None or not readable(conn, w['spec'], user):
        raise TypeRefused(tr('没有这个提醒', 'There is no such watch'), 404)
    return w


def _write(conn, fn) -> object:
    conn.execute('BEGIN IMMEDIATE')
    try:
        out = fn()
        conn.execute('COMMIT')
        return out
    except BaseException:
        conn.execute('ROLLBACK')
        raise


def create(conn, user: dict | None, payload: dict) -> dict:
    name, spec = _clean(conn, payload, user)
    if twin(name, [w['name'] for w in _rows(conn)]) is not None:   # in any spelling that reads the same (name_text.twin)
        raise TypeRefused(tr(f'已经有叫“{name}”的提醒了', f'There is already a watch called "{name}"'), 409)
    who = (user or {}).get('display_name') or tr('未署名', 'unsigned')

    def write():
        ensure_schema(conn)
        at = now_text()
        watch_id = conn.execute('INSERT INTO watch(name, owner_id, owner, spec_json, version, created_at, updated_at) VALUES (?, ?, ?, ?, 1, ?, ?)',
                                (name, (user or {}).get('id'), who, json.dumps(spec, ensure_ascii=False), at, at)).lastrowid
        log_line(conn, who, f'watch:{watch_id}', 'watch_created', None, {'name': name, **spec})
        return watch_id
    return view(conn, _one(conn, _write(conn, write)), user)


def update(conn, user: dict | None, payload: dict) -> dict:
    w = _found(conn, payload, user)
    if not _may_change(user, w):
        raise TypeRefused(tr('只有建这个提醒的人或管理员能改它', 'Only the person who made this watch or an admin can change it'), 403)
    if payload.get('version') != w['version']:
        raise TypeRefused(tr('这个提醒在你打开之后被改了，请刷新后再改', 'This watch was changed after you opened it. Refresh and edit again'), 409)
    with keeping(w):   # a name it already holds is not refused again by a newer rule
        name, spec = _clean(conn, payload, user)
    if name != w['name'] and twin(name, [r[0] for r in conn.execute('SELECT name FROM watch WHERE id != ?', (w['id'],))]) is not None:
        raise TypeRefused(tr(f'已经有叫“{name}”的提醒了', f'There is already a watch called "{name}"'), 409)
    who = (user or {}).get('display_name') or tr('未署名', 'unsigned')

    def write():
        conn.execute('UPDATE watch SET name = ?, spec_json = ?, version = version + 1, updated_at = ? WHERE id = ?', (name, json.dumps(spec, ensure_ascii=False), now_text(), w['id']))
        log_line(conn, who, f'watch:{w["id"]}', 'watch_changed', {'name': w['name'], **w['spec']}, {'name': name, **spec})
    _write(conn, write)
    return view(conn, _one(conn, w['id']), user)


def delete(conn, user: dict | None, payload: dict) -> dict:
    w = _found(conn, payload, user)
    if not _may_change(user, w):
        raise TypeRefused(tr('只有建这个提醒的人或管理员能删它', 'Only the person who made this watch or an admin can delete it'), 403)
    who = (user or {}).get('display_name') or tr('未署名', 'unsigned')

    def write():
        conn.execute('DELETE FROM watch WHERE id = ?', (w['id'],))
        conn.execute('DELETE FROM watch_subscriber WHERE watch_id = ?', (w['id'],))
        log_line(conn, who, f'watch:{w["id"]}', 'watch_deleted', {'name': w['name'], **w['spec']}, None)
    _write(conn, write)
    return {'ok': True}


def subscribe(conn, user: dict | None, payload: dict) -> dict:
    w = _found(conn, payload, user)
    on = payload.get('on')
    if not isinstance(on, bool) or user is None or user.get('id') is None:
        raise TypeRefused(tr('on 要写 true 或 false', 'on must be true or false'))

    def write():
        if on:
            conn.execute('INSERT OR IGNORE INTO watch_subscriber(watch_id, user_id, at) VALUES (?, ?, ?)', (w['id'], user['id'], now_text()))
        else:
            conn.execute('DELETE FROM watch_subscriber WHERE watch_id = ? AND user_id = ?', (w['id'], user['id']))
        log_line(conn, user['display_name'], f'watch:{w["id"]}', 'watch_subscribed' if on else 'watch_unsubscribed', None, {'name': w['name']})
    _write(conn, write)
    return view(conn, w, user)


# --- running ------------------------------------------------------------------------------------------------------------------------------------------

def _last_values(conn, watch_id: int) -> dict:
    """Each person's number in the last run that worked numbers out."""
    for (detail,) in conn.execute("SELECT detail_json FROM notify_run WHERE kind = 'watch' AND subject = ? AND outcome IN ('sent', 'nothing', 'nobody') ORDER BY id DESC LIMIT 1",
                                  (f'watch:{watch_id}',)):
        return (json.loads(detail) if detail else {}).get('values') or {}
    return {}


def _last_outcome(conn, watch_id: int) -> str | None:
    row = conn.execute("SELECT outcome FROM notify_run WHERE kind = 'watch' AND subject = ? ORDER BY id DESC LIMIT 1", (f'watch:{watch_id}',)).fetchone()
    return row[0] if row else None


def _fires(when: dict, value, before) -> bool:
    if value is None:
        return False
    holds = lambda v: v is not None and {'gt': v > when.get('value', 0), 'ge': v >= when.get('value', 0), 'lt': v < when.get('value', 0), 'le': v <= when.get('value', 0)}.get(when['op'], False)
    if when['op'] == 'changed':
        return before is not None and abs(float(value) - float(before)) > when['by']
    return holds(float(value)) and (before is None or not holds(float(before)))


def _audience(conn, w: dict) -> list[dict]:
    wanted = set(w['spec']['recipients']) | {u for (u,) in conn.execute('SELECT user_id FROM watch_subscriber WHERE watch_id = ?', (w['id'],))}
    return [p for p in list_users(conn) if p['id'] in wanted and not p['disabled']]


def _value_text(conn, w: dict, value, before) -> str:
    said = tr(f'提醒“{w["name"]}”：{_what(conn, w["spec"])}现在是 {_number_text(value)}', f'Watch "{w["name"]}": {_what(conn, w["spec"])} is now {_number_text(value)}')
    if before is not None:
        moved = float(value) - float(before)
        sign = '+' if moved >= 0 else '-'
        said += tr(f'（上次 {_number_text(before)}，变化 {sign}{_number_text(abs(moved))}）', f' (was {_number_text(before)}, a change of {sign}{_number_text(abs(moved))})')
    return said + tr(f'。提醒条件：{when_text(w["spec"]["when"])}。', f'. Told {when_text(w["spec"]["when"])}.')


def run(conn, w: dict, trigger: str, by: dict | None = None) -> dict:
    """Work the watch out once and tell who should hear. Writes the run, the notices, the e-mails queued and a log line, in one write; then wakes the sender.
    by: the person who pressed run, whose account the log line keeps (its signature stays 'system': a run is the service's work)."""
    spec = w['spec']
    subject = f'OntoPoc: {w["name"]}'

    def write():
        run_id = open_run(conn, 'watch', f'watch:{w["id"]}', None, trigger)
        people = _audience(conn, w)
        waiting = _waiting(conn, spec)
        values: dict[str, object] = {}
        if waiting:
            if _last_outcome(conn, w['id']) in ('waiting', 'still_waiting'):
                outcome = close_run(conn, run_id, 'still_waiting', detail={'values': {}})
            else:
                for person in people:
                    if not readable(conn, spec, person):
                        skip(conn, run_id, person['id'], 'no_access')
                        continue
                    send(conn, run_id, person, spec['channel'], f'watch:{w["id"]}', None, kept_in_both(lambda: _waiting_text(conn, w, waiting, person)), subject)
                close_run(conn, run_id, 'waiting', detail={'values': {}})
                outcome = 'waiting'
        else:
            before = _last_values(conn, w['id'])
            query, chart = normalize_query({'type': spec['type'], 'view': spec['view']}), normalize_chart({'kind': 'number', 'measure': spec['measure'], 'fn': spec['fn']})
            told = 0
            for person in people:
                if not readable(conn, spec, person):
                    skip(conn, run_id, person['id'], 'no_access')
                    continue
                try:
                    with acting_as(person):   # this person's number is their work, whoever's write set the run off (reader_rows)
                        got = explore_chart(conn, person, query, chart)   # over the rows this person may read
                except TypeRefused:
                    skip(conn, run_id, person['id'], 'no_access')
                    continue
                if not got['standing']['confirmed']:
                    skip(conn, run_id, person['id'], 'no_access')
                    continue
                value = got.get('value')
                values[str(person['id'])] = value
                was = before.get(str(person['id']))
                if _fires(spec['when'], value, was):
                    told += send(conn, run_id, person, spec['channel'], f'watch:{w["id"]}', None, kept_in_both(lambda: _value_text(conn, w, value, was)), subject)
            outcome = close_run(conn, run_id, 'sent' if told else 'nothing', detail={'values': values})
        # in the audit log: that it ran and why, not what came of it (the outcome says whether someone's number crossed; the run record keeps it)
        log_line(conn, 'system', f'watch:{w["id"]}', 'watch_run', None, {'run': run_id, 'trigger': trigger}, user_id=by['id'] if by else None)
        return run_id
    run_id = _write(conn, write) if not conn.in_transaction else write()
    if not conn.in_transaction:   # e-mail goes from the service's sender once the run is committed, never from here
        notice_email.wake(conn)
    return _run_view(conn, run_id)


def run_now(conn, user: dict | None, payload: dict) -> dict:
    w = _found(conn, payload, user)
    done = run(conn, w, 'manual', user)
    return {'run': done if _outcomes_readable(conn, w['spec'], user) else {k: done[k] for k in ('id', 'at', 'trigger')}}


def after_refresh(conn, names: list[str]) -> None:
    """Every watch that reads one of these datasets, once, after an operation that wrote new versions of them. A watch that fails is left for the next refresh
    and the service's log says which; it never stops the operation."""
    wanted = set(names)
    for w in _rows(conn):
        try:
            if _datasets(conn, w['spec']) & wanted:
                run(conn, w, 'new_version')
        except Exception as exc:
            if conn.in_transaction:
                try:
                    conn.execute('ROLLBACK')
                except Exception:
                    pass
            print(f'watch {w["id"]} after new data: {type(exc).__name__}: {exc}', file=sys.stderr, flush=True)


# --- reading ------------------------------------------------------------------------------------------------------------------------------------------

def _run_view(conn, run_id: int) -> dict:
    run_id, at, trigger, outcome = conn.execute('SELECT id, at, trigger, outcome FROM notify_run WHERE id = ?', (run_id,)).fetchone()
    return {'id': run_id, 'at': at, 'trigger': trigger, 'outcome': outcome, 'counts': run_counts(conn, run_id)}


def _outcomes_readable(conn, spec: dict, user: dict | None) -> bool:
    """Whether this person may see what came of each run: a builder no row rule limits on any type the number reads. An outcome says whether someone's number,
    over the rows they may read, crossed the line."""
    if not _is_builder(user):
        return False
    for row in _definitions(conn, spec):
        if row is None or not row.get('content_json'):
            continue
        content = _content(row)
        for english in content.get('types') or [content.get('type') if row['element_id'].startswith('derived:') else content.get('english_name')]:
            if english and restriction(conn, type_id(english), user) is not None:
                return False
    return restriction(conn, type_id(spec['type']), user) is None


def view(conn, w: dict, user: dict | None, with_runs: bool = False) -> dict:
    spec = w['spec']
    builder = _is_builder(user)
    outcomes = _outcomes_readable(conn, spec, user)
    names = {u['id']: u['display_name'] for u in list_users(conn)}
    type_row = element_row(conn, type_id(spec['type']))
    waiting = _waiting(conn, spec)
    last = conn.execute("SELECT at, outcome, detail_json FROM notify_run WHERE kind = 'watch' AND subject = ? ORDER BY id DESC LIMIT 1", (f'watch:{w["id"]}',)).fetchone()
    mine = (json.loads(last[2]) if last and last[2] else {}).get('values', {}).get(str((user or {}).get('id'))) if last else None
    subscribed = user is not None and conn.execute('SELECT 1 FROM watch_subscriber WHERE watch_id = ? AND user_id = ?', (w['id'], user.get('id'))).fetchone() is not None
    out = {'id': w['id'], 'name': w['name'], 'owner': w['owner'], 'mine': _may_change(user, w), 'type': spec['type'], 'type_name': _content(type_row)['name'] if type_row else spec['type'],
           'view': spec['view'], 'measure': spec['measure'], 'measure_name': _measure_name(conn, spec), 'fn': spec['fn'], 'when': spec['when'], 'when_text': when_text(spec['when']),
           'what': _what(conn, spec), 'channel': spec['channel'], 'channel_text': CHANNEL_WORDS[spec['channel']],
           'recipients': [{'id': i, 'name': names.get(i, f'#{i}')} for i in spec['recipients']] if builder else [],
           'subscribed': subscribed, 'state': 'waiting' if waiting else 'confirmed', 'waiting_text': _waiting_text(conn, w, waiting, user) if waiting else None,
           'last': ({'at': last[0], 'outcome': last[1], 'value': mine} if outcomes else {'at': last[0], 'value': mine}) if last else None, 'version': w['version']}
    if with_runs:
        out['runs'] = [_run_view(conn, r) for (r,) in conn.execute("SELECT id FROM notify_run WHERE kind = 'watch' AND subject = ? ORDER BY id DESC LIMIT ?",
                                                                    (f'watch:{w["id"]}', RUNS_SHOWN))] if outcomes else []
    return out


def listing(conn, user: dict | None) -> dict:
    people = [{'id': u['id'], 'name': u['display_name']} for u in list_users(conn) if not u['disabled']] if _is_builder(user) else []
    return {'watches': [view(conn, w, user) for w in _rows(conn) if readable(conn, w['spec'], user)], 'can_create': _is_builder(user), 'people': people}


def detail(conn, user: dict | None, watch_id: int) -> dict:
    return view(conn, _found(conn, {'id': watch_id}, user), user, with_runs=True)


def notice_link(conn, name: str, user: dict | None) -> dict | None:
    """The watch a notice came from, while this person may still read it; None takes the notice away."""
    try:
        w = _one(conn, int(name[len('watch:'):]))
    except ValueError:
        return None
    return {'id': w['id'], 'name': w['name']} if w is not None and readable(conn, w['spec'], user) else None
