"""A long question run as a background task (row 34). The ask returns at once with a task id; the question in steps runs in its own thread under the asker's access,
and the task row says how far it is: the steps done and the step now running. The Tasks page lists the asker's own tasks (an admin sees every one), and
GET /api/workspace/ask/tasks/<id> gives one to its asker (or an admin), whoever may not open the Tasks page. When the run ends the asker gets a notice (the
`notice` table, subject askrun:<id>); the finished answer is an ordinary kept answer and opens by its id.

Access is read when the run starts and again when it ends. At the start the asker's row rules and kept columns on every type they may see are kept with the task
(`access_json`). When the run ends, the kept answer's `rules` and `hidden_columns` are set to those of the start (a type the asker could not see at the start counts as
changed), and the answer is reopened as its asker would reopen it (workspace_questions.reopen): if they lost a type, got a column kept from them or a different row
rule meanwhile, reopening withholds it, so the task ends `withheld`, shows no answer and the notice says so; the kept answer stays withheld whenever it is opened.

A task still `running` in a service that is not running it (a restart cut it off) reads as `interrupted`, as a modelling job does."""
from __future__ import annotations

import json
import sys
import threading
from datetime import datetime, timezone

from ontology_poc_generator.accounts import transaction
from ontology_poc_generator.lang import tr
from ontology_poc_generator import workspace_questions as wq
from ontology_poc_generator.workspace_questions import QaRefused

SCHEMA = '''CREATE TABLE IF NOT EXISTS ask_task (
    id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, who TEXT, question TEXT NOT NULL, phase TEXT NOT NULL, done INTEGER NOT NULL DEFAULT 0, current INTEGER,
    started_at TEXT NOT NULL, ended_at TEXT, question_id INTEGER, error TEXT, access_json TEXT NOT NULL)'''
RUNNING: set[int] = set()   # the tasks this process is running now: read and changed only under _LOCK
_LOCK = threading.Lock()   # the count of a person's runs and the new run's place are one step
_FLIGHT = threading.Condition()   # how many runs have a place and have not yet landed (their thread is done, its connections closed): idle() waits for none
_FLYING = [0]
RUN_LIMIT = 2   # runs one person may have going at once
TITLE_LIMIT = 200


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def has_table(conn) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'ask_task'").fetchone() is not None


def _who(user: dict | None) -> int | None:
    return user.get('id') if user is not None else None


def _sees_all(user: dict | None) -> bool:
    """An admin signed in as a person sees every run's owner, state and progress; a token (an admin's too) sees only its own owner's, as the history and the Model page treat one."""
    return user is not None and user.get('role') == 'admin' and user.get('token_id') is None


def _active(conn, user: dict | None) -> bool:
    """Whether the asker may still act: their account is not disabled, and a token they asked with is not revoked or past its end."""
    if user is None or user.get('id') is None:
        return True
    row = conn.execute('SELECT disabled FROM user WHERE id = ?', (user['id'],)).fetchone()
    if row is None or row[0]:
        return False
    if user.get('token_id') is not None:
        token = conn.execute('SELECT revoked_at, expires_at FROM api_token WHERE id = ?', (user['token_id'],)).fetchone()
        if token is None or token[0] is not None or (token[1] and datetime.now(timezone.utc) >= datetime.fromisoformat(token[1])):
            return False
    return True


def _access(sc: dict) -> dict:
    """{type: {'rules': its row rule as a list, 'hidden': the columns kept from this asker}} for every type they may see now: what a run started under."""
    return {k: {'rules': wq._limit_list(t['limit']), 'hidden': sorted(t['hidden'])} for k, t in sc['types'].items()}


def begin(conn, user: dict | None, question, sc: dict | None = None) -> int:
    """A task for this question, running: the question as asked (QaRefused when it is not one), the access it starts under. QaRefused (429) when this person already
    has RUN_LIMIT runs going; counting them and taking the new run's place are one step (under _LOCK, in one write), so asks that arrive together cannot pass the
    cap. Called before the ask is charged; `cancel` gives the place back if the charge is refused."""
    question = wq._clean_question(question)
    access = _access(sc if sc is not None else wq.scope(conn, user))
    conn.execute(SCHEMA)
    with _LOCK:
        with transaction(conn):
            going = conn.execute("SELECT id FROM ask_task WHERE user_id IS ? AND phase = 'running'", (_who(user),)).fetchall()
            if sum(1 for (i,) in going if i in RUNNING) >= RUN_LIMIT:
                raise QaRefused(tr(f'你已经有 {RUN_LIMIT} 个问题在后台运行，等其中一个跑完再开新的。', f'You already have {RUN_LIMIT} questions running in the background. Start another when one has finished.'), 429)
            task = conn.execute('INSERT INTO ask_task(user_id, who, question, phase, started_at, access_json) VALUES (?, ?, ?, ?, ?, ?)',
                                (_who(user), (user or {}).get('display_name'), question, 'running', _now(), json.dumps(access, ensure_ascii=False))).lastrowid
        RUNNING.add(task)
    with _FLIGHT:
        _FLYING[0] += 1
    return task


