"""Who may see an object type: everyone, or the people named (an allow-list; there are no "not these" rules). Admins see every type. A viewer
sees a type only when it is also confirmed (object_types._visible adds that). The list is not part of what a person confirms: changing it
leaves the state alone and goes to the log as access_changed, with who.

A type nobody may see is nobody's but the admins'; every read path (list, detail, objects, log, relations, the queue, the dataset "used by", the
task list, the question scope) asks can_access / visible_type_ids here, so there is one place that says who sees what.
"""
from __future__ import annotations

from ontology_poc_generator.lang import tr
import json

from ontology_poc_generator.row_rules import has_rules, holds_all_rows, rules_of, types_on_dataset_of
from ontology_poc_generator.workspace_store import log_line

TYPE_PREFIX = 'objtype:'


class AccessRefused(ValueError):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def allowed_ids(conn, type_element_id: str) -> list[int] | None:
    """The user ids on the list, or None when the type is visible to everyone."""
    row = conn.execute('SELECT user_ids_json FROM type_access WHERE type_id = ?', (type_element_id,)).fetchone()
    return None if row is None else json.loads(row[0])


def visible_to(conn, type_element_id: str) -> str | list[str]:
    """'everyone', or the names of the people on the list (for a page that says who sees the type)."""
    allowed = allowed_ids(conn, type_element_id)
    return 'everyone' if allowed is None else _names(conn, allowed)


def can_access(conn, type_element_id: str, user: dict | None) -> bool:
    """Whether this person may see the type at all (a viewer's need for it to be confirmed is checked by the caller). The local no-sign-in
    person and admins see everything. A type whose dataset a pipeline writes is not theirs either when they are kept from anything that pipeline reads (the
    figures are those rows' figures), whatever list the type itself carries; worked out on each call."""
    return _can(conn, type_element_id, user, set())


def _can(conn, type_element_id: str, user: dict | None, seen: set[str]) -> bool:
    if user is None or user['role'] == 'admin':
        return True
    allowed = allowed_ids(conn, type_element_id)
    if allowed is not None and user['id'] not in allowed:
        return False
    return not any(_made_from_hidden(conn, d[len('dataset:'):], user, seen) for (d,) in conn.execute(
        "SELECT depends_on FROM element_dep WHERE element_id = ? AND depends_on LIKE 'dataset:%'", (type_element_id,)))


def _type_hidden(conn, element_id: str, user: dict, seen: set[str]) -> bool:
    return (not _can(conn, element_id, user, seen) or (has_rules(conn, element_id) and not holds_all_rows(conn, element_id, user))   # a row-ruled type holds rows they may not see
            or bool(hidden_columns(conn, element_id, user)))   # and a type with a column kept from them holds values they may not see


def _view_hidden(conn, view_element_id: str, user: dict, seen: set[str]) -> bool:
    deps = [d for (d,) in conn.execute('SELECT depends_on FROM element_dep WHERE element_id = ?', (view_element_id,))]
    return any(_type_hidden(conn, d, user, seen) for d in deps if d.startswith('objtype:')) or any(_hidden(conn, d[len('dataset:'):], user, seen) for d in deps if d.startswith('dataset:'))


def _hidden(conn, name: str, user: dict, seen: set[str]) -> bool:
    if name in seen:   # pipelines cannot loop (a write that reads its own output is refused), but a bad row must not make this loop
        return False
    seen.add(name)
    if any(_type_hidden(conn, element_id, user, seen) for (element_id,) in conn.execute(
            "SELECT element_id FROM element_dep WHERE depends_on = ? AND element_id LIKE 'objtype:%'", (f'dataset:{name}',))):
        return True
    return _made_from_hidden(conn, name, user, seen)


def _made_from_hidden(conn, name: str, user: dict, seen: set[str]) -> bool:
    """Only the producer chain: the dataset is written by a pipeline that reads something this person is kept from. (Not the types that read the dataset itself:
    those ask this first, to know whether they are theirs.)"""
    producer = conn.execute("SELECT depends_on FROM element_dep WHERE element_id = ? AND depends_on LIKE 'pipeline:%'", (f'dataset:{name}',)).fetchone()
    if producer is None:
        return False
    for (depends_on,) in conn.execute('SELECT depends_on FROM element_dep WHERE element_id = ?', (producer[0],)).fetchall():   # what the pipeline reads now, so a rule added later counts
        if depends_on.startswith('dataset:') and _hidden(conn, depends_on[len('dataset:'):], user, seen):
            return True
        if depends_on.startswith('objview:') and _view_hidden(conn, depends_on, user, seen):
            return True
    return False


