"""Shared question threads (C7): a sequence of asks and answers, kept per workspace, that every member who may read the workspace sees and may continue.

A thread is started by an ask with `thread: "new"` and continued by an ask with its id (POST /api/workspace/ask). Its turns are kept answers (qa_question), each
with the asker, the time, the agent profile used, the plan, its trace and the definitions and data it stood on, exactly as an answer outside a thread is kept;
a thread adds only which answers are its turns, in order. Threads are asked in steps (ask_steps): the follow-up mechanism that carries earlier turns is that one.

The answer cache is the risk. A kept answer was worked out under its asker's access: their row rules, hidden columns and the types they may use. So a turn is
never shown to another person as it was kept. Each turn is shown as its viewer may see it (_turn):

  - to its asker, as it was kept, re-checked against what the asker may see now (workspace_questions.reopen: withheld when their rule or a hidden column moved);
  - to an admin, as it was kept, marked with whose it is (an admin sees every row and column, so nothing kept is more than they may see);
  - to anyone else, worked out again from the turn's stored plan under the viewer's own access, with no model call (ask_steps.again): their row rules, their
    hidden columns, the types they may use, the definitions confirmed now. A turn whose plan reads anything kept from them (a type, a definition, a column) is
    "not visible to you", naming none of it; the stored numbers, the model's reading and the step purposes are never shown to them.

Why not a fingerprint of the asker's access, with stored numbers shown to a viewer whose fingerprint is the same: that is safe only while the fingerprint names
every input that decides what a person sees (type lists, row rules and the user attributes they read, hidden columns, values kept from the model, the viewer
role's stripped rows, document access, profile scopes, and whatever is added next); one input it forgets shows a stored number to someone it was not worked out
for, and nothing would say so. Working it out again goes through the code every fresh ask goes through, so a gap there is a gap in every answer, not a silent one
in the cache; the cost is re-running the stored queries (no model call) each time another person opens the turn. Rows of a list are never kept (as outside a
thread); a list worked out again for another person is shown by its count.

Continuing (earlier): the last FOLLOW_UP_TURNS turns go into the question writer's call under the continuer's access: their own turns as a follow-up carries
them (ask_steps.carry: counts and the figures the answer showed, as numbers), or dropped with a reason when one read a type they may not see now or their row
rules or hidden columns changed since; another person's turn only as its question and, when the continuer may see everything its plan read, its plan; never
another person's counts, status or figures.

Who reads which thread: every signed-in member reads every thread, except that a demo guest's threads are that guest's alone, and a token lists and reads only
the threads it started (and continues only those). The asker who started a thread, or an admin, deletes it: its kept answers go, and the log keeps one line that it
was deleted, by whom and how many turns, never a question or an answer."""
from __future__ import annotations

import contextlib
import json

from ontology_poc_generator.accounts import transaction
from ontology_poc_generator.lang import tr
from ontology_poc_generator.object_types import element_row, type_id, waiting_for_viewer
from ontology_poc_generator.type_access import hidden_columns
from ontology_poc_generator.workspace_store import log_line
from ontology_poc_generator import workspace_questions as wq

MAX_TURNS = 20   # turns one thread may hold: each opening works every other person's turn out again
LISTED = 100     # threads listed, the latest first
NEW = 'new'

# Made the first time a thread is kept, not with the workspace (as agent_requests): a workspace nobody shares a question in keeps the tables it had.
STATEMENTS = (
    '''CREATE TABLE IF NOT EXISTS qa_thread (
        id INTEGER PRIMARY KEY AUTOINCREMENT, started_at TEXT NOT NULL, started_by TEXT, user_id INTEGER, token_id INTEGER, guest INTEGER NOT NULL DEFAULT 0, last_at TEXT NOT NULL)''',
    '''CREATE TABLE IF NOT EXISTS qa_thread_turn (
        thread_id INTEGER NOT NULL, n INTEGER NOT NULL, question_id INTEGER NOT NULL UNIQUE, user_id INTEGER, token_id INTEGER, PRIMARY KEY (thread_id, n))''',
)


