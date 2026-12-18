"""Low-code pages (A13): a page a builder composes from parts that already exist, laid out on a simple grid, and published like a board.

Three kinds of part, each the existing thing worked out by the person who opens the page, never a copy of its result:
  - board: one card of a stored board ({board, component}), worked out as the board works it out (dashboards.evaluate), with the board's own caliber; the reader must
    be someone the board opens for, else the card is closed to them;
  - object: an object view of one type, by its key or by a filter (or both), shown as a board's table of the first rows (explorer through dashboards.evaluate): the
    rows this reader may read, without the columns kept from them, grey (or waiting, for a viewer) when what it stands on is not confirmed;
  - action: a button for a confirmed action, with some inputs fixed by the page and the rest typed by whoever presses it. Pressing it submits a pending record
    through object_actions.submit, the one path every submit takes: a second person approves it, the submitter cannot, and nothing is written (or written back)
    before the approval. A button whose action is not confirmed now is grey and names who can confirm it.

A page stores its spec only ({columns, components}), checked when it is saved (normalize_spec, then each part worked out for the saver). A spec edited by hand
afterwards is read part by part: a part that does not read is skipped and listed on the page with the reason, the others still show (read_spec). A type, board
or action kept from a reader gives them exactly what one that is not there gives.

Who: builders compose and press (actions are for builders); anyone signed in opens a page its scope names (dashboards' scopes: private, named people, everyone,
with an expiry). A token cannot make, change or delete a page or press its button (access.SIGNED_IN_POSTS); it reads a page as its person, within its scope (a GET).
"""
from __future__ import annotations

import contextlib
import json
import re

from ontology_poc_generator import dashboards
from ontology_poc_generator.dashboards import DashboardRefused, closed_text
from ontology_poc_generator.explorer import normalize_query
from ontology_poc_generator.lang import tr
from ontology_poc_generator.name_text import refusal, refused_in_name, stored_form
from ontology_poc_generator.object_actions import _action_row, _find, _may_read, action_state, action_visible, describe, kind_of, parameters, submit, waiting_on
from ontology_poc_generator.object_types import TYPE_NAME, TypeRefused, _confirmers, _content, _type_row, element_row, presented_row, type_id, waiting_for_viewer
from ontology_poc_generator.object_views import meaning_labels
from ontology_poc_generator.workspace_store import current_dataset, log_write, now_text

SCHEMA = '''CREATE TABLE IF NOT EXISTS app_page (
    id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, owner_id INTEGER NOT NULL, owner TEXT NOT NULL, spec_json TEXT NOT NULL, scope TEXT NOT NULL,
    visible_to_json TEXT NOT NULL, expires_at TEXT, version INTEGER NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL)'''
KINDS = ('board', 'object', 'action')
MAX_PARTS, MAX_COLUMNS, DEFAULT_COLUMNS = 12, 3, 2
MAX_NAME, MAX_TITLE, MAX_KEY, MAX_FIXED, MAX_VALUE = 40, 40, 5, 20, 500
MAX_ID = 2 ** 63 - 1   # the largest row id SQLite holds
PART_ID = re.compile(r'[A-Za-z0-9_-]{1,20}')


class PageRefused(DashboardRefused):
    """A refusal in words; status is the HTTP status. A board's refusal, so the use layer answers it the same way."""


def gone_text() -> str:
    return tr('没有这个页面', 'There is no such page')


def no_button_text() -> str:
    return tr('这个按钮你现在用不了：它的行为你看不到，或者现在不在了', 'You cannot use this button now: you cannot see its action, or it is gone')


# --- reading and writing the table ---------------------------------------------------------------------------------------------------------------------

@contextlib.contextmanager
def _one_moment(conn):
    """Reads of several things as one moment of the file (a deferred read transaction); inside a caller's transaction, that one."""
    if conn.in_transaction:
        yield
        return
    conn.execute('BEGIN')
    try:
        yield
    finally:
        conn.execute('COMMIT')


@contextlib.contextmanager
def _writing(conn):
    """A transaction that reads, then writes: the write lock from its first statement."""
    conn.execute('BEGIN IMMEDIATE')
    try:
        yield
        conn.execute('COMMIT')
    except BaseException:
        conn.execute('ROLLBACK')
        raise