def dataset_hidden(conn, name: str, user: dict | None) -> bool:
    """A dataset that a type this person may not see reads is not theirs to see either: its rows, its download, an upload to it, its removal. Only
    admins, and people allowed to see every type that reads it, get past this; to everyone else it is not found. A type with row rules makes its dataset the
    admins' too: the dataset holds the rows a rule keeps from them. A dataset a pipeline writes is hidden from whoever is kept from anything the pipeline reads
    (a dataset, or a view and the type under it, down through earlier pipelines): it holds those rows' figures. This is worked out on each call, so a rule added
    after a run hides the output from then on."""
    if user is None or user['role'] == 'admin':
        return False
    return _hidden(conn, name, user, set())


def view_input_hidden(conn, view_element_id: str, user: dict | None) -> bool:
    """A view that stands on a type, or a dataset, this person is kept from (see dataset_hidden)."""
    if user is None or user['role'] == 'admin':
        return False
    return _view_hidden(conn, view_element_id, user, set())


def visible_type_ids(conn, user: dict | None, confirmed_only: bool = False, as_stored: bool = False) -> list[str]:
    """The English names of the types this person may see, by name; a viewer's are the confirmed ones, and with confirmed_only so are everyone's
    (the scope of a question: confirmed types the asker may see and nothing else). Confirmed is as a reader sees it (object_types.presented_row: a type whose value
    rules are not known to hold is not), unless `as_stored`, for a caller that applies that test itself."""
    from ontology_poc_generator.object_types import element_row, presented_row   # object_types reads this module: imported here, where it is used
    out = []
    for element_id, state in conn.execute("SELECT element_id, state FROM element_state WHERE element_id LIKE 'objtype:%' ORDER BY element_id").fetchall():
        viewer = user is not None and user['role'] == 'viewer'
        if (viewer or confirmed_only) and (state != 'confirmed' or (not as_stored and presented_row(conn, element_row(conn, element_id))['state'] != 'confirmed')):   # value rules not known to hold: not confirmed to a reader
            continue
        if can_access(conn, element_id, user):
            out.append(element_id[len(TYPE_PREFIX):])
    return out


def _names(conn, ids: list[int]) -> list[str]:
    return [r[0] for r in conn.execute(f'SELECT display_name FROM user WHERE id IN ({",".join("?" * len(ids))}) ORDER BY display_name', ids)] if ids else []


def set_access(conn, english_name: str, visible_to, who: str | None) -> dict:
    """visible_to: 'everyone' or a list of user ids. Returns {'visible_to': 'everyone' | [names]}."""
    element_id = f'{TYPE_PREFIX}{english_name}'
    if conn.execute('SELECT 1 FROM element_state WHERE element_id = ?', (element_id,)).fetchone() is None:
        raise AccessRefused(tr('没有这个对象类型', 'There is no such object type'), 404)
    before = allowed_ids(conn, element_id)
    if visible_to == 'everyone':
        ids = None
    elif isinstance(visible_to, list) and all(isinstance(i, int) and not isinstance(i, bool) for i in visible_to):
        ids = sorted(set(visible_to))
        known = {r[0] for r in conn.execute(f'SELECT id FROM user WHERE id IN ({",".join("?" * len(ids))})', ids)} if ids else set()
        if set(ids) - known:
            raise AccessRefused(tr('名单里有不存在的账号', 'The list has an account that does not exist'))
    else:
        raise AccessRefused(tr('可见范围要写成 everyone，或一份账号编号的名单', 'Visibility must be everyone, or a list of account ids'))
    if ids == before:
        return {'visible_to': 'everyone' if ids is None else _names(conn, ids)}
    conn.execute('BEGIN IMMEDIATE')
    try:
        if ids is None:
            conn.execute('DELETE FROM type_access WHERE type_id = ?', (element_id,))
        else:
            conn.execute('INSERT OR REPLACE INTO type_access(type_id, user_ids_json) VALUES (?, ?)', (element_id, json.dumps(ids)))
        log_line(conn, who or tr('未署名', 'unsigned'), element_id, 'access_changed',
                 before={'visible_to': 'everyone' if before is None else _names(conn, before)},
                 after={'visible_to': 'everyone' if ids is None else _names(conn, ids)})
        conn.execute('COMMIT')
    except BaseException:
        conn.execute('ROLLBACK')
        raise
    return {'visible_to': 'everyone' if ids is None else _names(conn, ids)}