def cancel(conn, task: int) -> None:
    """A task that never started (its ask was refused when it came to be charged): its place is given back and its row removed."""
    with _LOCK:
        RUNNING.discard(task)
    with transaction(conn):
        conn.execute('DELETE FROM ask_task WHERE id = ?', (task,))
    landed()


def landed() -> None:
    """The thread of a run is done and has closed what it opened."""
    with _FLIGHT:
        _FLYING[0] -= 1
        _FLIGHT.notify_all()


def idle(timeout: float = 60) -> bool:
    """Waits until every run that took a place has landed (tests: a service's folder is removed only when nothing still writes in it). True when none is left."""
    with _FLIGHT:
        return _FLIGHT.wait_for(lambda: _FLYING[0] <= 0, timeout)


def progress(conn, task: int, done: int, current: int | None) -> None:
    with transaction(conn):
        conn.execute('UPDATE ask_task SET done = ?, current = ? WHERE id = ? AND phase = ?', (done, current, task, 'running'))


def _end(conn, task: int, state: str, question_id: int | None, error: str | None, done: int | None = None) -> None:
    with transaction(conn):
        conn.execute('UPDATE ask_task SET phase = ?, ended_at = ?, question_id = ?, error = ?, current = NULL, done = COALESCE(?, done) WHERE id = ?',
                     (state, _now(), question_id, error, done, task))
    with _LOCK:
        RUNNING.discard(task)


def _told(conn, user: dict | None, task: int, state: str, question: str, error: str | None = None) -> None:
    """The asker's notice that the run ended: the question as they typed it, and how it ended (the answer's own words are in the answer, not here)."""
    from ontology_poc_generator import notices
    if user is None or user.get('id') is None:   # nobody signed in: nobody to tell
        return
    shown = question if len(question) <= 60 else question[:57] + '...'
    if state == 'done':
        text = lambda: tr(f'你的问题“{shown}”问完了，可以打开看结果。', f'Your question "{shown}" has finished; open it to see the answer.')
    elif state == 'withheld':
        text = lambda: tr(f'你的问题“{shown}”问完了，但你的数据权限在这期间变了，这次的结果不再显示。请再问一次。',
                          f'Your question "{shown}" has finished, but your access changed while it ran, so this result is not shown. Ask again.')
    else:
        text = lambda: tr(f'你的问题“{shown}”没有问成：{error}', f'Your question "{shown}" could not be answered: {error}')
    with transaction(conn):
        conn.execute('INSERT INTO notice(user_id, at, action_name, record_id, text) VALUES (?, ?, ?, NULL, ?)', (user['id'], _now(), f'askrun:{task}', notices.kept_in_both(text)))


def finish(conn, task: int, user: dict | None, body: dict) -> str:
    """The run ended with this answer (kept under `body['id']`, or not kept): the access the asker has now is compared with the access it started under, as reopening
    compares it. Returns the state the task ended in, 'done' or 'withheld'."""
    row = conn.execute('SELECT question, access_json FROM ask_task WHERE id = ?', (task,)).fetchone()
    question, started = row[0], json.loads(row[1])
    question_id = body.get('id') if isinstance(body.get('id'), int) else None
    state = 'done' if _active(conn, user) else 'withheld'   # asked by someone since deactivated, or with a token since revoked: nothing is shown or sent
    if question_id is not None and state == 'done':
        with transaction(conn):
            kept = conn.execute('SELECT answer_json FROM qa_question WHERE id = ?', (question_id,)).fetchone()
            if kept is not None:
                record = json.loads(kept[0])
                for key, name in (('rules', 'rules'), ('hidden_columns', 'hidden')):   # what the answer was worked out under: the start's, a type unseen then counts as changed
                    record[key] = {k: started[k][name] if k in started else ['?'] for k in (record.get(key) or {})}
                conn.execute('UPDATE qa_question SET answer_json = ? WHERE id = ?', (json.dumps(record, ensure_ascii=False), question_id))
        try:
            shown = wq.reopen(conn, user, question_id)
        except QaRefused:
            shown = {'withheld': {}}
        if 'withheld' in shown:
            state = 'withheld'
    total = len(body.get('trace') or []) or None
    _end(conn, task, state, question_id if state == 'done' else None, None, total)
    if _active(conn, user):
        _told(conn, user, task, state, question)
    return state