def _made(conn, table: str = 'app_page') -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)).fetchone() is not None


COLUMNS = 'id, name, owner_id, owner, spec_json, scope, visible_to_json, expires_at, version, created_at, updated_at'


def _record(row) -> dict:
    i, name, owner_id, owner, spec, scope, visible, expires, version, created, updated = row
    try:
        visible_to = json.loads(visible)
    except ValueError:
        visible_to = []
    return {'id': i, 'name': name, 'owner_id': owner_id, 'owner': owner, 'spec_json': spec, 'scope': scope, 'visible_to': visible_to if isinstance(visible_to, list) else [],
            'expires_at': expires, 'version': version, 'created_at': created, 'updated_at': updated}


def _an_id(value) -> bool:
    """A row id SQLite can hold: a whole number from 1 to 2^63 - 1 (a bigger one would fail the read, not find nothing)."""
    return isinstance(value, int) and not isinstance(value, bool) and 0 < value <= MAX_ID


def _row(conn, page_id) -> dict | None:
    if not _an_id(page_id) or not _made(conn):
        return None
    row = conn.execute(f'SELECT {COLUMNS} FROM app_page WHERE id = ?', (page_id,)).fetchone()
    return _record(row) if row else None


def _may_change(user: dict | None, record: dict) -> bool:
    return dashboards._owns(user, record) or dashboards._is_admin(user)


def _found(conn, user: dict | None, page_id) -> dict:
    """The page if this person may open it: 404 when it is not there or not theirs; 410 for someone it was published to after it expired."""
    record = _row(conn, page_id)
    if record is None or not dashboards._may_open(user, record) or _reads_nothing(conn, user, record):
        if record is not None and dashboards._expired(record) and dashboards._published_to(user, record):
            raise PageRefused(tr('这个页面已经过期，不再开放了', 'This page has expired and is no longer open'), 410)
        raise PageRefused(gone_text(), 404)
    return record


# --- what a page is made of ----------------------------------------------------------------------------------------------------------------------------

def _clean(value, what: str, limit: int) -> str:
    text = value.strip() if isinstance(value, str) else ''
    if not text or len(text) > limit or '\n' in text:
        raise PageRefused(tr(f'{what}要写一行字，最多 {limit} 个字符', f'{what} must be one line of at most {limit} characters'))
    return text


def _plain(value, what: str, limit: int) -> str:
    """A key or a fixed input's value: text or a number, one line, at most `limit` characters."""
    text = str(value).strip() if isinstance(value, (str, int, float)) and not isinstance(value, bool) else ''
    if not text or len(text) > limit or '\n' in text:
        raise PageRefused(tr(f'{what}要写成文字或数字，一行，最多 {limit} 个字符', f'{what} must be text or a number, on one line, of at most {limit} characters'))
    return text


def _values(raw, what: str, most: int) -> dict:
    if raw in (None, {}):
        return {}
    if not isinstance(raw, dict) or len(raw) > most or not all(isinstance(k, str) and k.strip() for k in raw):
        raise PageRefused(tr(f'{what}要写成 {{列: 取值}}，最多 {most} 项', f'{what} must be written as {{column: value}}, at most {most} of them'))
    return {k: _plain(v, tr(f'{what}“{k}”', f'{what} "{k}"'), MAX_VALUE) for k, v in raw.items()}


