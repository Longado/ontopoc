"""Groups on object types (V4): a name a builder gives some types, so that a long list of types (a lab's 35 in 5 groups) reads in parts. The types list, the
relation map's filter and the Q&A scope picker arrange what they show by it.

A group grants nothing. Who sees a type is the type's own list (type_access) and nothing else; the listing says so in `note`. Grouping changes no answer
either: nothing that answers a question, a query or an agent reads this table, and the routes that were there before it answer the same bytes.

For a reader, a type they may not see is absent, and so it leaves no trace here: a group lists and counts only the types the types list shows them
(object_types.list_types: what they may see, and a viewer's confirmed type that waits for another look), and a group none of whose types they may see is
not listed, the same as a group nobody made. A write names only types the writer may see (any other is refused as a type that does not exist) and
leaves the ones kept from them where they are.

A group has its own id: an existing group is written to, and the map filtered, by id, never by name, so a group a writer sees none of is never joined by
a group they make of the same name, and a reader may see two groups of one name (the page tells them apart by id). A type is in at most one group. A
group exists while it holds a type; there is nothing else to it, so it needs no confirmation. Each move is a line of
the type's log (change `group_changed`, the group before and after), as other definition edits are, and the type's log shows it to whoever may read that;
a rename is a line of the group's own (`typegroup:<id>`, change `group_renamed`). A name is kept in NFC with its spaces folded, and a character one cannot
see or that turns the text around is refused, so two groups never look alike.
The tables are made on the first write (workspace_store.TYPE_GROUP_TABLES; rows kept by name before ids are moved when the workspace is opened). No model is called."""
from __future__ import annotations

import re
import unicodedata

from ontology_poc_generator.lang import tr
from ontology_poc_generator.name_text import refusal, refused_in_name, stored_form, twin
from ontology_poc_generator.object_types import TYPE_PREFIX, _visible, element_row, type_id, waiting_for_viewer
from ontology_poc_generator.workspace_store import TYPE_GROUP_TABLES, log_line

MAX_NAME = 60
MAX_TYPES = 500
FIELDS = {'group', 'name', 'types', 'new_name', 'who'}
GROUP_ID = re.compile(r'[0-9]{1,18}', re.ASCII)


class GroupRefused(ValueError):
    """A write that cannot be made: the message is shown to the person; `status` is the HTTP status."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def note() -> str:
    return tr('分组只用来整理列表：不授予任何权限，也不改变任何回答。谁能看到一个对象类型，只看这个类型自己的权限。',
              'A group only arranges lists: it grants no access and changes no answer. Who sees an object type is set on the type alone.')


def _has_table(conn) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'type_group_member'").fetchone() is not None


def _stored(conn) -> dict[str, int]:
    """{type: group id} as stored, every type (the caller keeps to what its reader may see)."""
    return dict(conn.execute('SELECT type_id, group_id FROM type_group_member ORDER BY type_id').fetchall()) if _has_table(conn) else {}


def _names(conn) -> dict[int, str]:
    return dict(conn.execute('SELECT id, name FROM type_group').fetchall()) if _has_table(conn) else {}


def listed(conn, user: dict | None) -> list[str]:
    """The English names of the types the types list shows this person, by name (object_types.list_types, without its counts)."""
    out = []
    for (element_id,) in conn.execute("SELECT element_id FROM element_state WHERE element_id LIKE 'objtype:%' ORDER BY element_id").fetchall():
        row = element_row(conn, element_id)
        if waiting_for_viewer(conn, row, user) or _visible(conn, row, user):
            out.append(element_id[len(TYPE_PREFIX):])
    return out


def _seen(shown, stored: dict[str, int]) -> dict[int, list[str]]:
    """{group id: its types this reader sees}, only the groups that hold one."""
    groups: dict[int, list[str]] = {}
    for t in shown:
        if t in stored:
            groups.setdefault(stored[t], []).append(t)
    return groups


def _listing(conn, user: dict | None) -> dict:
    shown = listed(conn, user)
    stored, names = _stored(conn), _names(conn)
    groups = _seen(shown, stored)
    return {'groups': [{'id': g, 'name': names[g], 'types': types, 'count': len(types)} for g, types in sorted(groups.items(), key=lambda kv: (names[kv[0]], kv[0]))],
            'ungrouped': [t for t in shown if t not in stored], 'note': note()}


def listing(conn, user: dict | None) -> dict:
    """GET /api/workspace/type-groups: {groups: [{name, types, count}] by name, ungrouped: [types], note}, only what this person may see; one read."""
    from ontology_poc_generator.needed_questions import _one_moment   # a read transaction, or the caller's
    with _one_moment(conn):
        return _listing(conn, user)


def group_id(value) -> int | None:
    """A group id as the map's filter or a write gives it: a whole number, or None for anything else (which is no group)."""
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    return int(value) if isinstance(value, str) and GROUP_ID.fullmatch(value) else None


