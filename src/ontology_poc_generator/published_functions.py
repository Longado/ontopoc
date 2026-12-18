"""Published functions (wave 4, V1): a builder's Python table function over confirmed definitions, run in the python-table sandbox, published as a versioned
tool that a person, an agent profile and MCP can call.

    {"english_name": "order_totals", "name": "Order totals", "inputs": [{"name": "orders", "type": "order"}],
     "code": "def process(tables):\n    return [{'order_id': r['order_id'], 'double': float(r['amount']) * 2} for r in tables['orders']]",
     "columns": [{"name": "order_id", "type": "text"}, {"name": "double", "type": "decimal"}]}

An input is a confirmed definition, read as the caller may read it at the moment of the run: an object type (`type`: its own properties, the rows a row rule
leaves the caller, never a column kept from them), a view (`view`: the type's rows the view keeps), the confirmed rule items of a document (`rule_items`: one
row per item, its forms as JSON text) or a column's code meanings (`meanings`: {type, column}, one row per value). Up to three inputs, as table mode allows.
An input that is not confirmed now is refused by its name, before anything runs, on every run: a debug run, a call, a re-run.

The function is a tracked definition (workspace_store.TRACKED: `function:<English name>`): put forward by a builder at the page (a token never writes code,
access.SIGNED_IN_POSTS), published when someone who did not write or change it confirms it (access.PERSON_ONLY_POSTS, D19). Publishing makes a version: its
number is the count of confirmations, and a call always runs the content of the last confirmation, so an edit puts the function forward again and changes
nothing a caller gets until it is published again.

Every run is the python-table runner's (pipeline_python.run_table): the same gate (the admin's switch, the pinned runtime and its self-test), the same sandbox
and limits (no network, CPU, wall time and memory caps, only the standard library inside a read-only WASI filesystem) and the same output checks. No model is
asked anywhere here; a record says so (model_calls 0). Each run keeps a record (function_run): the definition it ran (code, inputs, columns), the code's hash
and the step's hash, each input's definition version, dataset version, row count and the SHA-256 of the rows it read, whose view it read through (the person,
and the token and profile when an agent called), the time, the outcome and the SHA-256 of the output bytes. A re-run of a record runs the record's own
definition over the inputs as they are now, refuses when an input moved (another version, other rows), and says whether the output bytes are identical.

A token calls a published function only through a confirmed agent profile that names it (agent_profiles `functions`) and that the token's person may use; it
never writes, tries or publishes one. A person at the page may call any published function whose inputs they may read. Output is code's, not a model's: it is
marked model-written (D-1, D36) only when an input column is, and then every output column carries the mark, as a table step's columns do."""
from __future__ import annotations

import hashlib
import json
import sqlite3
import time
import unicodedata

from ontology_poc_generator import model_ledger
from ontology_poc_generator import pipeline_llm, pipeline_python, rights
from ontology_poc_generator.agent_harness import ask_model
from ontology_poc_generator.lang import tr
from ontology_poc_generator.name_text import refusal, refused_in_name, refused_in_prose, keeping
from ontology_poc_generator.recognition import model_failure_text
from ontology_poc_generator.object_types import (
    ENGLISH_NAME, TypeRefused, _confirmers, _content, _visible, element_row, enum_id, held_note, presented_row, type_id, write_confirmation)
from ontology_poc_generator.object_views import view_id, view_visible
from ontology_poc_generator.type_access import hidden_columns, hidden_values
from ontology_poc_generator.workspace_store import SelfConfirmation, StaleElement, element_state_writes, now_text

PREFIX = 'function:'
KIND = 'function'
KINDS = ('type', 'view', 'rule_items', 'meanings')   # what an input reads
FIELDS = ('english_name', 'name', 'description', 'code', 'inputs', 'columns', 'model')
MODEL_KEYS = {'prompt', 'column'}
MODEL_ROWS = 20   # the most distinct requests a model block makes in one run: more is refused before the first call
MODEL_CHARS = 1000   # the longest text the model may answer one row with
SAMPLE_ROWS = 5   # the rows a step of a trace keeps, for the person who ran it
SAMPLE_CHARS = 200
MAX_FUNCTIONS = 200
MAX_NAME = 60
MAX_DESCRIPTION = 300
RUN_KINDS = ('debug', 'call', 'rerun')
_TABLE = ('CREATE TABLE IF NOT EXISTS function_run ('
          'id INTEGER PRIMARY KEY AUTOINCREMENT, function_id TEXT NOT NULL, kind TEXT NOT NULL CHECK (kind IN (\'debug\', \'call\', \'rerun\')), '
          'function_version INTEGER, definition_json TEXT NOT NULL, code_sha256 TEXT NOT NULL, step_sha256 TEXT NOT NULL, inputs_json TEXT NOT NULL, '
          'viewer TEXT, viewer_user_id INTEGER, token_id INTEGER, profile TEXT, at TEXT NOT NULL, ms INTEGER NOT NULL, model_calls INTEGER NOT NULL DEFAULT 0, '
          'status TEXT NOT NULL CHECK (status IN (\'ok\', \'failed\')), rows_out INTEGER, output_sha256 TEXT, model_written INTEGER NOT NULL DEFAULT 0, '
          'sandbox_json TEXT, error TEXT, rerun_of INTEGER, identical INTEGER, trace_json TEXT)')


class FunctionRefused(ValueError):
    """A request about a function that cannot be served: str() says why, in the asker's language; `status` the HTTP status; `code` a reason code an agent
    can act on (unconfirmed, no_grant, not_published, moved, ...) or None."""

    def __init__(self, message: str, status: int = 400, code: str | None = None):
        super().__init__(message)
        self.status, self.code = status, code


def _refuse(zh: str, en: str, status: int = 400, code: str | None = None):
    raise FunctionRefused(tr(zh, en), status, code)


def function_id(english: str) -> str:
    return f'{PREFIX}{english}'


def _builder(user: dict | None) -> bool:
    return user is None or user.get('role') in ('builder', 'admin')


def _token(user: dict | None) -> bool:
    return user is not None and user.get('token_id') is not None


# --- reading and writing the definition ------------------------------------------------------------------------------------------------------------------

def _reading(conn):
    """One read of the file (a deferred read transaction), or the caller's transaction."""
    class _One:
        def __enter__(self):
            self.own = not conn.in_transaction
            if self.own:
                conn.execute('BEGIN')

        def __exit__(self, *exc):
            if self.own:
                conn.execute('COMMIT')
    return _One()


def _writing(conn):
    """A transaction that reads, then writes: the write lock from its first statement."""
    class _Write:
        def __enter__(self):
            conn.execute('BEGIN IMMEDIATE')

        def __exit__(self, kind, exc, trace):
            conn.execute('ROLLBACK' if kind else 'COMMIT')
    return _Write()