def normalize_part(raw, n: int, columns: int) -> dict:
    """One part as it is stored, from what a page sent or what the table holds; PageRefused says what is wrong with it. Checks the shape only, nothing in the data."""
    if not isinstance(raw, dict):
        raise PageRefused(tr(f'第 {n} 个部件要写成对象', f'Part {n} must be written as an object'))
    ident = raw.get('id')
    if not isinstance(ident, str) or not PART_ID.fullmatch(ident):
        raise PageRefused(tr(f'第 {n} 个部件的编号要是 1 到 20 个字母、数字、下划线或连字符', f'The id of part {n} must be 1 to 20 letters, digits, underscores or hyphens'))
    kind = raw.get('kind')
    if kind not in KINDS:
        raise PageRefused(tr(f'部件“{ident}”的种类要是 board（看板卡片）、object（对象视图）或 action（行为按钮）之一', f'The kind of part "{ident}" must be one of board (a board card), object (an object view) or action (an action button)'))
    span = raw.get('span', 1)
    if not isinstance(span, int) or isinstance(span, bool) or not 1 <= span <= columns:
        raise PageRefused(tr(f'部件“{ident}”的宽度要是 1 到 {columns} 列', f'The width of part "{ident}" must be 1 to {columns} columns'))
    part = {'id': ident, 'kind': kind, 'span': span}
    if kind == 'object' or raw.get('title') not in (None, ''):   # a board card and a button can take the title of what they show
        part['title'] = _clean(raw.get('title'), tr(f'部件“{ident}”的标题', f'The title of part "{ident}"'), MAX_TITLE)
    if kind == 'board':
        board, component = raw.get('board'), raw.get('component')
        if not _an_id(board) or not isinstance(component, str) or not PART_ID.fullmatch(component):
            raise PageRefused(tr(f'部件“{ident}”要写明哪个看板（board，编号）的哪个组件（component）', f'Part "{ident}" must name the board (board, its id) and its component (component)'))
        part.update(board=board, component=component)
    elif kind == 'object':
        try:
            query = normalize_query({'type': raw.get('type'), 'view': raw.get('view'), 'filters': raw.get('filters') or []})
        except TypeRefused as exc:
            raise PageRefused(tr(f'部件“{ident}”：{exc}', f'Part "{ident}": {exc}')) from None
        part.update(type=query['type'], view=query['view'], filters=query['filters'], key=_values(raw.get('key'), tr(f'部件“{ident}”的主键', f'The key of part "{ident}"'), MAX_KEY))
    else:
        action = raw.get('action')
        if not isinstance(action, str) or not action.strip() or len(action) > 100:
            raise PageRefused(tr(f'部件“{ident}”要写明哪个行为（action）', f'Part "{ident}" must name its action (action)'))
        part.update(action=action, fixed=_values(raw.get('fixed'), tr(f'部件“{ident}”定好的值', f'The fixed values of part "{ident}"'), MAX_FIXED))
    return part


def _columns(raw) -> int:
    return raw if isinstance(raw, int) and not isinstance(raw, bool) and 1 <= raw <= MAX_COLUMNS else DEFAULT_COLUMNS


def normalize_spec(raw) -> dict:
    """{'columns', 'components'} from what a page sent; PageRefused for the first thing wrong."""
    if not isinstance(raw, dict) or not isinstance(raw.get('components'), list) or not raw['components']:
        raise PageRefused(tr('页面上至少要有一个部件', 'A page needs at least one part'))
    columns = raw.get('columns', DEFAULT_COLUMNS)
    if not isinstance(columns, int) or isinstance(columns, bool) or not 1 <= columns <= MAX_COLUMNS:
        raise PageRefused(tr(f'页面的列数要是 1 到 {MAX_COLUMNS}', f'A page has 1 to {MAX_COLUMNS} columns'))
    if len(raw['components']) > MAX_PARTS:
        raise PageRefused(tr(f'一个页面最多 {MAX_PARTS} 个部件', f'A page can have at most {MAX_PARTS} parts'))
    parts = []
    for n, item in enumerate(raw['components'], 1):
        part = normalize_part(item, n, columns)
        if part['id'] in {p['id'] for p in parts}:
            raise PageRefused(tr(f'部件编号“{part["id"]}”重复了', f'The part id "{part["id"]}" is repeated'))
        parts.append(part)
    return {'columns': columns, 'components': parts}