def _made(conn) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'qa_thread'").fetchone() is not None


@contextlib.contextmanager
def _one_moment(conn):
    """Reads of several things as one moment of the file (a deferred read transaction), which also keeps scope() from judging anything: a read writes nothing."""
    if conn.in_transaction:
        yield
        return
    conn.execute('BEGIN')
    try:
        yield
    finally:
        conn.execute('COMMIT')


def _guest(user: dict | None) -> bool:
    from ontology_poc_generator.demo import is_guest
    return is_guest(user)


def _token(user: dict | None):
    return (user or {}).get('token_id')


def _whose(user: dict | None) -> tuple[str, tuple]:
    """The threads this reader may read: a token its own; a demo guest their own; anyone else every thread but a guest's."""
    if _token(user) is not None:
        return 'token_id = ?', (_token(user),)
    if _guest(user):
        return 'user_id = ? AND guest = 1', ((user or {}).get('id'),)
    return 'guest = 0', ()


def _own(user: dict | None, user_id) -> bool:
    return user is not None and user.get('id') is not None and user['id'] == user_id


def _may_delete(user: dict | None, row: dict) -> bool:
    return user is None or user.get('role') == 'admin' or _own(user, row['user_id'])


def _row(conn, user: dict | None, thread_id: int) -> dict | None:
    if not _made(conn):
        return None
    where, args = _whose(user)
    cursor = conn.execute(f'SELECT id, started_at, started_by, user_id, token_id, last_at FROM qa_thread WHERE id = ? AND ({where})', (thread_id, *args))
    found = cursor.fetchone()
    return dict(zip([c[0] for c in cursor.description], found)) if found else None


def _missing() -> wq.QaRefused:
    return wq.QaRefused(tr('没有这个对话', 'There is no such thread'), 404)


# --- asking in a thread -------------------------------------------------------------------------------------------------------------------------------

def clean(thread):
    """'new', or a thread id; QaRefused (400) for anything else."""
    if thread == NEW:
        return NEW
    if isinstance(thread, bool) or not isinstance(thread, int) or not 0 < thread < 10 ** 15:
        raise wq.QaRefused(tr('thread 写 "new"（开一个新对话）或对话的编号', 'thread is "new" (to start a thread) or the number of a thread'))
    return thread


def check_ask(conn, user: dict | None, thread, writes, conversation, link, profile, test):
    """An ask in a thread, checked before the budget is spent and before the model is asked: 'new' or the id of a thread this person may read and continue.
    A thread is asked in steps, not through an agent link or a profile's test chat, and not beside a conversation (the thread is the conversation)."""
    thread = clean(thread)
    if conversation is not None:
        raise wq.QaRefused(tr('thread 和 conversation 不能一起用：对话本身就带着前几轮', 'thread and conversation do not go together: the thread carries its earlier turns'))
    if link is not None or test:
        raise wq.QaRefused(tr('团队对话不经智能体链接、也不在测试对话里问', 'A team thread is not asked through an agent link or in a test chat'))
    if profile is not None:
        from ontology_poc_generator import agent_profiles   # it reads workspace_questions
        steps = agent_profiles.writes_for(agent_profiles.for_asking(conn, user, profile), writes) == 'steps'
    else:
        steps = writes in (None, 'steps')
    if not steps:
        raise wq.QaRefused(tr('团队对话按步骤问（writes: steps）', 'A team thread is asked in steps (writes: steps)'))
    if thread == NEW:
        return NEW
    with _one_moment(conn):
        row = _row(conn, user, thread)
        turns = conn.execute('SELECT COUNT(*) FROM qa_thread_turn WHERE thread_id = ?', (thread,)).fetchone()[0] if row else 0
    if row is None:
        raise _missing()
    if turns >= MAX_TURNS:
        raise wq.QaRefused(tr(f'这个对话已经有 {MAX_TURNS} 轮了，请开一个新对话', f'This thread already has {MAX_TURNS} turns; start a new thread'), 409)
    return thread