def _line(value, most: int, zh: str, en: str, required: bool = True, prose: bool = False, field: str | None = None) -> str:
    """A name (prose=False: name_text.refused_in_name) or a description (prose=True: control and bidi characters only), on one line."""
    text = value.strip() if isinstance(value, str) else ''
    if (required and not text) or len(text) > most or any(unicodedata.category(c) in ('Cc', 'Zl', 'Zp') for c in text):
        _refuse(f'{zh}要写{" 1 到" if required else "最多"} {most} 个字，不能换行', f'{en} must be {"1 to " if required else "at most "}{most} characters, on one line')
    if (code := (refused_in_prose if prose else refused_in_name)(text, field)):
        raise FunctionRefused(refusal(tr(zh, en), code, prose), 400, None)
    return text


def _input_spec(given, seen: set) -> dict:
    """One input as written: {name, and one of type, view, rule_items, meanings}. 400 naming what is wrong."""
    if not isinstance(given, dict):
        _refuse('每个输入写成 {name, type|view|rule_items|meanings}', 'Each input is {name, type|view|rule_items|meanings}')
    name = given.get('name')
    if not isinstance(name, str) or not ENGLISH_NAME.fullmatch(name):
        _refuse('输入的名字（name）写 1 到 40 个字母、数字或 _，以字母开头', 'An input name is 1 to 40 letters, digits or _, starting with a letter')
    if name in seen:
        _refuse(f'输入的名字 {name} 重复了', f'The input name {name} is used twice')
    kinds = [k for k in KINDS if k in given]
    extra = sorted(set(given) - {'name', *KINDS})
    if len(kinds) != 1 or extra:
        _refuse(f'输入 {name} 要写 type、view、rule_items、meanings 中的一项，别的不写', f'The input {name} takes exactly one of type, view, rule_items, meanings, and nothing else')
    kind, value = kinds[0], given[kinds[0]]
    if kind == 'type' and not (isinstance(value, str) and ENGLISH_NAME.fullmatch(value)):
        _refuse(f'输入 {name}：type 写对象类型的英文名', f'The input {name}: type is the English name of an object type')
    if kind == 'view' and not (isinstance(value, str) and value.strip() and len(value) <= 100):
        _refuse(f'输入 {name}：view 写视图的名字', f'The input {name}: view is the name of a view')
    if kind == 'rule_items' and not (isinstance(value, str) and value.startswith('document:') and len(value) <= 100):
        _refuse(f'输入 {name}：rule_items 写文档的编号（document:…）', f'The input {name}: rule_items is the id of a document (document:...)')
    if kind == 'meanings' and not (isinstance(value, dict) and set(value) == {'type', 'column'} and all(isinstance(v, str) and v for v in value.values())):
        _refuse(f'输入 {name}：meanings 写成 {{type, column}}', f'The input {name}: meanings is {{type, column}}')
    return {'name': name, kind: value}


def _kind(spec: dict) -> str:
    return next(k for k in KINDS if k in spec)


def _element(spec: dict) -> str:
    kind = _kind(spec)
    if kind == 'type':
        return type_id(spec['type'])
    if kind == 'view':
        return view_id(spec['view'])
    if kind == 'rule_items':
        return spec['rule_items']
    return enum_id(spec['meanings']['type'], spec['meanings']['column'])


def _input_visible(conn, user: dict | None, spec: dict) -> bool:
    """Whether this person may read what the input names (confirmed or not): a type, a view or a meaning's type and column they may see; a document they may read."""
    kind = _kind(spec)
    if kind == 'type':
        row = element_row(conn, type_id(spec['type']))
        return row is not None and _visible(conn, row, user)
    if kind == 'view':
        row = element_row(conn, view_id(spec['view']))
        return row is not None and bool(row['content_json']) and view_visible(conn, row, user)
    if kind == 'rule_items':
        from ontology_poc_generator import document_answers
        return document_answers.may_read(conn, user, element_row(conn, spec['rule_items']))
    row = element_row(conn, type_id(spec['meanings']['type']))
    return (row is not None and _visible(conn, row, user) and spec['meanings']['column'] not in hidden_columns(conn, row['element_id'], user)
            and element_row(conn, _element(spec)) is not None)


def _no_input(spec: dict):
    _refuse(f'输入 {spec["name"]}：没有这个定义，或者你看不到它', f'The input {spec["name"]}: there is no such definition, or you cannot see it', 404, 'no_input')


def _check(conn, user: dict | None, payload: dict, old: dict | None = None) -> dict:
    """The function as written (an edit: what it does not say is kept), checked: names, code, inputs (each one this person may read, confirmed or not yet) and
    the declared columns, by table mode's own checks. Unknown fields are refused."""
    allowed = set(FIELDS) | {'who'} | ({'id', 'version'} if old is not None else set())
    extra = sorted(set(payload) - allowed)
    if extra:
        _refuse(f'函数没有这些字段：{"、".join(extra)}', f'A function has no field {", ".join(extra)}')
    if old is not None and 'english_name' in payload and payload['english_name'] != old['english_name']:
        _refuse('英文名不能改', 'The English name cannot be changed')
    given = {**(old or {}), **{k: payload[k] for k in FIELDS if k in payload}}
    english = given.get('english_name')
    if not isinstance(english, str) or not ENGLISH_NAME.fullmatch(english):
        _refuse('english_name 写 1 到 40 个字母、数字或 _，以字母开头', 'english_name is 1 to 40 letters, digits or _, starting with a letter')
    inputs = given.get('inputs')
    most = pipeline_python.TABLE_LIMITS['inputs']
    if not isinstance(inputs, list) or not 1 <= len(inputs) <= most:
        _refuse(f'输入（inputs）写 1 到 {most} 个', f'inputs must be 1 to {most} inputs')
    seen: set = set()
    specs = []
    for item in inputs:
        spec = _input_spec(item, seen)
        seen.add(spec['name'])
        if not _input_visible(conn, user, spec):
            _no_input(spec)
        specs.append(spec)
    step = {'id': english, 'mode': 'table', 'code': given.get('code'), 'inputs': [s['name'] for s in specs], 'columns': given.get('columns')}
    label = tr(f'函数 {english}', f'Function {english}')
    try:
        pipeline_python._check_code(step, label, 'tables')
        pipeline_python._new_columns(step, label, [], {})
    except ValueError as exc:
        raise FunctionRefused(str(exc)) from None
    columns = [{'name': c['name'], 'type': c['type']} for c in given['columns']]
    model = _model_spec(given.get('model'), [c['name'] for c in columns])
    if model:
        _no_unsent(conn, user, specs)
    return {'kind': KIND, 'english_name': english, 'name': _line(given.get('name') or english, MAX_NAME, '名称', 'The name', field='name'),
            'description': _line(given.get('description') or '', MAX_DESCRIPTION, '说明', 'The description', required=False, prose=True, field='description'), 'code': given['code'], 'inputs': specs,
            'columns': columns, **({'model': model} if model else {})}