def read_spec(text: str) -> tuple[dict, list[dict]]:
    """The stored spec as it can be read: the parts that read, and each one that does not, skipped with the reason ({position, id, reason}). Never raises: a page
    whose spec was edited by hand opens with what still reads."""
    try:
        raw = json.loads(text)
    except (TypeError, ValueError, RecursionError):   # nested deeper than the reader goes: unreadable, as text that is not JSON
        raw = None
    if not isinstance(raw, dict) or not isinstance(raw.get('components'), list):
        return {'columns': DEFAULT_COLUMNS, 'components': []}, [{'position': None, 'id': None, 'reason': tr('页面的内容读不出来：请页面的主人重新编辑保存', 'The page content cannot be read: its owner should edit and save it again')}]
    columns, parts, skipped = _columns(raw.get('columns')), [], []
    for n, item in enumerate(raw['components'][:MAX_PARTS * 4], 1):
        try:
            part = normalize_part(item, n, columns)
            if part['id'] in {p['id'] for p in parts}:
                raise PageRefused(tr(f'部件编号“{part["id"]}”重复了', f'The part id "{part["id"]}" is repeated'))
        except PageRefused as exc:
            skipped.append({'position': n, 'id': item.get('id') if isinstance(item, dict) and isinstance(item.get('id'), str) else None, 'reason': str(exc)})
            continue
        parts.append(part)
    return {'columns': columns, 'components': parts[:MAX_PARTS]}, skipped


# --- working a part out for one person ----------------------------------------------------------------------------------------------------------------

def _closed(part: dict, message: str | None = None) -> dict:
    return {'id': part['id'], 'kind': part['kind'], 'span': part['span'], 'title': part.get('title', ''), 'status': 'unavailable', 'message': message or closed_text()}


def _board(conn, board_id) -> dict | None:
    if not _made(conn, 'dashboard'):
        return None
    row = conn.execute(f'SELECT {dashboards.COLUMNS} FROM dashboard WHERE id = ?', (board_id,)).fetchone()
    try:
        return dashboards._record(row) if row else None
    except (TypeError, ValueError, RecursionError):   # a board's own spec that does not read is closed here, as a board that is not there
        return None


def _board_card(conn, user: dict | None, part: dict) -> dict:
    """One card of a board, worked out as the board works it out for this reader; the last number they saw while it stood on confirmed definitions, while it waits."""
    record = _board(conn, part['board'])
    if record is None or not dashboards._may_open(user, record):
        return _closed(part)
    spec = record['spec'] if isinstance(record['spec'], dict) else {}
    component = next((c for c in spec.get('components') or [] if isinstance(c, dict) and c.get('id') == part['component']), None)
    if component is None:
        return _closed(part)
    values = dashboards._defaults(spec)
    got = dashboards.evaluate(conn, user, {'components': [component], 'filters': [], 'params': spec.get('params', [])}, {}, values, _may_change(user, record))[0]
    if got['status'] == 'waiting' and 'text' not in component:
        got['last'] = None
        if not dashboards._kept_from(conn, user, component) and _made(conn, 'dashboard_last'):
            picks = json.dumps({'bar': {}, 'params': values} if values else {}, sort_keys=True, ensure_ascii=False)
            kept = conn.execute('SELECT result_json, at FROM dashboard_last WHERE dashboard_id = ? AND component_id = ? AND reader = ? AND picks = ?',
                                (record['id'], component['id'], user['id'] if user else 0, picks)).fetchone()
            got['last'] = {'result': json.loads(kept[0]), 'at': kept[1]} if kept else None
    return {**got, 'id': part['id'], 'kind': 'board', 'span': part['span'], 'title': part.get('title') or got['title']}


def _object_view(conn, user: dict | None, part: dict) -> dict:
    """An object view: the type's rows by its key and the filters, as a board's table of the first rows, worked out for this reader."""
    keyed = [{'field': column, 'op': 'eq', 'value': value} for column, value in part['key'].items()]
    component = {'id': part['id'], 'title': part['title'], 'query': {'type': part['type'], 'view': part['view'], 'filters': [*keyed, *part['filters']], 'rows': None, 'pivot': None},
                 'chart': {'kind': 'rows'}}
    got = dashboards.evaluate(conn, user, {'components': [component], 'filters': []}, {})[0]
    return {**got, 'kind': 'object', 'span': part['span']}