# --- columns kept from people ---------------------------------------------------------------------------------------------------------------------------

def anything_hidden(conn, user: dict | None) -> bool:
    """Whether any object type holds something kept from this person: the type itself, rows a row rule keeps from them, or a column kept from them
    (_type_hidden). From their own limits only. Admins and the local no-sign-in person: nothing."""
    if user is None or user['role'] == 'admin':
        return False
    return any(_type_hidden(conn, e, user, set()) for (e,) in conn.execute("SELECT element_id FROM element_state WHERE element_id LIKE 'objtype:%' ORDER BY element_id"))


def column_allowed(conn, type_element_id: str) -> dict[str, list[int]]:
    """{column: the user ids who may see it} for the columns of this type that are not everyone's."""
    return {c: json.loads(ids) for c, ids in conn.execute('SELECT column_name, user_ids_json FROM column_access WHERE type_id = ?', (type_element_id,))}


def held_columns(conn, dataset: str, user: dict | None) -> tuple[list[str], int]:
    """(the columns of this dataset that a rule is on, as many as this person may be told of by name; how many more there are that are kept from them). A rule is on
    a column when a type that reads the dataset has it kept from some people (column_access), its values hidden (value_privacy) or a row rule reading it. Rules are
    keyed by the exact column name, so a new version that loses or renames such a column leaves its rule on nothing (workspace_datasets._held_guard)."""
    types = [e for (e,) in conn.execute("SELECT element_id FROM element_state WHERE element_id LIKE 'objtype:%' AND json_extract(content_json, '$.dataset') = ? ORDER BY element_id", (dataset,))]
    if not types:
        return [], 0
    marks = ','.join('?' * len(types))
    held = {c for (c,) in conn.execute(f'SELECT column_name FROM column_access WHERE type_id IN ({marks})', types)}
    held |= {c for (c,) in conn.execute(f'SELECT column_name FROM value_privacy WHERE type_id IN ({marks})', types)}
    held |= {c for (c,) in conn.execute(f"SELECT column_name FROM row_rule WHERE type_id IN ({marks}) AND column_name != ''", types)}
    kept_from_them = set().union(*(hidden_columns(conn, t, user) for t in types)) if user is not None else set()
    return sorted(held - kept_from_them), len(held & kept_from_them)


def hidden_columns(conn, type_element_id: str, user: dict | None) -> set[str]:
    """The columns of this type kept from this person: for them the type is the type without these properties. Admins and the local no-sign-in person: none.
    Like a row rule, keeping a column binds the dataset's column: a column kept on any type reading the same dataset is kept on this one too, so a second type
    over the same table is no way round."""
    if user is None or user['role'] == 'admin':
        return set()
    if not conn.execute('SELECT 1 FROM column_access LIMIT 1').fetchone():
        return set()
    return {c for t in types_on_dataset_of(conn, type_element_id) for c, ids in column_allowed(conn, t).items() if user['id'] not in ids}


def _content(conn, element_id: str) -> dict | None:
    row = conn.execute('SELECT content_json FROM element_state WHERE element_id = ?', (element_id,)).fetchone()
    return json.loads(row[0]) if row and row[0] else None