def members(conn, user: dict | None, group: int | None) -> list[str]:
    """The types of group `group` this person may see (none for a group that does not exist, or holds only types kept from them). Inside the caller's read."""
    stored = _stored(conn)
    return [t for t in listed(conn, user) if group is not None and stored.get(t) == group]


def name_seen(conn, group: int | None, seen: list[str]) -> str | None:
    """The group's name when the reader sees one of its types (`seen`, from members), else None: a group they see none of is not named to them."""
    return _names(conn).get(group) if seen else None


UNSEEN = ('Cc', 'Cs', 'Co', 'Cn', 'Zl', 'Zp')   # control, lone surrogates, private use, unassigned, line breaks; the format characters that spoof a name are name_text's, the joiners scripts need pass


def _same_name(value, stored: str) -> bool:
    """Whether the text a person sent is the group's own stored name (as _name keeps one: NFC, runs of spaces one space)."""
    return isinstance(value, str) and ' '.join(unicodedata.normalize('NFC', value).split()) == stored


def _name(value, field: str) -> str:
    """A group name as kept: NFC, every run of spaces (of any width) one space, trimmed. A character one cannot see or that turns the text around is refused,
    so two groups never look alike, and a name written decomposed is the same group as the one written composed."""
    if isinstance(value, str) and (code := refused_in_name(value)):
        raise GroupRefused(refusal(field, code))
    if not isinstance(value, str) or any(unicodedata.category(c) in UNSEEN for c in value):
        raise GroupRefused(tr(f'{field} 里有看不见或改变文字方向的字符', f'{field} holds a character that cannot be seen or that changes the text direction'))
    text = stored_form(value)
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
    """POST /api/workspace/type-groups: {name, types} makes a new group of those types; {group, types?, new_name?} changes the group of that id: it holds
    exactly `types` of what the writer may see (one of theirs it held and `types` leaves out comes out; an empty list ends it for them), then is called
    `new_name`. A type put in a group is moved out of any other. A type kept from the writer stays as it was, and a group they see none of is not there
    for them: addressed by id it is refused as one that does not exist, and its name is free for them, so a new group or a rename of that name is a group
    of its own, never joined to it. A name the writer sees on another group is refused (409). Each move is a line of the type's log; a rename is one line
    of the group's (`typegroup:<id>`), so a writer leaves nothing in the log of a type kept from them. A group left with no type is gone. Returns the
    listing as the writer sees it."""
    if not isinstance(payload, dict):
        raise GroupRefused(tr('请求要是一个 JSON 对象', 'The request must be a JSON object'))
    extra = sorted(set(payload) - FIELDS)
    if extra:
        raise GroupRefused(tr(f'没有这些字段：{"、".join(extra)}', f'No field {", ".join(extra)}'))
    if (payload.get('group') is None) == (payload.get('name') is None):
        raise GroupRefused(tr('要写 group（已有分组的编号）或 name（新分组的名字），二者选一', 'Write group (the id of an existing group) or name (a new group\'s), one of them'))
    types = _types(payload.get('types'))
    new_name, new_refused = None, None
    if payload.get('new_name') is not None:
        try:
            new_name = _name(payload.get('new_name'), 'new_name')
        except GroupRefused as exc:   # a name written before the rule passes when it is the group's own and unchanged: known only once the group is read
            new_name, new_refused = payload.get('new_name'), exc
    if payload.get('name') is not None:
        name = _name(payload.get('name'), 'name')
        if new_name is not None or not types:
            raise GroupRefused(tr('新分组要写它的对象类型（types，至少一个），不写 new_name', 'A new group takes its object types (types, at least one) and no new_name'))
        wanted = None
    else:
        wanted = payload.get('group') if isinstance(payload.get('group'), int) and not isinstance(payload.get('group'), bool) else None
        if wanted is None:
            raise GroupRefused(tr('group 要写分组的编号（整数）', 'group must be the id of a group (a whole number)'))
        if types is None and new_name is None:
            raise GroupRefused(tr('要写 types（这个分组有哪些对象类型），或者 new_name（新的名字）', 'Write types (the object types in the group) or new_name (its new name)'))
    conn.execute('BEGIN IMMEDIATE')
    try:
        for table in TYPE_GROUP_TABLES:
            conn.execute(table)
        shown = set(listed(conn, user))
        for t in types or []:
            if t not in shown:   # one kept from the writer is refused as one that does not exist
                raise GroupRefused(tr(f'没有对象类型“{t}”', f'There is no object type "{t}"'), 404)
        stored, names = _stored(conn), _names(conn)

        def taken(text: str, groups: dict[str, int], but: int | None = None) -> bool:   # a name on a group the writer sees
            return any(twin(text, [names[g]]) is not None for t, g in groups.items() if t in shown and g != but)   # in any spelling that reads the same (name_text.twin)
        if wanted is None:
            if taken(name, stored):
                raise GroupRefused(tr(f'已经有叫“{name}”的分组；要加对象类型，请改那个分组', f'There is already a group named "{name}"; to add object types, change that group'), 409)
            target = conn.execute('INSERT INTO type_group(name) VALUES (?) RETURNING id', (name,)).fetchone()[0]
            names[target] = name
        else:
            if not any(g == wanted and t in shown for t, g in stored.items()):   # one they see none of is the same as none
                raise GroupRefused(tr('没有这个分组', 'There is no such group'), 404)
            target = wanted
        after = dict(stored)
        if types is not None:
            for t in [t for t, g in after.items() if g == target and t in shown and t not in types]:
                del after[t]
            after.update({t: target for t in types})
        if new_refused is not None:
            if wanted is None or _same_name(new_name, names[target]) is False:
                raise new_refused
            new_name = names[target]   # the group's own stored name, sent back unchanged: no rename
        renaming = new_name is not None and new_name != names[target] and any(g == target and t in shown for t, g in after.items())
        if renaming and taken(new_name, after, but=target):
            raise GroupRefused(tr(f'已经有叫“{new_name}”的分组；要合在一起，请把对象类型移过去', f'There is already a group named "{new_name}"; to join them, move the object types into it'), 409)
        for t in sorted(set(stored) | set(after)):
            if stored.get(t) == after.get(t):
                continue
            if t in after:
                conn.execute('INSERT INTO type_group_member(type_id, group_id) VALUES (?, ?) ON CONFLICT(type_id) DO UPDATE SET group_id = excluded.group_id', (t, after[t]))
            else:
                conn.execute('DELETE FROM type_group_member WHERE type_id = ?', (t,))
            log_line(conn, who or 'local', type_id(t), 'group_changed', before={'group': names.get(stored.get(t)), 'group_id': stored.get(t)},
                     after={'group': names.get(after.get(t)), 'group_id': after.get(t)})
        if renaming:
            conn.execute('UPDATE type_group SET name = ? WHERE id = ?', (new_name, target))
            log_line(conn, who or 'local', f'typegroup:{target}', 'group_renamed', before={'name': names[target]}, after={'name': new_name})
        conn.execute('DELETE FROM type_group WHERE id NOT IN (SELECT group_id FROM type_group_member)')   # a group with no type is gone
        body = _listing(conn, user)
    except BaseException:
        conn.execute('ROLLBACK')
        raise
    conn.execute('COMMIT')
    return body