def _inputs(conn, content: dict, t: dict, user: dict | None) -> list[dict]:
    """What the action takes, in its order: the key (which object; a create's new key) and the properties it writes, each with its type and the values to pick."""
    asked = parameters(conn, content, user)
    if kind_of(content) == 'create':
        return asked
    props = {p['column']: p for p in t['properties']}
    key = [{'column': c, 'name': props[c]['name'] if c in props else c, 'type': props[c]['type'] if c in props else 'text',
            'type_name': TYPE_NAME.get(props[c]['type'] if c in props else 'text'), 'key': True, 'choices_from': None, 'options': None} for c in t['key']]
    return [*key, *asked]


def _who_confirms(conn, row: dict, content: dict, user: dict | None) -> list[str]:
    """The builders who could confirm what the action waits on: the action itself and the type and meanings it reads that are not confirmed now."""
    rows = [row] if row['state'] != 'confirmed' else []
    rows += [r for r in (presented_row(conn, element_row(conn, w['id'])) for w in waiting_on(conn, content)) if r is not None]
    return list(dict.fromkeys(name for r in rows for name in _confirmers(conn, r, user)[1]))


def _button(conn, user: dict | None, part: dict) -> dict:
    """A button: the action's form with the page's fixed values shown, not asked; grey, with who can confirm it, while the action or what it reads is not confirmed."""
    try:
        row = _action_row(conn, part['action'], user)
    except TypeRefused:
        return _closed(part, no_button_text())
    content = _content(row)
    type_row = element_row(conn, type_id(content['type']))
    t = _content(type_row)
    inputs = _inputs(conn, content, t, user)
    by_column = {i['column']: i for i in inputs}
    if any(c not in by_column for c in part['fixed']):   # the action was changed since the page was saved and no longer takes a value the page fixes
        return _closed(part, tr('这个按钮定好的值，它的行为现在不收了：请页面的主人改一下这个按钮', 'This button fixes a value its action no longer takes: the page owner should change the button'))
    key = {c: part['fixed'][c] for c in t['key'] if c in part['fixed']}
    if kind_of(content) != 'create' and len(key) == len(t['key']):   # a button on one object: only for those who may read it
        dataset = current_dataset(conn, t['dataset'])
        found = _find(conn, t, dataset, key, ambiguous_as_missing=True, reader=user) if dataset else None
        if not _may_read(conn, type_row, found, user):
            return _closed(part, no_button_text())
    state = action_state(conn, row, user)
    confirmed = row['state'] == 'confirmed' and presented_row(conn, type_row)['state'] == 'confirmed' and not state['waiting_on']
    who = [] if confirmed else _who_confirms(conn, row, content, user)
    names = tr('、', ', ').join(who) or tr('有权限确认的人', 'someone who may confirm')
    fixed = []
    for column, value in part['fixed'].items():
        labels = meaning_labels(conn, content['type'], column) if any(p['column'] == column and p['enum'] for p in t['properties']) else {}
        fixed.append({'column': column, 'name': by_column[column]['name'], 'value': value, 'label': labels.get(value)})
    submitters = content.get('submitters') or []
    result = {'action': content['name'], 'kind': kind_of(content), 'type': content['type'], 'type_name': t['name'], 'says': describe(conn, content), 'state': row['state'],
              'confirmed': confirmed, 'confirmers': who,
              'grey': None if confirmed else tr(f'这个行为现在不是已确认的状态，要等 {names} 确认后才能提交', f'This action is not confirmed now: it waits for {names} to confirm it before anything can be submitted'),
              'inputs': [i for i in inputs if i['column'] not in part['fixed']], 'fixed': fixed, 'needs_reason': kind_of(content) == 'delete',
              'can_submit': confirmed and (not submitters or (user is not None and user['id'] in submitters))}
    return {'id': part['id'], 'kind': 'action', 'span': part['span'], 'title': part.get('title') or content['name'], 'status': 'ok', 'result': result}