def kept(conn, user: dict | None, thread, insert) -> tuple[int, dict]:
    """(the question's id, {id, turn}): the answer kept by `insert` and made the thread's next turn, in one write. A thread deleted, or full, since the ask
    began keeps nothing (404, 409)."""
    with transaction(conn):
        for statement in STATEMENTS:
            conn.execute(statement)
        now = wq._now()
        if thread == NEW:
            thread = conn.execute('INSERT INTO qa_thread(started_at, started_by, user_id, token_id, guest, last_at) VALUES (?, ?, ?, ?, ?, ?)',
                                  (now, (user or {}).get('display_name'), (user or {}).get('id'), _token(user), 1 if _guest(user) else 0, now)).lastrowid
        elif _row(conn, user, thread) is None:
            raise _missing()
        n = conn.execute('SELECT COALESCE(MAX(n), 0) + 1 FROM qa_thread_turn WHERE thread_id = ?', (thread,)).fetchone()[0]
        if n > MAX_TURNS:
            raise wq.QaRefused(tr(f'这个对话已经有 {MAX_TURNS} 轮了，请开一个新对话', f'This thread already has {MAX_TURNS} turns; start a new thread'), 409)
        question_id = insert()
        conn.execute('INSERT INTO qa_thread_turn(thread_id, n, question_id, user_id, token_id) VALUES (?, ?, ?, ?, ?)', (thread, n, question_id, (user or {}).get('id'), _token(user)))
        conn.execute('UPDATE qa_thread SET last_at = ? WHERE id = ?', (now, thread))
    return question_id, {'id': thread, 'turn': n}


# --- what another person may read of a turn ------------------------------------------------------------------------------------------------------------

def _strings(value) -> set[str]:
    if isinstance(value, dict):
        return {s for v in value.values() for s in _strings(v)}
    if isinstance(value, list):
        return {s for v in value for s in _strings(v)}
    return {value} if isinstance(value, str) else set()


def _lost(conn, user: dict | None, record: dict) -> list[str]:
    """What the turn names (types, relations, views, meanings, documents) that this person may not see now."""
    named = [*record.get('named', []), *(type_id(t['id']) for t in record.get('types', [])), *(d['id'] for d in record.get('definitions', []))]
    return [e for e in dict.fromkeys(named) if not wq._may_see(conn, user, e)]


def _reads_hidden(conn, user: dict | None, record: dict) -> bool:
    """Whether the turn's plan reads a column kept from this person: a value of its compiled queries that is the column (or ends with .column), or the column's
    name anywhere in the query text the model wrote. Errs on the side of hiding."""
    trace = record.get('trace') or []
    values = _strings([[s.get('query'), s.get('within')] for s in trace if isinstance(s, dict)])
    written = ' '.join(s['written'] for s in trace if isinstance(s, dict) and isinstance(s.get('written'), str))
    for t in record.get('types', []):
        for c in hidden_columns(conn, type_id(t['id']), user):
            if c in written or any(v == c or v.endswith('.' + c) for v in values):
                return True
    return False


def _readable(conn, user: dict | None, record: dict) -> bool:
    return not _lost(conn, user, record) and not _reads_hidden(conn, user, record)


QUESTION_HIDDEN = lambda: tr('你看不到这个问题', 'Question not visible to you')
TYPED = ('answered', 'no_data')


