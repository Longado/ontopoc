"""Groups on object types (V4): a name a builder gives some types, so that a long list of types (a lab's 35 in 5 groups) reads in parts. The types list, the
relation map's filter and the Q&A scope picker arrange what they show by it.

A group grants nothing. Who sees a type is the type's own list (type_access) and nothing else; the listing says so in `note`. Grouping changes no answer
either: nothing that answers a question, a query or an agent reads this table, and the routes that were there before it answer the same bytes.

For a reader, a type they may not see is absent, and so it leaves no trace here: a group lists and counts only the types the types list shows them
(object_types.list_types: what they may see, and a viewer's confirmed type that waits for another look), and a group none of whose types they may see is
not listed, the same as a group nobody made. A write names only types the writer may see (any other is refused as a type that does not exist) and
leaves the ones kept from them where they are.

A type is in at most one group. A group exists while it holds a type; there is nothing else to it, so it needs no confirmation. Each move is a line of
the type's log (change `group_changed`, the group before and after), as other definition edits are, and the type's log shows it to whoever may read that;
a rename is a line of the group's own (`typegroup:<name>`, change `group_renamed`). A name is kept in NFC with its spaces folded, and a character one cannot
see or that turns the text around is refused, so two groups never look alike.
The table is made on the first write; a workspace with no groups has none. No model is called."""
from __future__ import annotations

import unicodedata

from ontology_poc_generator.lang import tr
from ontology_poc_generator.object_types import TYPE_PREFIX, _visible, element_row, type_id, waiting_for_viewer
from ontology_poc_generator.workspace_store import log_line

TABLE = 'CREATE TABLE IF NOT EXISTS type_group (type_id TEXT PRIMARY KEY, name TEXT NOT NULL)'   # type_id: the type's English name
MAX_NAME = 60
MAX_TYPES = 500
FIELDS = {'name', 'types', 'new_name', 'who'}


class GroupRefused(ValueError):
    """A write that cannot be made: the message is shown to the person; `status` is the HTTP status."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def note() -> str:
    return tr('分组只用来整理列表：不授予任何权限，也不改变任何回答。谁能看到一个对象类型，只看这个类型自己的权限。',
              'A group only arranges lists: it grants no access and changes no answer. Who sees an object type is set on the type alone.')


def _has_table(conn) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'type_group'").fetchone() is not None


def _stored(conn) -> dict[str, str]:
    """{type: group} as stored, every type (the caller keeps to what its reader may see)."""
    return dict(conn.execute('SELECT type_id, name FROM type_group ORDER BY type_id').fetchall()) if _has_table(conn) else {}


def listed(conn, user: dict | None) -> list[str]:
    """The English names of the types the types list shows this person, by name (object_types.list_types, without its counts)."""
    out = []
    for (element_id,) in conn.execute("SELECT element_id FROM element_state WHERE element_id LIKE 'objtype:%' ORDER BY element_id").fetchall():
        row = element_row(conn, element_id)
        if waiting_for_viewer(conn, row, user) or _visible(conn, row, user):
            out.append(element_id[len(TYPE_PREFIX):])
    return out


def _listing(conn, user: dict | None) -> dict:
    shown = listed(conn, user)
    stored = _stored(conn)
    groups: dict[str, list[str]] = {}
    for t in shown:
        if t in stored:
            groups.setdefault(stored[t], []).append(t)
    return {'groups': [{'name': name, 'types': types, 'count': len(types)} for name, types in sorted(groups.items())],
            'ungrouped': [t for t in shown if t not in stored], 'note': note()}


def listing(conn, user: dict | None) -> dict:
    """GET /api/workspace/type-groups: {groups: [{name, types, count}] by name, ungrouped: [types], note}, only what this person may see; one read."""
    from ontology_poc_generator.needed_questions import _one_moment   # a read transaction, or the caller's
    with _one_moment(conn):
        return _listing(conn, user)


def members(conn, user: dict | None, name: str) -> list[str]:
    """The types of the group `name` this person may see (none for a group that does not exist, or holds only types kept from them). Inside the caller's read."""
    stored = _stored(conn)
    return [t for t in listed(conn, user) if stored.get(t) == name]


UNSEEN = ('Cc', 'Cf', 'Cs', 'Co', 'Cn', 'Zl', 'Zp')   # control, format (zero-width, direction marks, soft hyphen), lone surrogates, private use, unassigned, line breaks