def _model_spec(given, names: list[str]) -> dict | None:
    """The model block as written, {prompt, column}: a prompt of up to pipeline_llm.MAX_PROMPT characters whose `$column` inserts name columns the code writes, and
    the name of the one text column the model's answers fill (not one the code writes). None when there is none. 400 naming what is wrong."""
    if given is None:
        return None
    if not isinstance(given, dict) or set(given) != MODEL_KEYS:
        _refuse('模型步骤写成 {prompt, column}', 'The model block is {prompt, column}')
    prompt, column = given['prompt'], given['column']
    if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > pipeline_llm.MAX_PROMPT:
        _refuse(f'模型步骤的提示（prompt）写 1 到 {pipeline_llm.MAX_PROMPT} 个字', f'The model block prompt is 1 to {pipeline_llm.MAX_PROMPT} characters')
    if not isinstance(column, str) or not ENGLISH_NAME.fullmatch(column) or column in names:
        _refuse('模型写出来的列（column）要起一个新名字：1 到 40 个字母、数字或 _，以字母开头，不和代码写的列重名',
                'The column the model fills (column) needs a new name: 1 to 40 letters, digits or _, starting with a letter, not one the code writes')
    try:
        pipeline_llm.compile_prompt(prompt.strip(), names)
    except pipeline_llm.LlmError as exc:
        raise FunctionRefused(str(exc)) from None
    return {'prompt': prompt.strip(), 'column': column}


def _no_unsent(conn, user: dict | None, specs: list[dict]) -> None:
    """A model block may not sit on an input that has a column kept from the model (an object type's "send values to the model" off) that this person reads: code
    could carry its values into the prompt. 409 naming the inputs, never the column. A column kept from this person is not in what they read at all."""
    held = []
    for spec in specs:
        kind = _kind(spec)
        if kind == 'type':
            english = spec['type']
        elif kind == 'view':
            row = element_row(conn, view_id(spec['view']))
            english = _content(row)['type'] if row is not None and row['content_json'] else None
        elif kind == 'meanings':   # the codes and labels of one column: kept from the model when that column's values are
            element = type_id(spec['meanings']['type'])
            if spec['meanings']['column'] in hidden_values(conn, element) - hidden_columns(conn, element, user):
                held.append(spec['name'])
            continue
        else:
            continue
        element = type_id(english) if english else None
        if element and hidden_values(conn, element) - hidden_columns(conn, element, user):
            held.append(spec['name'])
    if held:
        _refuse(f'输入 {"、".join(held)} 里有标了不发送给模型的列，带模型步骤的函数不能读它', f'The input {", ".join(held)} has a column marked not to be sent to the model, so a function with a model block cannot read it', 409, 'unsent')


def _write(conn, row: dict | None, content: dict, who: str | None) -> None:
    element = function_id(content['english_name'])
    try:
        with element_state_writes(conn, [(element, 'checked', None, who, content, None, who)], {element: row['version']} if row else None):
            pass
    except StaleElement:
        _refuse('它在你看过之后被改了，请刷新后重新看一遍', 'It was changed after you looked at it. Refresh and look again', 409, 'stale')


def _person_writes(user: dict | None, what: tuple[str, str]) -> None:
    """Writing, editing and trying code is a builder's at the page: never a token (the route refuses one first; this says so again)."""
    if not _builder(user):
        _refuse(f'{what[0]}要搭建者', f'{what[1]} needs a builder', 403)
    if _token(user):
        _refuse(f'{what[0]}要由本人登录页面来做，令牌不行', f'{what[1]} is done by a person signed in to the page, not with a token', 403, 'token')


def propose(conn, user: dict | None, payload: dict, who: str | None) -> dict:
    """POST /api/workspace/functions {english_name, name?, description?, code, inputs, columns}: put forward by `who`, waiting for someone else to publish it."""
    _person_writes(user, ('写函数', 'Writing a function'))
    with _writing(conn):
        content = _check(conn, user, payload)
        if element_row(conn, function_id(content['english_name'])) is not None:
            _refuse(f'已经有英文名“{content["english_name"]}”的函数', f'There is already a function with the English name "{content["english_name"]}"', 409)
        if conn.execute('SELECT COUNT(*) FROM element_state WHERE substr(element_id, 1, ?) = ?', (len(PREFIX), PREFIX)).fetchone()[0] >= MAX_FUNCTIONS:
            _refuse(f'一个工作区最多 {MAX_FUNCTIONS} 个函数', f'A workspace holds at most {MAX_FUNCTIONS} functions', 409)
        _write(conn, None, content, who)
        return view(conn, user, element_row(conn, function_id(content['english_name'])))


def _row(conn, user: dict | None, given) -> dict:
    row = element_row(conn, function_id(given)) if isinstance(given, str) and ENGLISH_NAME.fullmatch(given) else None
    if not visible(conn, row, user):
        _refuse('没有这个函数', 'There is no such function', 404, 'no_function')
    return row


def _version(row: dict, payload: dict) -> None:
    version = payload.get('version')
    if isinstance(version, bool) or not isinstance(version, int):
        _refuse('要写你看到的版本（version）', 'Give the version you read (version)')
    if version != row['version']:
        _refuse('它在你看过之后被改了，请刷新后重新看一遍', 'It was changed after you looked at it. Refresh and look again', 409, 'stale')


def update(conn, user: dict | None, payload: dict, who: str | None) -> dict:
    """POST /api/workspace/functions/update {id, version, ...the fields to change}: any change puts it forward again as `who`'s; the published version stays
    what callers get until someone else publishes the change. The same content changes nothing."""
    _person_writes(user, ('改函数', 'Editing a function'))
    with _writing(conn):
        row = _row(conn, user, payload.get('id'))
        verdict = rights.may(conn, user, 'edit_functions', ('function', _content(row)['english_name']))   # its edit list and the person's custom role
        if not verdict.ok:
            raise FunctionRefused(verdict.text, 403, verdict.code)
        _version(row, payload)
        with keeping(_content(row)):   # a name or text it already holds is not refused again by a newer rule
            content = _check(conn, user, payload, _content(row))
        if content != _content(row):
            _write(conn, row, content, who)
        return view(conn, user, element_row(conn, row['element_id']))


def _unconfirmed(conn, user: dict | None, content: dict) -> list[str]:
    """Each input that is not confirmed now, as a sentence naming it (and what it reads that is not)."""
    out = []
    for spec in content['inputs']:
        try:
            _confirmed_input(conn, user, spec)
        except FunctionRefused as exc:
            if exc.code in ('unconfirmed', 'no_input'):
                out.append(str(exc))
            else:
                raise
    return out