def _names_kept_type(conn, user: dict | None, question: str) -> bool:
    """Whether the question names (by its name, English name or another name) an object type this reader may not see."""
    for element_id, content_json in conn.execute("SELECT element_id, content_json FROM element_state WHERE element_id LIKE 'objtype:%'").fetchall():
        if wq._may_see(conn, user, element_id):
            continue
        content = json.loads(content_json or '{}')
        names = [content.get('name'), content.get('english_name'), *((n.get('name') if isinstance(n, dict) else n) for n in content.get('other_names') or [])]
        if any(isinstance(n, str) and n and n in question for n in names):
            return True
    return False


def _kept_in_workspace(conn, user: dict | None, memo: dict) -> frozenset:
    """Every object type, and every column of a type they may see, kept from this person anywhere in the workspace. Row rules hide no names: not counted."""
    key = None if user is None else (user.get('id'), user.get('role'))
    if key not in memo:
        types = [e for (e,) in conn.execute("SELECT element_id FROM element_state WHERE element_id LIKE 'objtype:%'").fetchall()]
        kept = {('type', e) for e in types if not wq._may_see(conn, user, e)}
        kept |= {('column', e, c) for e in types if ('type', e) not in kept for c in hidden_columns(conn, e, user)}
        memo[key] = frozenset(kept)
    return memo[key]


def _question_shown(conn, user: dict | None, user_id, record: dict, question: str, memo: dict | None = None) -> bool:
    """Whether this reader may read a turn's words (and so its thread's title, its list line, and the turn carried into a follow-up). Its asker and an admin
    always may. Anyone else only when both hold, failing closed: nothing in the whole workspace is kept from them (an object type they may not open, or a
    column of one they may), whatever the asker may see, then or now: row rules hide no names, so they do not count; and the kept record passes: they may
    see every type, relation, definition and column the turn names or reads, and it holds an answer worked out on types (a refused, failed or query-less
    turn is its asker's alone). The words are never scanned to decide (a name has synonyms, paraphrases and other languages); a scan for a kept name stays
    only as an extra check."""
    if user is None or user.get('role') == 'admin' or _own(user, user_id):
        return True
    if _kept_in_workspace(conn, user, {} if memo is None else memo):
        return False
    if not _readable(conn, user, record):
        return False
    if any(c in question for t in record.get('types', []) for c in hidden_columns(conn, type_id(t['id']), user)) or _names_kept_type(conn, user, question):
        return False
    return record.get('status') in TYPED and bool(record.get('types'))


def earlier(conn, user: dict | None, thread: int) -> tuple[list[dict], list[dict]]:
    """(the turns carried, the turns dropped); see carried_from_others for which of another person's turns were carried: the thread's last FOLLOW_UP_TURNS turns, oldest first, as the continuer may carry them into the call. Their own
    turn as a C6 follow-up carries it (ask_steps.carry: status, each step's count, the figures as numbers), or dropped with why when it read a type they may not
    see now or their row rules or hidden columns changed since; another person's turn as its question, with its plan only when the continuer may see all the
    plan reads. Never a row, never another person's count, status or figure, never a label of a group."""
    out, dropped, _, _ = carried_from_others(conn, user, thread)
    return out, dropped