def _opens(conn, user: dict | None, part: dict) -> bool:
    """Whether a part has anything for this person: a button they may see, or a card or a view on a type they may see (or that waits for them), as a board asks."""
    if part['kind'] == 'action':
        return _button(conn, user, part)['status'] == 'ok'
    name = part.get('type')
    if part['kind'] == 'board':
        record = _board(conn, part['board'])
        if record is None or not dashboards._may_open(user, record):
            return False
        spec = record['spec'] if isinstance(record['spec'], dict) else {}
        component = next((c for c in spec.get('components') or [] if isinstance(c, dict) and c.get('id') == part['component']), None)
        if component is None:
            return False
        if 'text' in component:
            return dashboards._text_opens(conn, user, component, dashboards._defaults(spec))
        name = component['query']['type']
    try:
        _type_row(conn, name, user)
        return True
    except TypeRefused:
        return waiting_for_viewer(conn, element_row(conn, type_id(str(name))), user)


def _reads_nothing(conn, user: dict | None, record: dict) -> bool:
    """A reader (not the owner, not an admin) for whom no part opens: the page has nothing to show them, so it is neither listed nor there, as a board."""
    if _may_change(user, record):
        return False
    return not any(_opens(conn, user, p) for p in read_spec(record['spec_json'])[0]['components'])


def work_out(conn, user: dict | None, part: dict) -> dict:
    if part['kind'] == 'board':
        return _board_card(conn, user, part)
    if part['kind'] == 'object':
        return _object_view(conn, user, part)
    return _button(conn, user, part)


# --- the routes ------------------------------------------------------------------------------------------------------------------------------------------

def _summary(record: dict, user: dict | None) -> dict:
    spec, _ = read_spec(record['spec_json'])
    return {'id': record['id'], 'name': record['name'], 'owner': record['owner'], 'scope': record['scope'], 'expires_at': record['expires_at'], 'expired': dashboards._expired(record),
            'updated_at': record['updated_at'], 'parts': len(spec['components']), 'mine': dashboards._owns(user, record), 'may_change': _may_change(user, record)}


def list_pages(conn, user: dict | None) -> dict:
    with _one_moment(conn):
        records = [_record(r) for r in conn.execute(f'SELECT {COLUMNS} FROM app_page ORDER BY id DESC')] if _made(conn) else []
        return {'pages': [_summary(r, user) for r in records if dashboards._may_open(user, r) and not _reads_nothing(conn, user, r)], 'people': dashboards.people(conn, user)}


def _page(conn, user: dict | None, record: dict) -> dict:
    spec, skipped = read_spec(record['spec_json'])
    out = {**_summary(record, user), 'version': record['version'], 'columns': spec['columns'], 'components': [work_out(conn, user, p) for p in spec['components']],
           'skipped': skipped, 'read_at': dashboards._now(), 'sign_in_note': dashboards.sign_in_note()}
    if _may_change(user, record):   # what it is made of, and whom it went to, for whoever may change it: a reader gets it worked out
        names = {i: n for i, n in conn.execute('SELECT id, display_name FROM user')}
        out.update(spec=spec, visible_to=record['visible_to'], visible_names=[names.get(i, tr('（已删除）', '(deleted)')) for i in record['visible_to']])
    return out


def page_data(conn, user: dict | None, page_id) -> dict:
    """The page worked out for this person, part by part, in one moment of the file."""
    with _one_moment(conn):
        return _page(conn, user, _found(conn, user, page_id))