def confirm(conn, user: dict | None, payload: dict, who: str | None) -> dict:
    """POST /api/workspace/functions/confirm {id, version}: published by `who` as the next version, unless they wrote or changed it since it was last published
    (403), it moved since they read it (409), or an input is not confirmed now or is kept from them (409, naming it)."""
    if not _builder(user):
        _refuse('发布函数要搭建者', 'Publishing a function needs a builder', 403)
    with _writing(conn):
        row = _row(conn, user, payload.get('id'))
        _version(row, payload)
        if row['state'] == 'confirmed':
            _refuse('已经发布了，没有新的改动', 'Already published: there is no change to publish', 409)
        content = _content(row)
        held = _unconfirmed(conn, user, content)
        if held:
            _refuse(f'现在不能发布：{"；".join(held)}', f'It cannot be published now: {"; ".join(held)}', 409, 'unconfirmed')
        try:
            write_confirmation(conn, row['element_id'], content, None, who, None, {}, version=row['version'])
        except SelfConfirmation as exc:
            raise FunctionRefused(str(exc), 403, 'self') from None
        except TypeRefused as exc:
            raise FunctionRefused(str(exc), exc.status) from None
        return view(conn, user, element_row(conn, row['element_id']))


# --- what a person reads -----------------------------------------------------------------------------------------------------------------------------------

def published(conn, element: str) -> dict | None:
    """The version callers get: {'version' (the count of confirmations), 'content', 'confirmed_by', 'confirmed_at', 'self_confirmed'}, or None when it was
    never published."""
    found = conn.execute('SELECT content_json, confirmed_by, confirmed_at, self_confirmed, (SELECT COUNT(*) FROM confirmation WHERE element_id = ?) '
                         'FROM confirmation WHERE element_id = ? ORDER BY id DESC LIMIT 1', (element, element)).fetchone()
    if found is None or not found[0]:
        return None
    return {'version': found[4], 'content': json.loads(found[0]), 'confirmed_by': found[1], 'confirmed_at': found[2], 'self_confirmed': bool(found[3])}


def visible(conn, row: dict | None, user: dict | None) -> bool:
    """A function is there for a person who may read every input it names (the draft's and the published version's); a viewer, and a token, only a published one."""
    if row is None or not row['element_id'].startswith(PREFIX) or not row['content_json']:
        return False
    out = published(conn, row['element_id'])
    if (not _builder(user) or _token(user)) and out is None:
        return False
    contents = [_content(row)] if _builder(user) and not _token(user) else []
    contents += [out['content']] if out else []
    return all(_input_visible(conn, user, spec) for c in contents for spec in c['inputs'])


def _code_sha256(content: dict) -> str:
    return pipeline_python.code_sha256(content)


def _step(content: dict) -> dict:
    return {'id': content['english_name'], 'mode': 'table', 'code': content['code'], 'inputs': [s['name'] for s in content['inputs']], 'columns': content['columns']}


def _said(content: dict, with_code: bool) -> dict:
    model = content.get('model')   # a reader who may not read the code reads where the model's text goes, not what it is asked
    return {'name': content['name'], 'description': content['description'], 'inputs': content['inputs'], 'columns': content['columns'],
            'code_sha256': _code_sha256(content), **({'code': content['code']} if with_code else {}),
            **({'model': model if with_code else {'column': model['column']}} if model else {})}


def history(conn, element: str) -> list[dict]:
    """Each time the function was published, oldest first: {version, confirmed_by, proposed_by, at, first, changed (the fields that differ from the version before,
    in the order a function lists them; never their content), self_confirmed?}."""
    out, before = [], None
    for n, (text, by, proposer, at, own) in enumerate(conn.execute('SELECT content_json, confirmed_by, proposed_by, confirmed_at, self_confirmed FROM confirmation '
                                                                   'WHERE element_id = ? ORDER BY id', (element,)).fetchall(), 1):
        content = json.loads(text) if text else None
        changed = [f for f in FIELDS if before is not None and content is not None and content.get(f) != before.get(f)]
        out.append({'version': n, 'confirmed_by': by, 'proposed_by': proposer, 'at': at, 'first': before is None, 'changed': changed, **({'self_confirmed': True} if own else {})})
        before = content if content is not None else before
    return out


def view(conn, user: dict | None, row: dict, with_history: bool = True) -> dict:
    """A function as this person reads it: what callers get (the published version, its number, who published it) and, for a builder at the page, the draft
    with its code, whether it differs from what is published, who may publish it and which inputs hold it back."""
    content = _content(row)
    out = published(conn, row['element_id'])
    person = _builder(user) and not _token(user)
    body = {'id': content['english_name'], 'state': row['state'], 'version': row['version'],
            'published': None if out is None else {'version': out['version'], 'confirmed_by': out['confirmed_by'], 'confirmed_at': out['confirmed_at'],
                                                   **({'self_confirmed': True} if out['self_confirmed'] else {}), **_said(out['content'], person)}}
    if with_history:
        body['history'] = history(conn, row['element_id'])
    if person:
        body['draft'] = {'proposed_by': row['proposed_by'], **_said(content, True)}
        blocked = rights.blocked(conn, user, 'function', content['english_name'])   # a custom role or an edit list keeps this builder from editing it
        if blocked:
            body['edit_blocked'] = blocked
        body['unpublished_change'] = out is None or out['content'] != content
        if row['state'] != 'confirmed':
            can, others = _confirmers(conn, row, user)
            held = _unconfirmed(conn, user, content)
            body.update(may_publish=bool(can and not held), who_can_publish=others, problems=held, held=held_note(conn, row, others))
    return body


def _rows(conn) -> list[dict]:
    return [element_row(conn, e) for (e,) in conn.execute('SELECT element_id FROM element_state WHERE substr(element_id, 1, ?) = ? ORDER BY element_id',
                                                           (len(PREFIX), PREFIX)).fetchall()]


def listing(conn, user: dict | None) -> dict:
    """GET /api/workspace/functions: the functions this person may see (a viewer and a token: the published ones), with the limits a function is written within."""
    with _reading(conn):
        return {'functions': [view(conn, user, r, False) for r in _rows(conn) if visible(conn, r, user)],
                'limits': {'inputs': pipeline_python.TABLE_LIMITS['inputs'], 'kinds': list(KINDS), 'types': list(pipeline_python.TYPES),
                           'code_chars': pipeline_python.LIMITS['code_chars'], 'rows_out': pipeline_python.RUN_TABLE_ROWS_OUT,
                           'model': {'rows': MODEL_ROWS, 'prompt_chars': pipeline_llm.MAX_PROMPT}}}


def read(conn, user: dict | None, given) -> dict:
    """GET /api/workspace/functions/<id>."""
    with _reading(conn):
        return view(conn, user, _row(conn, user, given))


# --- the inputs, read as the caller may read them ----------------------------------------------------------------------------------------------------------

def _not_confirmed(spec: dict, what: str, state: str):
    _refuse(f'输入 {spec["name"]}：{what}没有确认（现在是 {state}），不能用', f'The input {spec["name"]}: {what} is not confirmed (it is {state} now), so it cannot be used',
            409, 'unconfirmed')