def columns_read(conn, element_id: str, content: dict | None = None) -> set[tuple[str, str]]:
    """The (type element id, column) pairs an element reads: a meaning its column, a view its conditions and "latest" columns, a relation its two join columns,
    an action the columns it writes and tests, a derived property its inputs, what it counts, its conditions and the join columns of every relation on its path."""
    content = content if content is not None else _content(conn, element_id)
    kind = element_id.partition(':')[0]
    t = lambda english: f'{TYPE_PREFIX}{english}'
    if kind == 'enum' and content is None and element_id.count(':') >= 2:   # a retired set of meanings keeps no content: its id still names the column
        return {(t(element_id.split(':')[1]), element_id.split(':', 2)[2])}
    if content is None:
        return set()
    if kind == 'enum':
        return {(t(content['type']), content['column'])} if 'type' in content and 'column' in content else {(t(element_id.split(':')[1]), element_id.split(':', 2)[2])}
    if kind == 'objview':
        latest = content.get('latest') or {}
        out = {(t(content['type']), c) for c in [*(f['column'] for f in content['filters']), *latest.get('key', []), *([latest['order']] if latest.get('order') else [])]}
        for d in content.get('derived') or []:   # a per-row formula it compares reads that formula's columns
            out |= columns_read(conn, f'derived:{content["type"]}:{d["property"]}')
        return out
    if kind == 'relation':
        return {(t(content[e]), c) for e in ('from', 'to') for c in (content[f'{e}_column'] if isinstance(content[f'{e}_column'], list) else [content[f'{e}_column']])}
    if kind == 'objaction':
        from ontology_poc_generator.object_actions import chain_columns, conditions_of, kind_of
        written = list(content['properties'])
        if kind_of(content) == 'delete':   # a delete reads the whole row: it removes every column, and shows them on the request
            written = [p['column'] for p in (_content(conn, t(content['type'])) or {}).get('properties', [])]
        return ({(t(content['type']), c) for c in [*written, *(c['column'] for c in conditions_of(content))]}
                | {(t(s['type']), s['column']) for s in (content.get('choices') or {}).values()}   # the values it offers are that column's
                | (chain_columns(conn, content) if kind_of(content) == 'chain' else set()))   # a chain: what each step writes, joins on and copies
    if kind == 'measure':   # a confirmed measure (measures): its column (a derived property's own columns), its view, its time column, the parts of a ratio
        out = {(t(content['type']), c) for c in [content.get('column') if not content.get('derived') else None, (content.get('time') or {}).get('column')] if c}
        if content.get('derived'):
            out |= columns_read(conn, f'derived:{content["type"]}:{content["derived"]}')
        if content.get('view'):
            out |= columns_read(conn, f'objview:{content["view"]}')
        for part in (content.get('ratio') or {}).values():
            if part != element_id:
                out |= columns_read(conn, part)
        return out
    if kind == 'derived':
        measured = t(content['types'][-1]) if content.get('types') else t(content['type'])
        latest = content.get('latest') or {}
        out = {(t(content['type']), i['column']) for i in content.get('inputs') or []}
        out |= {(measured, c) for c in [(content.get('measure') or {}).get('column'), *(f['column'] for f in content.get('conditions') or []), latest.get('order'), latest.get('tie')] if c}
        for relation in content.get('path') or []:
            out |= columns_read(conn, f'relation:{relation}')
        return out
    return set()


def reads_hidden(conn, element_id: str, user: dict | None, content: dict | None = None) -> bool:
    """Whether the element reads a column kept from this person: then it is not there for them (what it says, counts or shows comes from that column)."""
    if user is None or user['role'] == 'admin':
        return False
    return any(c in hidden_columns(conn, type_element_id, user) for type_element_id, c in columns_read(conn, element_id, content))