def fail(conn, task: int, user: dict | None, error: str) -> None:
    question = conn.execute('SELECT question FROM ask_task WHERE id = ?', (task,)).fetchone()[0]
    _end(conn, task, 'failed', None, error)
    _told(conn, user, task, 'failed', question, error)


def run(conn, task: int, user: dict | None, work, progress_conn) -> None:
    """`work()` answers the question (workspace_questions.ask, on `conn`): its progress is written to the task through `progress_conn`, and however it ends the task
    ends with it (never left running), and the asker is told."""
    from ontology_poc_generator import ask_steps
    ask_steps.PROGRESS.hook = lambda done, current: progress(progress_conn, task, done, current)
    try:
        body = work()
        finish(conn, task, user, body)
    except QaRefused as exc:
        fail(conn, task, user, str(exc))
    except Exception as exc:   # the task must end in a state the page can show; the service log keeps the rest
        print(f'ask task {task} stopped with {type(exc).__name__}: {exc}', file=sys.stderr, flush=True)
        fail(conn, task, user, tr('服务出了内部错误，详情见服务日志', 'The service had an internal error; see the service log for details'))
    finally:
        ask_steps.PROGRESS.hook = None


def _state(state: str, task: int) -> str:
    with _LOCK:
        gone = task not in RUNNING
    return 'interrupted' if state == 'running' and gone else state


def _view(r: tuple, user: dict | None) -> dict:
    """A run as this person sees it: its asker sees everything; an admin sees the owner, the state and the progress, not the question (the history and the tally keep other people's questions from them) or the answer."""
    task, user_id, who, question, state, done, current, started, ended, question_id, error = r
    mine = user_id == _who(user)
    return {'id': task, 'state': _state(state, task), 'question': question if mine else None, 'done': done, 'current': current, 'started_at': started, 'ended_at': ended,
            'question_id': question_id if mine else None, 'error': error if mine else None, 'who': who}


COLUMNS = 'id, user_id, who, question, phase, done, current, started_at, ended_at, question_id, error'


def status(conn, user: dict | None, task: int) -> dict:
    """One task, to its asker or an admin: QaRefused (404) for anyone else's."""
    row = conn.execute(f'SELECT {COLUMNS} FROM ask_task WHERE id = ?', (task,)).fetchone() if has_table(conn) else None
    if row is None or (row[1] != _who(user) and not _sees_all(user)):
        raise QaRefused(tr('没有这个任务', 'No such task'), 404)
    return _view(row, user)


def task_rows(conn, user: dict | None) -> list[dict]:
    """The asks run in the background as the Tasks page lists them: this person's own, or all of them for an admin."""
    if not has_table(conn):
        return []
    where, args = ('1 = 1', ()) if _sees_all(user) else ('user_id IS ?', (_who(user),))
    out = []
    for r in conn.execute(f'SELECT {COLUMNS} FROM ask_task WHERE {where} ORDER BY id DESC LIMIT 100', args):
        v = _view(r, user)
        out.append({'kind': 'ask', 'id': f'ask:{v["id"]}', 'title': (v['question'] or tr('别人提的问题', 'A question by someone else'))[:TITLE_LIMIT], 'state': v['state'], 'at': v['started_at'], 'ended_at': v['ended_at'], 'who': v['who'],
                    'done': v['done'], 'current': v['current'], 'question_id': v['question_id'], 'error': v['error'], '_order': (1, v['id'])})
    return out


def notice_link(conn, name: str, user: dict | None) -> dict | None:
    """The task a notice came from, for its own asker: where it ended and the answer to open (None when it was withheld or failed, or is no longer theirs to read)."""
    try:
        task = int(name[len('askrun:'):])
        row = conn.execute(f'SELECT {COLUMNS} FROM ask_task WHERE id = ?', (task,)).fetchone() if has_table(conn) else None
    except ValueError:
        return None
    if row is None or row[1] != _who(user):
        return None
    question_id = row[9] if row[4] == 'done' else None
    if question_id is not None:
        try:
            if 'withheld' in wq.reopen(conn, user, question_id):   # as reopening shows it now
                question_id = None
        except QaRefused:
            question_id = None
    return {'task': task, 'state': row[4], 'question_id': question_id}