def _confirmed_input(conn, user: dict | None, spec: dict) -> None:
    """Refused, naming the input, when what it reads is not there for this person (404) or not confirmed now (409)."""
    if not _input_visible(conn, user, spec):
        _no_input(spec)
    kind = _kind(spec)
    if kind in ('type', 'meanings'):
        english = spec['type'] if kind == 'type' else spec['meanings']['type']
        row = presented_row(conn, element_row(conn, type_id(english)))
        if row['state'] != 'confirmed':
            _not_confirmed(spec, tr(f'对象类型“{_content(row)["name"]}”', f'the object type "{_content(row)["name"]}"'), row['state'])
    if kind == 'view':
        row = element_row(conn, view_id(spec['view']))
        if row['state'] != 'confirmed':
            _not_confirmed(spec, tr(f'视图“{spec["view"]}”', f'the view "{spec["view"]}"'), row['state'])
        type_row = presented_row(conn, element_row(conn, type_id(_content(row)['type'])))
        if type_row['state'] != 'confirmed':
            _not_confirmed(spec, tr(f'视图的对象类型“{_content(type_row)["name"]}”', f'the object type "{_content(type_row)["name"]}" of the view'), type_row['state'])
    if kind == 'meanings':
        row = element_row(conn, _element(spec))
        if row['state'] != 'confirmed':
            _not_confirmed(spec, tr(f'“{spec["meanings"]["column"]}”的含义', f'the meanings of "{spec["meanings"]["column"]}"'), row['state'])
    if kind == 'rule_items':
        row = element_row(conn, spec['rule_items'])
        if row['state'] != 'confirmed':
            _not_confirmed(spec, tr(f'文档《{_content(row)["name"]}》', f'the document "{_content(row)["name"]}"'), row['state'])


def _json_text(value) -> str | None:
    return None if value is None else json.dumps(value, ensure_ascii=False, sort_keys=True)


def _sha256(value) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode('utf-8')).hexdigest()


def read_input(conn, user: dict | None, spec: dict) -> tuple[list[dict], dict]:
    """(the rows this person may read of the input, what was read: {name, kind, element, version, rows, rows_sha256, ...}). Refused, naming the input, when it
    is not there for them or not confirmed now."""
    from ontology_poc_generator import explorer
    _confirmed_input(conn, user, spec)
    kind = _kind(spec)
    said = {'name': spec['name'], 'kind': kind, 'element': _element(spec)}
    if kind in ('type', 'view'):
        query = {'type': spec['type']} if kind == 'type' else {'type': _content(element_row(conn, view_id(spec['view'])))['type'], 'view': spec['view']}
        try:
            picked = explorer.select(conn, user, explorer.normalize_query(query))
        except TypeRefused as exc:
            raise FunctionRefused(tr(f'输入 {spec["name"]}：{exc}', f'The input {spec["name"]}: {exc}'), exc.status, 'input') from None
        table = picked['table']
        fields = [f for f in table['fields'] if not f['derived']]   # the type's own properties: a derived property is not read
        columns = [f['column'] for f in fields]
        rows = [{c: r['rec'].get(c) for c in columns} for r in picked['rows']]
        type_row = table['row']
        said.update(version=element_row(conn, said['element'])['version'], dataset=table['dataset']['name'], dataset_version=table['dataset']['version'],
                    rows_limited=table['limit'] is not None)
        if kind == 'view':
            said['type_version'] = type_row['version']
        marked = [f['column'] for f in fields if f.get('model_written')]
    elif kind == 'meanings':
        row = element_row(conn, said['element'])
        rows = [{'value': v['value'], 'label': v['label'], 'other_names': _json_text(v.get('other_names') or [])} for v in _content(row).get('values') or []]
        said['version'] = row['version']
        marked = []
    else:
        from ontology_poc_generator import rule_items
        doc = element_row(conn, spec['rule_items'])
        items = [r for r in (element_row(conn, e) for (e,) in conn.execute("SELECT element_id FROM element_state WHERE element_id LIKE 'reqrule:%' ORDER BY element_id"))
                 if r is not None and r['content_json'] and _content(r).get('document') == spec['rule_items'] and rule_items.visible(conn, r, user)]
        kept = sorted((r for r in items if r['state'] == 'confirmed'), key=rule_items._order)
        rows = []
        for r in kept:
            c = _content(r)
            rows.append({'id': r['element_id'], 'clause': c['clause'], 'version': r['version'], 'kind': c.get('kind'), 'start': c.get('start'),
                         'when': _json_text(c.get('when')), 'then': _json_text(c.get('then')), 'links': _json_text(c.get('links') or []),
                         'vocabulary': c.get('vocabulary'), 'states': _json_text(c.get('states'))})
        said.update(version=doc['version'], items={r['element_id']: r['version'] for r in kept}, left_out=len(items) - len(kept))
        marked = []
    said.update(rows=len(rows), rows_sha256=_sha256(rows))
    if marked:
        said['model_written'] = marked
    return rows, said


def _same_read(a: dict, b: dict) -> bool:
    keys = ('kind', 'element', 'version', 'dataset', 'dataset_version', 'type_version', 'items', 'rows', 'rows_sha256')
    return all(a.get(k) == b.get(k) for k in keys)


# --- who may call ------------------------------------------------------------------------------------------------------------------------------------------

def _granted(conn, user: dict | None, english: str, profile) -> str | None:
    """The profile a call goes through, checked: a token must name a confirmed agent profile it may use that names this function (403 otherwise); a person
    may name one (the same checks) or none. The profile's name, or None."""
    from ontology_poc_generator import agent_profiles
    if profile is None:
        if _token(user):
            _refuse('令牌只能通过一个已确认、写明了这个函数的智能体配置来调用它：写上 profile', 'A token calls a function only through a confirmed agent profile that names it: give profile',
                    403, 'no_grant')
        return None
    if not isinstance(profile, str) or not ENGLISH_NAME.fullmatch(profile):
        _refuse('profile 写智能体配置的英文名', 'profile is the English name of an agent profile')
    row = element_row(conn, agent_profiles.profile_id(profile))
    if not agent_profiles.visible(row, user, conn) or row['state'] != 'confirmed' or english not in {g.partition('@')[0] for g in _content(row).get('functions') or []}:   # a grant is a name, or name@version (function_asks)
        _refuse(f'智能体配置“{profile}”没有允许调用这个函数（它要已确认，你能用，并写明这个函数）', f'The agent profile "{profile}" does not grant this function (it must be confirmed, yours to use, and name the function)',
                403, 'no_grant')
    return profile


def _callable(conn, user: dict | None, given) -> tuple[dict, dict]:
    """(the function's row, its published version) for a call; 404 when it is not there for this person, 409 when it was never published."""
    row = _row(conn, user, given)
    out = published(conn, row['element_id'])
    if out is None:
        _refuse('这个函数还没有发布，不能调用；发布之前只能由搭建者试运行', 'This function is not published, so it cannot be called; until it is, a builder can only try it', 409, 'not_published')
    return row, out


# --- running ---------------------------------------------------------------------------------------------------------------------------------------------