def carried_from_others(conn, user: dict | None, thread: int) -> tuple[list[dict], list[dict], list[int], list[int]]:
    """earlier, the ids of the questions of other people's turns it carried (not the ones hidden from the continuer then: those are not carried), and the ids of
    the continuer's own turns it carried, through the ones they carried in turn."""
    from ontology_poc_generator.ask_steps import FOLLOW_UP_TURNS, carry   # it reads this module
    if not _made(conn):
        return [], [], [], []
    rows = conn.execute(f'SELECT q.id, q.user_id, q.question, q.answer_json FROM qa_thread_turn t JOIN qa_question q ON q.id = t.question_id WHERE t.thread_id = ? '
                        f'ORDER BY t.n DESC LIMIT {FOLLOW_UP_TURNS}', (thread,)).fetchall()
    out, dropped, memo, others, own = [], [], {}, [], []
    for question_id, user_id, question, kept_json in reversed(rows):
        record = json.loads(kept_json)
        if not _question_shown(conn, user, user_id, record, question, memo):   # not carried at all: the follow-up has no earlier turn for it
            continue
        if _own(user, user_id):
            line, why = carry(conn, user, record)
            if why is not None:
                dropped.append({'question_id': question_id, **why})
            else:
                out.append({'asked': question, **line})
                own.append(question_id)
                if record.get('carried_own') is not None:   # what that turn carried of the person's own, this one holds too, through it
                    own.extend(record['carried_own'])
                else:   # kept before this was recorded: each of the person's own turns before it, within the window, counts as carried
                    own.extend(i for (i,) in conn.execute(f'SELECT q.id FROM qa_thread_turn t JOIN qa_question q ON q.id = t.question_id WHERE t.thread_id = ? AND q.user_id IS ? AND t.n < '
                                                          f'(SELECT n FROM qa_thread_turn WHERE question_id = ? AND thread_id = ?)', (thread, (user or {}).get('id'), question_id, thread)))
                if record.get('carried_turns') is not None:   # the person's own turn carried: what it carried this one holds too, through it
                    others.extend(record['carried_turns'])
                elif conn.execute('SELECT 1 FROM qa_thread_turn t JOIN qa_question q ON q.id = t.question_id WHERE t.thread_id = ? AND q.user_id IS NOT ? AND t.n < '
                                  '(SELECT n FROM qa_thread_turn WHERE question_id = ? AND thread_id = ?) LIMIT 1', (thread, (user or {}).get('id'), question_id, thread)).fetchone():
                    others.append(-1)   # a turn kept before this was recorded, with another person's turn before it: unknown, so counted as carrying one
            continue
        trace = [s for s in record.get('trace') or [] if isinstance(s, dict)]
        plan = [{'step': s['step'], 'query': s.get('written')} for s in trace]
        out.append({'asked': question, **({'plan': plan} if plan else {})})
        others.append(question_id)
    return out, dropped, list(dict.fromkeys(others)), list(dict.fromkeys(own))


HIDDEN = lambda: tr('你看不到这一轮的回答：它用到了你不能看的内容。', 'Not visible to you: this answer reads something you may not see.')
AGAIN_STEP = lambda: tr('按这一轮的计划、在你能看的范围里重新算了一遍，没有再问模型', 'Worked out again from this turn\'s plan, on what you may see; the model was not asked again')
NOT_AGAIN = lambda: tr('这一轮没有可以重新算的计划。', 'This turn has no plan to work out again.')
NUMBERED = ('answered', 'no_data', 'from_documents', 'from_outside')
DROPPED = ('id', 'question', 'asked_at', 'reasoning', 'model', 'conversation', 'outside', 'outside_text', 'follow_ups')


def _hidden(reason: str | None = None, **more) -> dict:
    return {'shown': 'hidden', 'hidden': True, 'reason': reason or HIDDEN(), **more}


def _again(conn, user: dict | None, record: dict, question: str) -> dict:
    """A turn as another person (not its asker, not an admin) may see it: worked out again for them from its plan, or not visible to them."""
    lost = _lost(conn, user, record)
    if lost:
        rows = [element_row(conn, e) for e in lost]
        if all(r is not None and waiting_for_viewer(conn, r, user) for r in rows):   # a definition it stood on waits to be confirmed again: said as a fresh question would say it to them, naming nothing
            return _hidden(tr('这一轮用到的一个定义在等再确认，现在不能用。确认之后接着问。', 'A definition this answer uses is waiting to be confirmed again and cannot be used now. Continue the thread once it is confirmed.'), waiting=True)
        return _hidden()
    if _reads_hidden(conn, user, record):
        return _hidden()
    stale, changed = wq.stale_datasets(conn, record), wq.changed_definitions(conn, user, record)
    from ontology_poc_generator import ask_steps   # it reads this module
    result = ask_steps.again(conn, user, wq.scope(conn, user), record, question)
    if result is None:
        if record.get('status') in NUMBERED or record.get('outside_text'):   # an answer there is no plan to work out again from: its kept numbers or text are the asker's
            return _hidden(stale=stale, changed=changed)
        return {'shown': 'again', 'status': record.get('status'), 'reason': NOT_AGAIN(), 'stale': stale, 'changed': changed}
    if user is not None and user.get('role') == 'viewer':
        result = wq._strip_rows(result)
    answer = result.get('answer')
    if isinstance(answer, dict) and isinstance(answer.get('objects'), dict):   # a list is shown by its count: rows are read where they are listed, not from a thread
        result = {**wq._without_rows(result), 'rows_not_kept': True}
    steps = result.get('steps') or []
    if steps and not steps[0].get('failed'):
        steps = [{**steps[0], 'text': AGAIN_STEP()}, *steps[1:]]
    return {**{k: v for k, v in result.items() if k not in DROPPED}, 'steps': steps, 'shown': 'again', 'stale': stale, 'changed': changed}