def set_column_access(conn, english_name: str, column: str, visible_to, who: str | None) -> dict:
    """visible_to: 'everyone' or a list of user ids (admins always see it). A key column cannot be kept from anyone: it names the objects; keep the whole type
    from them instead. Returns {'visible_to': 'everyone' | [names]}."""
    element_id = f'{TYPE_PREFIX}{english_name}'
    content = _content(conn, element_id)
    if content is None:
        raise AccessRefused(tr('没有这个对象类型', 'There is no such object type'), 404)
    if column not in {p['column'] for p in content['properties']}:
        raise AccessRefused(tr(f'“{column}”不是这个对象类型的属性', f'"{column}" is not a property of this object type'))
    if any(column in (_content(conn, t) or {}).get('key', []) for t in types_on_dataset_of(conn, element_id)):
        raise AccessRefused(tr(f'“{column}”是编号列，标明每个对象是谁，不能只对一部分人藏起来；要藏就把整个类型对他们藏起来', f'"{column}" is a key column that says who each object is, so it cannot be hidden from only some people; to hide it, hide the whole type from them'))
    before = column_allowed(conn, element_id).get(column)
    if visible_to == 'everyone':
        ids = None
    elif isinstance(visible_to, list) and all(isinstance(i, int) and not isinstance(i, bool) for i in visible_to):
        ids = sorted(set(visible_to))
        known = {r[0] for r in conn.execute(f'SELECT id FROM user WHERE id IN ({",".join("?" * len(ids))})', ids)} if ids else set()
        if set(ids) - known:
            raise AccessRefused(tr('名单里有不存在的账号', 'The list has an account that does not exist'))
    else:
        raise AccessRefused(tr('可见范围要写成 everyone，或一份账号编号的名单', 'Visibility must be everyone, or a list of account ids'))
    said = lambda v: 'everyone' if v is None else _names(conn, v)
    if ids == before:
        return {'visible_to': said(ids)}
    conn.execute('BEGIN IMMEDIATE')
    try:
        if ids is None:
            conn.execute('DELETE FROM column_access WHERE type_id = ? AND column_name = ?', (element_id, column))
        else:
            conn.execute('INSERT OR REPLACE INTO column_access(type_id, column_name, user_ids_json) VALUES (?, ?, ?)', (element_id, column, json.dumps(ids)))
        log_line(conn, who or tr('未署名', 'unsigned'), element_id, 'column_access_changed', before={'column': column, 'visible_to': said(before)}, after={'column': column, 'visible_to': said(ids)})
        conn.execute('COMMIT')
    except BaseException:
        conn.execute('ROLLBACK')
        raise
    return {'visible_to': said(ids)}


def hidden_values(conn, type_element_id: str) -> set[str]:
    """The columns of this type whose values are never sent to the model that reads a question (a builder's switch on the type page). Not part of what a
    person confirms: flipping it leaves the state alone and goes to the log."""
    return {c for (c,) in conn.execute('SELECT column_name FROM value_privacy WHERE type_id = ?', (type_element_id,))}


def set_values_hidden(conn, english_name: str, column: str, hidden: bool, who: str | None) -> dict:
    element_id = f'{TYPE_PREFIX}{english_name}'
    row = conn.execute('SELECT content_json FROM element_state WHERE element_id = ?', (element_id,)).fetchone()
    if row is None:
        raise AccessRefused(tr('没有这个对象类型', 'There is no such object type'), 404)
    if column not in {p['column'] for p in json.loads(row[0])['properties']}:
        raise AccessRefused(tr(f'这个对象类型没有属性“{column}”', f'This object type has no property "{column}"'))
    if not isinstance(hidden, bool):
        raise AccessRefused(tr('hide_values 要写成 true 或 false', 'hide_values must be true or false'))
    if hidden == (column in hidden_values(conn, element_id)):
        return {'hide_values': hidden}
    conn.execute('BEGIN IMMEDIATE')
    try:
        if hidden:
            conn.execute('INSERT OR IGNORE INTO value_privacy(type_id, column_name) VALUES (?, ?)', (element_id, column))
        else:
            conn.execute('DELETE FROM value_privacy WHERE type_id = ? AND column_name = ?', (element_id, column))
        log_line(conn, who or tr('未署名', 'unsigned'), element_id, 'values_privacy_changed', after={'column': column, 'hide_values': hidden})
        conn.execute('COMMIT')
    except BaseException:
        conn.execute('ROLLBACK')
        raise
    return {'hide_values': hidden}


def access_table(conn) -> dict:
    """The admin's page: every type with who sees it, and the people (not disabled) a list can name."""
    people = [{'id': i, 'name': n, 'role': r, 'attrs': json.loads(a or '{}')} for i, n, r, a in conn.execute(
        'SELECT id, display_name, role, attrs_json FROM user WHERE disabled = 0 ORDER BY role DESC, display_name')]
    types = []
    for element_id, state, content in conn.execute("SELECT element_id, state, content_json FROM element_state WHERE element_id LIKE 'objtype:%' ORDER BY element_id").fetchall():
        allowed = allowed_ids(conn, element_id)
        c = json.loads(content)
        types.append({'id': element_id[len(TYPE_PREFIX):], 'name': c['name'], 'state': state, 'everyone': allowed is None, 'user_ids': allowed or [],
                      'columns': [{'column': p['column'], 'name': p['name'], 'key': p['column'] in c['key']} for p in c['properties']], 'row_rules': rules_of(conn, element_id),
                      'column_access': column_allowed(conn, element_id)})
    return {'people': people, 'types': types}