def _output_bytes(columns: list[dict], rows: list[list]) -> bytes:
    """The output as bytes, the one form its SHA-256 is taken of: the column names and the rows in order, compact JSON, UTF-8."""
    return json.dumps({'columns': [c['name'] for c in columns], 'rows': rows}, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode('utf-8')


def _unsampled(trace):
    """The trace without the rows it sampled: its counts, times and names stay."""
    if isinstance(trace, dict):
        return {k: _unsampled(v) for k, v in trace.items() if k != 'sample'}
    if isinstance(trace, list):
        return [_unsampled(v) for v in trace]
    return trace


def _unprompted(trace):
    """The trace without the model block's prompt: a reader who may not read the code does not read it here either (`_said`)."""
    if isinstance(trace, dict):
        return {k: _unprompted(v) for k, v in trace.items() if k != 'prompt'}
    if isinstance(trace, list):
        return [_unprompted(v) for v in trace]
    return trace


def _record_view(row: dict, user: dict | None, trace: dict | None = None) -> dict:
    sandbox = json.loads(row['sandbox_json']) if row['sandbox_json'] else {}
    person = _builder(user) and not _token(user)
    definition = json.loads(row['definition_json'])
    if trace is None and row.get('trace_json'):
        trace = json.loads(row['trace_json'])   # what is kept holds no sampled rows: the run's own answer carries them once
    out = {'id': row['id'], 'function': definition['english_name'], 'kind': row['kind'], 'function_version': row['function_version'],
           'code_sha256': row['code_sha256'], 'step_sha256': row['step_sha256'], 'inputs': json.loads(row['inputs_json']),
           'viewer': {'name': row['viewer'], 'user_id': row['viewer_user_id']}, 'token': row['token_id'] is not None, 'profile': row['profile'], 'at': row['at'],
           'ms': row['ms'], 'model_calls': row['model_calls'], 'status': row['status'], 'rows_out': row['rows_out'], 'output_sha256': row['output_sha256'],
           'model_written': bool(row['model_written']), 'outcome': sandbox.get('outcome'), 'error': row['error'], 'rerun_of': row['rerun_of'],
           'identical': None if row['identical'] is None else bool(row['identical']), 'trace': trace if trace is None or person else _unprompted(trace)}
    if definition.get('model'):
        out['model_step'] = True   # its output holds what a model wrote: never read as confirmed
    if person and sandbox.get('stderr_tail'):
        out['stderr_tail'] = sandbox['stderr_tail']   # the code's own words (its prints, its exception): for a builder at the page, never in the error
    return out


def _store(conn, values: dict) -> dict:
    with _writing(conn):
        conn.execute(_TABLE)
        if 'trace_json' not in {c[1] for c in conn.execute('PRAGMA table_info(function_run)')}:   # a table made before the debugger kept traces
            conn.execute('ALTER TABLE function_run ADD COLUMN trace_json TEXT')
        cursor = conn.execute(f'INSERT INTO function_run ({", ".join(values)}) VALUES ({", ".join("?" * len(values))})', tuple(values.values()))
        found = conn.execute('SELECT * FROM function_run WHERE id = ?', (cursor.lastrowid,))
        return dict(zip([c[0] for c in found.description], found.fetchone()))


def _cell(value):
    return value[:SAMPLE_CHARS] if isinstance(value, str) else value


def _sample(columns: list[dict], rows: list) -> dict:
    """A few rows of a table as a step of a trace keeps them: the columns (a model-written one says so, as every table does) and the first rows' cells, cut short."""
    return {'columns': [{'name': c['name'], **({'model_written': True} if c.get('model_written') else {})} for c in columns],
            'rows': [[_cell(v) for v in r] for r in rows[:SAMPLE_ROWS]]}


def _read_sample(rows: list[dict], said: dict) -> dict:
    marked = set(said.get('model_written') or [])
    names = list(rows[0]) if rows else []
    return _sample([{'name': n, **({'model_written': True} if n in marked else {})} for n in names], [[r.get(n) for n in names] for r in rows])


def _ms(since: float) -> int:
    return round((time.monotonic() - since) * 1000)


def _tokens(usage, *names):
    if isinstance(usage, dict):
        for name in names:
            if isinstance(usage.get(name), int) and not isinstance(usage.get(name), bool):
                return usage[name]
    return None


def _ask_rows(conn, user: dict | None, gateway, model: dict, names: list[str], rows: list[list], budget: bool = True) -> tuple[list, list, str | None]:
    """The model block over the code's rows: (the answer for each row (None where it did not answer), a line for each call, why the run fails or None). One request
    per distinct row content, each a text answer, read as the pipeline's LLM step reads one; the values travel in the request's inputs, never in its instruction.
    More than MODEL_ROWS distinct requests are refused before the first call (409 model_rows); the run counts as one ask of the person's hour."""
    eff = {'kind': 'text', 'choices': [], 'max_chars': MODEL_CHARS}
    parts, _ = pipeline_llm.compile_prompt(model['prompt'], names)
    requests = [pipeline_llm.request_of(eff, parts, dict(zip(names, row))) for row in rows]
    keys = [json.dumps(r, ensure_ascii=False, sort_keys=True) for r in requests]
    distinct = list(dict.fromkeys(keys))
    if len(distinct) > MODEL_ROWS:
        _refuse(f'模型步骤一次最多问 {MODEL_ROWS} 种不同的行，这次有 {len(distinct)} 种，一次也没问', f'A model block asks about at most {MODEL_ROWS} different rows in one run; this run has {len(distinct)}, and none was asked',
                409, 'model_rows')
    if distinct and budget:   # the Q&A has charged its question already: its function call is part of that ask
        from ontology_poc_generator import ask_budget
        try:
            ask_budget.take(conn, user)
        except ask_budget.AskBudgetSpent as exc:
            raise FunctionRefused(str(exc), exc.status, 'budget') from None
    answers, calls, failed = {}, [], []
    for key in distinct:
        started = time.monotonic()
        asked = json.loads(key)
        got = ask_model(gateway, 'row_judge', pipeline_llm.PROMPT_VERSION, pipeline_llm.SYSTEM_PROMPT, asked, sent=model_ledger.Sent.of((None, list(asked.get('inputs') or {})), kinds=('rows',)))
        if got.failure == 'request':
            outcome, why = 'request', model_failure_text(got.message)
        elif got.failure == 'not_json' or not isinstance(got.reply, dict):
            outcome, why = 'not_json', tr('模型返回的不是约定的 JSON', 'The model did not return the agreed JSON')
        else:
            read = pipeline_llm.parse_reply(eff, got.reply)
            outcome, why = ('ok', None) if read['status'] == 'ok' else (read['status'], read['message'])
            answers[key] = read['values'][0] if read['status'] == 'ok' else None
        if outcome != 'ok':
            failed.append(why)
        calls.append({'step': 'model', 'model': got.model, 'ms': _ms(started), 'outcome': outcome,
                      'tokens_in': _tokens(got.usage, 'prompt_tokens', 'input_tokens'), 'tokens_out': _tokens(got.usage, 'completion_tokens', 'output_tokens')})
    reason = tr(f'模型的 {len(distinct)} 次调用里有 {len(failed)} 次没有得到可用的回答：{failed[0]}', f'{len(failed)} of the model\'s {len(distinct)} calls gave no usable answer: {failed[0]}') if failed else None
    return [answers.get(k) for k in keys], calls, reason


def _run(conn, user: dict | None, content: dict, kind: str, version: int | None, profile: str | None = None, rerun: dict | None = None,
         granted: bool = False, gateway=None, budget: bool = True) -> dict:
    """Read the inputs as this person may, run the code in the sandbox, ask the model for each row when the function has a model block, keep the record:
    {'record', 'table'} (the table only when the run gave one). Refused before anything runs (an input not there or not confirmed, a re-run whose input moved, the
    sandbox not available here, a model block with no model or a token to run it); a run that fails is kept failed. `granted`: the code is a published version the
    caller was checked to may run (a call, a re-run of a published version's record): only then is a token gated like its person. A trial's code (never published)
    is never granted. The record's trace has the time of each read, the model's calls with their tokens and a step per stage with its inputs and outputs."""
    model = content.get('model')
    if model and _token(user):
        _refuse('带模型步骤的函数由本人在页面上运行，令牌不能让模型干活', 'A function with a model block is run by a person at the page: a token cannot make the model work', 403, 'model_token')
    if model and gateway is None:
        _refuse('本机服务没有模型凭据，带模型步骤的函数不能运行', 'This server has no model credentials, so a function with a model block cannot run', 503, 'no_model')
    started = time.monotonic()
    with _reading(conn):
        tables, reads, tool_calls = {}, [], []
        for spec in content['inputs']:
            began = time.monotonic()
            rows, said = read_input(conn, user, spec)
            tables[spec['name']] = rows
            reads.append(said)
            tool_calls.append({'tool': f'read_{said["kind"]}', 'input': spec['name'], 'kind': said['kind'], 'rows': len(rows), 'ms': _ms(began)})
        if model:
            _no_unsent(conn, user, content['inputs'])
    if rerun is not None:
        then = {r['name']: r for r in json.loads(rerun['inputs_json'])}
        for said in reads:
            if not _same_read(said, then.get(said['name']) or {}):
                _refuse(f'输入 {said["name"]} 读到的和这条记录不一样了（定义或数据有了新版本，或者读的人能看的行不同），重跑得不出同样的结果',
                        f'The input {said["name"]} no longer reads what this record read (a new version of the definition or the data, or other rows for the person reading), so a re-run cannot give the same result',
                        409, 'moved')
    step = _step(content)
    marked = any(r.get('model_written') for r in reads)
    columns = [{**c, **({'model_written': True} if marked else {})} for c in content['columns']]   # table mode: every output column takes every input's mark (D36)
    if model:
        columns.append({'name': model['column'], 'type': 'text', 'model_written': True})   # what the model wrote is the model's, whatever it read
    values = {'function_id': function_id(content['english_name']), 'kind': kind, 'function_version': version,
              'definition_json': json.dumps(content, ensure_ascii=False, sort_keys=True), 'code_sha256': _code_sha256(content),
              'step_sha256': pipeline_python.step_sha256(step), 'inputs_json': json.dumps(reads, ensure_ascii=False),
              'viewer': None if user is None else user.get('display_name'), 'viewer_user_id': None if user is None else user.get('id'),
              'token_id': None if user is None else user.get('token_id'), 'profile': profile, 'at': now_text(), 'model_calls': 0, 'model_written': int(marked or bool(model)),
              'rerun_of': None if rerun is None else rerun['id']}
    code_step = {'id': 'code', 'kind': 'code', 'inputs': [{'name': n, 'rows': len(tables[n]), 'sample': _read_sample(tables[n], r)} for n, r in zip(tables, reads)]}
    trace = {'tool_calls': tool_calls, 'model_calls': [], 'tokens': {'in': 0, 'out': 0}, 'steps': [code_step]}

    def sandbox(detail: dict) -> str:
        return json.dumps({k: detail.get(k) for k in ('outcome', 'wall_ms', 'fuel_used', 'stderr_tail', 'rows_in_by_input')}, ensure_ascii=False)

    def failed(error: str, detail: dict) -> dict:
        row = _store(conn, {**values, 'ms': _ms(started), 'status': 'failed', 'rows_out': None, 'output_sha256': None, 'sandbox_json': sandbox(detail),
                            'error': error, 'identical': None if rerun is None else 0, 'trace_json': json.dumps(_unsampled(trace), ensure_ascii=False)})
        return {'record': _record_view(row, user, trace)}
    code_began = time.monotonic()
    try:
        got = pipeline_python.run_table(conn, user, tables, content['code'], content['columns'], granted=granted)
    except pipeline_python.PythonStepFailed as exc:
        code_step.update(ms=_ms(code_began), output={'rows': None})
        return failed(str(exc), exc.detail or {})
    except ValueError as exc:   # refused before anything ran: the switch, the runtime, the self-test, the caps
        raise FunctionRefused(str(exc), 409, 'sandbox') from None
    names = [c['name'] for c in content['columns']]
    rows = [[r[n] for n in names] for r in got['rows']]
    detail = got['record']
    code_step.update(ms=_ms(code_began), output={'rows': len(rows), 'sample': _sample(columns[:len(names)], rows)})
    if model:
        model_began = time.monotonic()
        answers, calls, reason = _ask_rows(conn, user, gateway, model, names, rows, budget)
        used = pipeline_llm.compile_prompt(model['prompt'], names)[1]
        trace['model_calls'] = calls
        trace['tokens'] = {'in': sum(c['tokens_in'] or 0 for c in calls), 'out': sum(c['tokens_out'] or 0 for c in calls)}
        values['model_calls'] = len(calls)
        shown = [names.index(n) for n in used]
        trace['steps'].append({'id': 'model', 'kind': 'model', 'ms': _ms(model_began), 'calls': len(calls), 'prompt': model['prompt'], 'column': model['column'],
                               'inputs': [{'name': 'code', 'rows': len(rows), 'sample': _sample([columns[i] for i in shown], [[r[i] for i in shown] for r in rows])}],
                               'output': {'rows': None if reason else len(rows),
                                          'sample': _sample([columns[i] for i in shown] + [columns[-1]], [[r[i] for i in shown] + [a] for r, a in zip(rows, answers)])}})
        if reason:
            return failed(reason, detail)
        rows = [r + [a] for r, a in zip(rows, answers)]
    digest = hashlib.sha256(_output_bytes(columns, rows)).hexdigest()
    row = _store(conn, {**values, 'ms': _ms(started), 'status': 'ok', 'rows_out': len(rows), 'output_sha256': digest, 'sandbox_json': sandbox(detail),
                        'error': None, 'identical': None if rerun is None else int(digest == rerun['output_sha256']), 'trace_json': json.dumps(_unsampled(trace), ensure_ascii=False)})
    return {'record': _record_view(row, user, trace), 'table': {'columns': columns, 'rows': rows}}


def debug(conn, user: dict | None, payload: dict, gateway=None) -> dict:
    """POST /api/workspace/functions/debug {id}: the draft run once by a builder at the page, over the inputs as they may read them; kept as a debug record
    (no published version). Each input's version and rows, the time, model calls 0."""
    _person_writes(user, ('试运行函数', 'Trying a function'))
    with _reading(conn):
        row = _row(conn, user, payload.get('id'))
        content = _content(row)
    return _run(conn, user, content, 'debug', None, gateway=gateway)


def call(conn, user: dict | None, payload: dict, gateway=None) -> dict:
    """POST /api/workspace/functions/call {function, profile?}: the published version, run over the inputs as the caller may read them; a token only through a
    profile that grants it. {'record', 'table'}."""
    extra = sorted(set(payload) - {'function', 'profile'})
    if extra:
        _refuse(f'调用没有这些字段：{"、".join(extra)}', f'A call has no field {", ".join(extra)}')
    with _reading(conn):
        from ontology_poc_generator import function_asks
        got = function_asks.pinned_call(conn, user, payload.get('function'), payload.get('profile'))   # a profile that pins a version (name@N): that one is checked and run
        if got is not None:
            profile, out = got
        else:
            row, out = _callable(conn, user, payload.get('function'))
            profile = _granted(conn, user, out['content']['english_name'], payload.get('profile'))
    return _run(conn, user, out['content'], 'call', out['version'], profile, granted=True, gateway=gateway)


def _record_row(conn, user: dict | None, given) -> dict:
    """A run record this person may read: their own (a token's are its person's), or any for an admin; 404 otherwise."""
    if isinstance(given, bool) or not isinstance(given, int) or given < 1:
        _refuse('record 写记录的编号', 'record is the number of a run record')
    try:
        cursor = conn.execute('SELECT * FROM function_run WHERE id = ?', (given,))
    except sqlite3.OperationalError:   # no run kept yet: the table is made with the first
        cursor = None
    found = cursor.fetchone() if cursor is not None else None
    row = dict(zip([c[0] for c in cursor.description], found)) if found else None
    mine = row is not None and (user is None or user.get('role') == 'admin' or (user.get('id') is not None and row['viewer_user_id'] == user.get('id')))
    if not mine:
        _refuse('没有这条运行记录', 'There is no such run record', 404, 'no_record')
    return row


def record(conn, user: dict | None, given) -> dict:
    """GET /api/workspace/functions/runs/<n>: one run record of this person's."""
    try:
        number = int(given)
    except (TypeError, ValueError):
        number = None
    with _reading(conn):
        return _record_view(_record_row(conn, user, number), user)


def rerun(conn, user: dict | None, payload: dict, gateway=None) -> dict:
    """POST /api/workspace/functions/rerun {record, profile?}: the record's own definition run again over its inputs as they are now, for the person who made
    it; refused (409, naming the input) when an input reads anything else than the record read. The new record says whether the output bytes are identical.
    A record is a trial by its code, not its kind: code that is no published version (a debug run, a re-run of one) is re-run by a builder at the page only,
    never with a token. A token re-runs only records of the version published now, through a profile that grants it; a person any of their own."""
    extra = sorted(set(payload) - {'record', 'profile'})
    if extra:
        _refuse(f'重跑没有这些字段：{"、".join(extra)}', f'A re-run has no field {", ".join(extra)}')
    with _reading(conn):
        then = _record_row(conn, user, payload.get('record'))
        content = json.loads(then['definition_json'])
        versions = _published_versions(conn, function_id(content['english_name']))
        trial = then['function_version'] is None or versions.get(then['function_version']) != then['code_sha256']
        if trial:   # code nobody published (a debug run, or a re-run of one): by its code, whatever the record's kind; a builder at the page only
            _person_writes(user, ('重跑试运行', 'Re-running a trial'))
            profile = None
        else:
            from ontology_poc_generator import function_asks
            pinned = function_asks.pinned_call(conn, user, content['english_name'], payload.get('profile'))   # a profile that pins a version: that one, as a call does
            if pinned is not None:
                profile, out = pinned
                if then['function_version'] != out['version']:
                    _refuse(f'这条记录是第 {then["function_version"]} 版的，这个智能体配置只允许第 {out["version"]} 版：用它只能重跑那一版的记录',
                            f'This record ran version {then["function_version"]}, and this agent profile grants version {out["version"]} only: through it, only records of that version are re-run',
                            409, 'superseded')
            else:
                _, out = _callable(conn, user, content['english_name'])
                if _token(user) and then['function_version'] != out['version']:
                    _refuse(f'这条记录是第 {then["function_version"]} 版的，现在发布的是第 {out["version"]} 版：令牌只能重跑现在发布的版本的记录，旧版本的记录由本人登录页面来重跑',
                            f'This record ran version {then["function_version"]}, and version {out["version"]} is published now: a token re-runs only records of the version published now; a person signed in to the page re-runs an older one',
                            409, 'superseded')
                profile = _granted(conn, user, content['english_name'], payload.get('profile'))
    return _run(conn, user, content, 'rerun', then['function_version'], profile, then, granted=not trial, gateway=gateway)


def _published_versions(conn, element: str) -> dict[int, str]:
    """{published version: its code's SHA-256}, for every version ever published (the n-th confirmation is version n)."""
    rows = conn.execute('SELECT content_json FROM confirmation WHERE element_id = ? ORDER BY id', (element,)).fetchall()
    return {n: _code_sha256(json.loads(text)) for n, (text,) in enumerate(rows, 1) if text}


# --- an agent profile's grant ---------------------------------------------------------------------------------------------------------------------------

MAX_GRANTS = 50


def profile_functions(conn, user: dict | None, value) -> list[str]:
    """The functions an agent profile names (agent_profiles `functions`): English names of functions published now that this person may see, sorted, each once.
    400 for anything else, naming it."""
    if value is None:
        return []
    if not isinstance(value, list) or len(value) > MAX_GRANTS or not all(isinstance(v, str) for v in value):
        _refuse(f'functions 写成最多 {MAX_GRANTS} 个函数英文名的列表', f'functions is a list of at most {MAX_GRANTS} function English names')
    for name in value:
        row = element_row(conn, function_id(name)) if ENGLISH_NAME.fullmatch(name) else None
        if not visible(conn, row, user) or published(conn, row['element_id']) is None:
            _refuse(f'函数“{name}”不在你能用的已发布函数里', f'The function "{name}" is not among the published functions you may use')
    return sorted(set(value))


def unpublished(conn, user: dict | None, names) -> list[str]:
    """The names among `names` that are not published functions this person may see now."""
    out = []
    for name in names or []:
        row = element_row(conn, function_id(name)) if isinstance(name, str) and ENGLISH_NAME.fullmatch(name) else None
        if not visible(conn, row, user) or published(conn, row['element_id']) is None:
            out.append(name)
    return out