def _profile(conn, user: dict | None, record: dict) -> dict | None:
    """The agent profile a turn was asked through, when this reader may see it."""
    said = record.get('profile')
    if not isinstance(said, dict):
        return None
    from ontology_poc_generator import agent_profiles   # it reads workspace_questions
    row = element_row(conn, agent_profiles.profile_id(said['id']))
    return {k: said[k] for k in ('id', 'name', 'version') if k in said} if agent_profiles.visible(row, user) else None


def _turn(conn, user: dict | None, n: int, question_id: int, user_id, token_id, asked_by, question: str, asked_at: str, kept_json: str, memo: dict | None = None) -> dict:
    record = json.loads(kept_json)
    shown = _question_shown(conn, user, user_id, record, question, memo)
    base = {'n': n, 'question_id': question_id, 'question': question if shown else QUESTION_HIDDEN(), 'asked_by': asked_by, 'asked_at': asked_at, **({'via_token': True} if token_id is not None else {})}
    profile = _profile(conn, user, record)
    if profile is not None:
        base['profile'] = profile
    if _own(user, user_id):
        shown = wq.reopen(conn, user, question_id)
        return {**base, **{k: v for k, v in shown.items() if k not in ('id', 'question', 'asked_at')}, 'shown': 'kept'}
    if user is None or user.get('role') == 'admin':
        shown = wq.reopen(conn, user, question_id, owner=False)
        return {**base, **{k: v for k, v in shown.items() if k not in ('id', 'question', 'asked_at')}, 'shown': 'kept', 'kept_for': asked_by}
    if not shown:   # another person's turn whose question is kept from this reader: nothing of it, nor of a plan written from it
        return {**base, **_hidden()}
    return {**base, **_again(conn, user, record, question)}


# --- reading ------------------------------------------------------------------------------------------------------------------------------------------

def _line(conn, row: tuple, user: dict | None, memo: dict | None = None) -> dict:
    """A thread's line: its first question only when this reader may read it (_question_shown), else the fixed words."""
    i, started_at, started_by, user_id, token_id, last_at, turns, first = row
    asked = conn.execute('SELECT user_id, question, answer_json FROM qa_question WHERE id = ?', (first,)).fetchone() if first is not None else None
    question = asked[1] if asked is not None and _question_shown(conn, user, asked[0], json.loads(asked[2]), asked[1], memo) else QUESTION_HIDDEN()
    return {'id': i, 'question': question, 'started_by': started_by, 'started_at': started_at, 'last_at': last_at, 'turns': turns,
            'mine': _own(user, user_id), 'may_delete': _may_delete(user, {'user_id': user_id}), **({'via_token': True} if token_id is not None else {})}


_LINE = ('SELECT th.id, th.started_at, th.started_by, th.user_id, th.token_id, th.last_at, (SELECT COUNT(*) FROM qa_thread_turn t WHERE t.thread_id = th.id), '
         '(SELECT t.question_id FROM qa_thread_turn t WHERE t.thread_id = th.id ORDER BY t.n LIMIT 1) FROM qa_thread th')