def _name(value, field: str) -> str:
    """A group name as kept: NFC, every run of spaces (of any width) one space, trimmed. A character one cannot see or that turns the text around is refused,
    so two groups never look alike, and a name written decomposed is the same group as the one written composed."""
    if not isinstance(value, str) or any(unicodedata.category(c) in UNSEEN for c in value):
        raise GroupRefused(tr(f'{field} 里有看不见或改变文字方向的字符', f'{field} holds a character that cannot be seen or that changes the text direction'))
    text = ' '.join(unicodedata.normalize('NFC', value).split())
    if not text or len(text) > MAX_NAME:
        raise GroupRefused(tr(f'{field} 要写 1 到 {MAX_NAME} 个字，在一行里', f'{field} must be 1 to {MAX_NAME} characters, on one line'))
    return text


def _types(value) -> list[str] | None:
    if value is None:
        return None
    if not isinstance(value, list) or len(value) > MAX_TYPES or not all(isinstance(t, str) and not any(unicodedata.category(c) == 'Cs' for c in t) for t in value):   # a lone surrogate cannot be sent back
        raise GroupRefused(tr(f'types 要写对象类型英文名的列表，最多 {MAX_TYPES} 个', f'types must be a list of object type English names, at most {MAX_TYPES}'))
    return list(dict.fromkeys(value))


def set_group(conn, user: dict | None, payload: dict, who: str | None) -> dict:
    """POST /api/workspace/type-groups {name, types?, new_name?}: the group `name` holds exactly `types` of what the writer may see (each moved out of any
    other group; one of theirs it held and `types` leaves out comes out; an empty list ends it for them), then, with `new_name`, the group is called that.
    A type kept from the writer stays as it was, unless the group it is in is renamed. Each move is a line of the type's log; a rename is one line of the
    group's (`typegroup:<new name>`), so a writer leaves nothing in the log of a type kept from them. Renaming onto another group the writer sees is
    refused; onto one they see none of (to them, no group), it joins it. Returns the listing as the writer sees it."""
    if not isinstance(payload, dict):
        raise GroupRefused(tr('请求要是一个 JSON 对象', 'The request must be a JSON object'))
    extra = sorted(set(payload) - FIELDS)
    if extra:
        raise GroupRefused(tr(f'没有这些字段：{"、".join(extra)}', f'No field {", ".join(extra)}'))
    name = _name(payload.get('name'), 'name')
    types = _types(payload.get('types'))
    new_name = None if payload.get('new_name') is None else _name(payload.get('new_name'), 'new_name')
    if types is None and new_name is None:
        raise GroupRefused(tr('要写 types（这个分组有哪些对象类型），或者 new_name（新的名字）', 'Write types (the object types in the group) or new_name (its new name)'))
    conn.execute('BEGIN IMMEDIATE')
    try:
        conn.execute(TABLE)
        shown = set(listed(conn, user))
        for t in types or []:
            if t not in shown:   # one kept from the writer is refused as one that does not exist
                raise GroupRefused(tr(f'没有对象类型“{t}”', f'There is no object type "{t}"'), 404)
        stored = _stored(conn)
        after = dict(stored)
        if types is not None:
            for t in [t for t, g in after.items() if g == name and t in shown and t not in types]:
                del after[t]
            after.update({t: name for t in types})
        renaming = new_name is not None and new_name != name and any(g == name and t in shown for t, g in after.items())   # a group they see none of is not theirs to rename
        if renaming and any(g == new_name and t in shown for t, g in after.items()):
            raise GroupRefused(tr(f'已经有叫“{new_name}”的分组；要合在一起，请把对象类型移过去', f'There is already a group named "{new_name}"; to join them, move the object types into it'), 409)
        for t in sorted(set(stored) | set(after)):
            if stored.get(t) == after.get(t):
                continue
            if t in after:
                conn.execute('INSERT INTO type_group(type_id, name) VALUES (?, ?) ON CONFLICT(type_id) DO UPDATE SET name = excluded.name', (t, after[t]))
            else:
                conn.execute('DELETE FROM type_group WHERE type_id = ?', (t,))
            log_line(conn, who or 'local', type_id(t), 'group_changed', before={'group': stored.get(t)}, after={'group': after.get(t)})
        if renaming:
            conn.execute('UPDATE type_group SET name = ? WHERE name = ?', (new_name, name))
            log_line(conn, who or 'local', f'typegroup:{new_name}', 'group_renamed', before={'name': name}, after={'name': new_name})
        body = _listing(conn, user)
    except BaseException:
        conn.execute('ROLLBACK')
        raise
    conn.execute('COMMIT')
    return body