def _checked(conn, user: dict | None, payload: dict, old: dict | None = None) -> tuple[str, dict, dict]:
    """The name, the spec and the audience of a page being saved: the spec's shape, then each part worked out for the person who saves it. A part that does not
    show for them is refused here, not found out by its readers."""
    name = _clean(payload.get('name'), tr('页面的名字', 'The page name'), MAX_NAME)
    if not (old and old['name'] == name):   # the name the page already has is not asked again; a new one goes through the name filter and is kept NFC with one space
        if (code := refused_in_name(name)):
            raise PageRefused(refusal(tr('页面的名字', 'The page name'), code))
        name = stored_form(name)
    spec = normalize_spec(payload.get('spec'))
    for part in spec['components']:
        label = part.get('title') or part['id']
        if part['kind'] == 'board':
            record = _board(conn, part['board'])
            if record is None or not dashboards._may_open(user, record):
                raise PageRefused(tr(f'“{label}”：没有这个看板', f'"{label}": there is no such board'))
            if not any(isinstance(c, dict) and c.get('id') == part['component'] for c in (record['spec'] or {}).get('components') or []):
                raise PageRefused(tr(f'“{label}”：看板“{record["name"]}”里没有组件“{part["component"]}”', f'"{label}": the board "{record["name"]}" has no component "{part["component"]}"'))
        elif part['kind'] == 'object':
            try:
                t = _content(_type_row(conn, part['type'], user))
            except TypeRefused as exc:
                raise PageRefused(tr(f'“{label}”：{exc}', f'"{label}": {exc}')) from None
            if part['key'] and set(part['key']) != set(t['key']):
                raise PageRefused(tr(f'“{label}”：主键要写全“{" + ".join(t["key"])}”', f'"{label}": the key must give all of "{" + ".join(t["key"])}"'))
        else:
            try:
                row = _action_row(conn, part['action'], user)
            except TypeRefused as exc:
                raise PageRefused(tr(f'“{label}”：{exc}', f'"{label}": {exc}')) from None
            if row['state'] != 'confirmed':
                raise PageRefused(tr(f'“{label}”：行为“{part["action"]}”还没有确认，确认之后才能放到页面上', f'"{label}": the action "{part["action"]}" is not confirmed; put it on a page once it is'))
            content = _content(row)
            taken = {i['column'] for i in _inputs(conn, content, _content(element_row(conn, type_id(content['type']))), user)}
            extra = [c for c in part['fixed'] if c not in taken]
            if extra:
                raise PageRefused(tr(f'“{label}”：行为“{part["action"]}”不收“{tr("、", ", ").join(extra)}”', f'"{label}": the action "{part["action"]}" takes no {", ".join(extra)}'))
        got = work_out(conn, user, part)
        if got['status'] != 'ok':
            raise PageRefused(tr(f'“{label}”：{got["message"]}', f'"{label}": {got["message"]}'))
    return name, spec, dashboards._publish(conn, {k: payload.get(k) for k in ('scope', 'visible_to', 'expires_at') if payload.get(k) is not None})


def create_page(conn, user: dict | None, payload: dict) -> dict:
    name, spec, published = _checked(conn, user, payload)
    now = now_text()
    with _writing(conn):
        conn.execute(SCHEMA)
        page_id = conn.execute(f'INSERT INTO app_page({COLUMNS.split(", ", 1)[1]}) VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, ?)',
                               (name, (user or {}).get('id') or 0, (user or {}).get('display_name') or tr('本机', 'local'), json.dumps(spec, ensure_ascii=False),
                                published['scope'], json.dumps(published['visible_to']), published['expires_at'], now, now)).lastrowid
        log_write(conn, _signer(user), f'page:{page_id}', 'page_created', {'name': name, 'scope': published['scope']})   # the audit page (audit_log)
    return page_data(conn, user, page_id)


def _signer(user: dict | None) -> str:
    return (user or {}).get('display_name') or tr('本机', 'local')


def _owned(conn, user: dict | None, page_id, verb: str) -> dict:
    record = _found(conn, user, page_id)
    if not _may_change(user, record):
        raise PageRefused(tr(f'只有页面的主人或管理员能{verb}它', f'Only the page owner or an admin can {"change" if verb == "改" else "delete"} it'), 403)
    return record


def update_page(conn, user: dict | None, payload: dict) -> dict:
    record = _owned(conn, user, payload.get('id'), '改')
    name, spec, published = _checked(conn, user, payload, record)
    with _writing(conn):
        now = _row(conn, record['id'])
        if now is None:
            raise PageRefused(gone_text(), 404)
        if payload.get('version') != now['version']:
            raise PageRefused(tr('这个页面在你打开之后被改过，请刷新后再改', 'This page was changed after you opened it. Refresh and edit again'), 409)
        conn.execute('UPDATE app_page SET name = ?, spec_json = ?, scope = ?, visible_to_json = ?, expires_at = ?, version = version + 1, updated_at = ? WHERE id = ?',
                     (name, json.dumps(spec, ensure_ascii=False), published['scope'], json.dumps(published['visible_to']), published['expires_at'], now_text(), record['id']))
        log_write(conn, _signer(user), f'page:{record["id"]}', 'page_changed', {'name': name, 'scope': published['scope'], 'version': now['version'] + 1})
    return page_data(conn, user, record['id'])