def listing(conn, user: dict | None) -> dict:
    """GET /api/workspace/ask/threads: the threads this reader may read, the latest first: the first question, who started it and when, its last turn's time, how
    many turns, and whether the reader may delete it. No answer: each is worked out for the reader when the thread is opened."""
    with _one_moment(conn):
        if not _made(conn):
            return {'threads': []}
        where, args = _whose(user)
        rows = conn.execute(f'{_LINE} WHERE {where} ORDER BY (SELECT MAX(t.question_id) FROM qa_thread_turn t WHERE t.thread_id = th.id) DESC, th.id DESC '   # the latest turn first:
                            f'LIMIT {LISTED}', args).fetchall()   # question ids are never reused and only grow, where a time ties within its second
        memo = {}
        return {'threads': [_line(conn, r, user, memo) for r in rows]}


def read(conn, user: dict | None, thread: int) -> dict:
    """GET /api/workspace/ask/threads/<id>: the thread and each turn as this reader may see it (_turn), in one read; 404 for one they may not read or that is gone."""
    with _one_moment(conn):
        if _row(conn, user, thread) is None:
            raise _missing()
        memo = {}
        line = _line(conn, conn.execute(f'{_LINE} WHERE th.id = ?', (thread,)).fetchone(), user, memo)
        rows = conn.execute('SELECT t.n, t.question_id, q.user_id, t.token_id, q.asked_by, q.question, q.asked_at, q.answer_json FROM qa_thread_turn t '
                            'JOIN qa_question q ON q.id = t.question_id WHERE t.thread_id = ? ORDER BY t.n', (thread,)).fetchall()
        turns = [_turn(conn, user, *r, memo) for r in rows]
    return {**line, 'turns': turns}


def delete(conn, user: dict | None, thread) -> dict:
    """POST /api/workspace/ask/threads/delete {id}: by the person who started it, or an admin. Every turn's kept answer goes (and a number the team checked against
    one of them); the log keeps one line: the thread, who deleted it, when, and how many turns. 404 for a thread this person may not read, 403 when not theirs."""
    thread = clean(thread)
    if thread == NEW:
        raise wq.QaRefused(tr('id 写对话的编号', 'id is the number of a thread'))
    was = conn.execute('PRAGMA secure_delete').fetchone()[0]
    conn.execute('PRAGMA secure_delete = ON')   # this delete only: the pages it frees are overwritten, so the deleted text does not linger in the file
    try:
        return _delete(conn, user, thread)
    finally:
        conn.execute(f'PRAGMA secure_delete = {int(was)}')


def _delete(conn, user: dict | None, thread: int) -> dict:
    with transaction(conn):
        row = _row(conn, user, thread)
        if row is None:
            raise _missing()
        if not _may_delete(user, row):
            raise wq.QaRefused(tr('只有开这个对话的人或管理员能删除它', 'Only the person who started this thread, or an admin, may delete it'), 403)
        ids = [i for (i,) in conn.execute('SELECT question_id FROM qa_thread_turn WHERE thread_id = ?', (thread,))]
        marks = ','.join('?' for _ in ids)
        if ids:
            conn.execute(f'DELETE FROM qa_question WHERE id IN ({marks})', ids)
            conn.execute(f'DELETE FROM checked_number WHERE question_id IN ({marks})', ids)
        conn.execute('DELETE FROM qa_thread_turn WHERE thread_id = ?', (thread,))
        conn.execute('DELETE FROM qa_thread WHERE id = ?', (thread,))
        log_line(conn, (user or {}).get('display_name') or tr('本机', 'This machine'), f'qa_thread:{thread}', 'qa_thread_deleted', after={'turns': len(ids)})
    return {'deleted': thread}