def delete_page(conn, user: dict | None, payload: dict) -> dict:
    with _writing(conn):
        record = _owned(conn, user, payload.get('id'), '删')
        conn.execute('DELETE FROM app_page WHERE id = ?', (record['id'],))
        log_write(conn, _signer(user), f'page:{record["id"]}', 'page_deleted', {'name': record['name']})
    return {'deleted': record['id']}


def parts(conn, user: dict | None) -> dict:
    """What a builder composes a page from: the boards they may open with their components, and the confirmed actions they may see with what each takes."""
    with _one_moment(conn):
        boards = []
        if _made(conn, 'dashboard'):
            for row in conn.execute(f'SELECT {dashboards.COLUMNS} FROM dashboard ORDER BY id DESC').fetchall():
                try:
                    record = dashboards._record(row)
                except ValueError:
                    continue
                if dashboards._may_open(user, record):
                    boards.append({'id': record['id'], 'name': record['name'], 'components': [
                        {'id': c['id'], 'title': c['title'], 'kind': (c.get('chart') or {}).get('kind')} for c in record['spec'].get('components') or [] if isinstance(c, dict) and 'id' in c]})
        actions = []
        for (element_id,) in conn.execute("SELECT element_id FROM element_state WHERE element_id LIKE 'objaction:%' ORDER BY element_id").fetchall():
            row = element_row(conn, element_id)
            if row['state'] != 'confirmed' or not action_visible(conn, row, user):
                continue
            content = _content(row)
            t = _content(element_row(conn, type_id(content['type'])))
            actions.append({'name': content['name'], 'kind': kind_of(content), 'type': content['type'], 'type_name': t['name'], 'says': describe(conn, content),
                            'inputs': [{k: i[k] for k in ('column', 'name', 'type', 'key', 'options')} for i in _inputs(conn, content, t, user)]})
        return {'boards': boards, 'actions': actions}


def press(conn, user: dict | None, who: str | None, payload: dict) -> dict:
    """A button pressed: {page, component, values: {column: value}, reason}. The page's fixed values and the ones typed make the action's submit, which goes the
    one way every submit goes (object_actions.submit): a pending record for a second person to approve, refused and logged when a check fails."""
    record = _found(conn, user, payload.get('page'))
    spec, _ = read_spec(record['spec_json'])
    part = next((p for p in spec['components'] if p['kind'] == 'action' and p['id'] == payload.get('component')), None)
    if part is None:
        raise PageRefused(tr('这个页面上没有这个按钮', 'There is no such button on this page'), 404)
    values = payload.get('values')
    if values in (None, ''):
        values = {}
    if not isinstance(values, dict) or not all(isinstance(k, str) for k in values):
        raise PageRefused(tr('填的值要写成 {列: 取值}', 'The values must be written as {column: value}'))
    row = _action_row(conn, part['action'], user)
    content = _content(row)
    t = _content(element_row(conn, type_id(content['type'])))
    names = {i['column']: i['name'] for i in _inputs(conn, content, t, user)}
    preset = [c for c in values if c in part['fixed']]
    if preset:
        raise PageRefused(tr(f'“{tr("、", ", ").join(names.get(c, c) for c in preset)}”由页面定好了，不在这里填', f'{", ".join(names.get(c, c) for c in preset)} is set by the page and is not typed here'))
    extra = [c for c in values if c not in names]
    if extra:
        raise PageRefused(tr(f'这个按钮不收“{tr("、", ", ").join(extra)}”', f'This button takes no {", ".join(extra)}'))
    merged = {**values, **part['fixed']}
    key = {c: merged[c] for c in t['key'] if c in merged}
    params = None if kind_of(content) == 'delete' else {c: merged[c] for c in content['properties'] if c in merged}
    return submit(conn, {'action': part['action'], 'key': key, 'params': params, 'reason': payload.get('reason')}, who, user)
