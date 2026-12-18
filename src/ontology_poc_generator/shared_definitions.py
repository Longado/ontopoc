"""Value types and shared properties as definitions of their own (card G7): written, edited, confirmed, deleted and read through /api/workspace/shared.

    POST /api/workspace/shared           {kind: value_type, english_name, name, description?, other_names?, base, unit?, rules?}
                                         {kind: shared_property, english_name, name, description?, other_names?, value_type, rules?}
    POST /api/workspace/shared/update    {id, version, ...the fields to change}
    POST /api/workspace/shared/confirm   {id, version}
    POST /api/workspace/shared/delete    {id, version}
    POST /api/workspace/shared/reach     {id, ...the fields an edit would change}: what saving it would do, nothing written
    GET  /api/workspace/shared           the definitions the reader may see, and the unit table
    GET  /api/workspace/shared/<id>      one (valuetype:<English name> or sharedprop:<English name>)

Each is a tracked definition (workspace_store.TRACKED): put forward by a builder at the page (a token never writes one: access.SIGNED_IN_POSTS), confirmed by
another (access.PERSON_ONLY_POSTS, D19 through write_confirmation). A shared property reads its value type (element_dep) and is confirmed only once its value type is.
A value type's rules are the single-column kinds of value_rules (not empty and number bounds); a shared property's rules may only narrow its value type's.

Who may confirm one, and read what an edit would reach: a builder whom no row rule or column limit holds back on any type that uses it and who may open every
such type (the evidence is the rule counts over all rows of every using column). Anyone else is refused in one sentence that names no type.

What an edit sends back (edit_kind): a value edit (base, unit, rules; a shared property's value type) puts the definition forward again and sends every confirmed
type that uses it back to needs another look, through its shared properties too, told once (object_types.one_telling); a wording edit (name, description, other
names) puts only the definition forward again, and a question that reads a using column refuses until it is confirmed (workspace_questions._shared_waiting).

Who sees one: a builder; a viewer only a confirmed one that a column they may see uses. To anyone else it is not there (404, the words of a missing one). The
types listed as using it are those the reader may open with the using column not kept from them; a type kept from them is not named or counted, except as a
number in the refusal to delete (its users must all be gone first). No count over rows is shown to a reader who may not confirm it.

One bit is given on purpose (the Leader's ruling on the review of 9d075e63): whether this builder could confirm it, which asks about every using type, those kept
from them included. A builder who could not reads can_confirm false with one neutral reason, the same words whatever keeps them out (a type kept from them, or a
row rule or column limit on one they see): cannot_confirm_text. Who else could confirm it and what holds it are shown only beside a button that works, and
counts are given type by type, so nothing else in the response differs by cause. The refusal to delete already gives as much (its count of the others)."""
from __future__ import annotations

from ontology_poc_generator import other_names, value_types
from ontology_poc_generator.lang import tr
from ontology_poc_generator.name_text import keeping
from ontology_poc_generator.object_types import (
    ENGLISH_NAME, MAX_DESCRIPTION, MAX_NAME, TYPE_NAME, TypeRefused, _content, _flag_readers, _rule_pass, _text, _visible, current_dataset,
    dataset_columns, element_row, held_note, type_id, write_confirmation, write_elements)
from ontology_poc_generator.row_rules import restriction
from ontology_poc_generator.type_access import can_access, hidden_columns
from ontology_poc_generator.value_rules import BOUNDED, EXAMPLES, RuleRefused, read_rules, says as rule_says
from ontology_poc_generator.value_types import SHARED_PREFIX, VALUE_TYPE_PREFIX, unit_symbol, unit_view, value_type_id
from ontology_poc_generator.workspace_store import SelfConfirmation, log_line, may_confirm

KINDS = {'value_type': VALUE_TYPE_PREFIX, 'shared_property': SHARED_PREFIX}
WORDING = ('name', 'description', 'other_names')
VALUE_FIELDS = {VALUE_TYPE_PREFIX: ('base', 'unit', 'rules'), SHARED_PREFIX: ('value_type', 'rules')}
FIELDS = {VALUE_TYPE_PREFIX: ('english_name', *WORDING, 'base', 'unit', 'rules'), SHARED_PREFIX: ('english_name', *WORDING, 'value_type', 'rules')}
RULE_KINDS = ('not_empty', *BOUNDED, 'between')   # single-column kinds only: conditional rules and date order stay on the type
MAX_DEFINITIONS = 500
_COLUMN = '\x00'   # the stand-in column a definition's rules are read on: no column of any dataset is called that


# --- reading and writing -------------------------------------------------------------------------------------------------------------------------------

class _Reading:
    """One read of the file (a deferred read transaction), or the caller's transaction."""
    def __init__(self, conn):
        self.conn = conn

    def __enter__(self):
        self.own = not self.conn.in_transaction
        if self.own:
            self.conn.execute('BEGIN')

    def __exit__(self, *exc):
        if self.own:
            self.conn.execute('COMMIT')


class _Writing:
    """A transaction that reads, then writes: the write lock from its first statement."""
    def __init__(self, conn):
        self.conn = conn

    def __enter__(self):
        self.conn.execute('BEGIN IMMEDIATE')

    def __exit__(self, kind, exc, trace):
        self.conn.execute('ROLLBACK' if kind else 'COMMIT')


def _builder(user: dict | None) -> bool:
    return user is None or user.get('role') in ('builder', 'admin')


def _prefix(element_id: str) -> str:
    return VALUE_TYPE_PREFIX if element_id.startswith(VALUE_TYPE_PREFIX) else SHARED_PREFIX


def _missing() -> TypeRefused:
    return TypeRefused(tr('没有这个共享定义', 'There is no such shared definition'), 404)


def _row(conn, user: dict | None, given) -> dict:
    """The row of a shared definition this person may see; any other answers as a missing one."""
    row = element_row(conn, given) if isinstance(given, str) and given.startswith((VALUE_TYPE_PREFIX, SHARED_PREFIX)) else None
    if row is None or not row['content_json'] or not visible(conn, row, user):
        raise _missing()
    return row


def _version(row: dict, payload: dict) -> None:
    version = payload.get('version')
    if isinstance(version, bool) or not isinstance(version, int):
        raise TypeRefused(tr('要写你看到的版本（version）', 'Give the version you read (version)'))
    if version != row['version']:
        raise TypeRefused(tr('它在你看过之后被改了，请刷新后重新看一遍', 'It was changed after you looked at it. Refresh and look again'), 409)


# --- the definition as written ---------------------------------------------------------------------------------------------------------------------------

def _rules(given, base: str, name: str) -> list[dict]:
    """A definition's rules as kept: [{check, ...}] of the single-column kinds, read by value_rules on a stand-in column of the base type."""
    if given is None:
        return []
    if not isinstance(given, list) or not all(isinstance(r, dict) for r in given):
        raise TypeRefused(tr('规则要写成列表：[{check, ...}]', 'Rules must be a list: [{check, ...}]'))
    for r in given:
        if r.get('check') not in RULE_KINDS or set(r) - {'check', 'value', 'low', 'high'}:
            raise TypeRefused(tr(f'共享定义的规则只能是 {", ".join(RULE_KINDS)}，只写 check 和它的数', f'A shared definition takes only the rules {", ".join(RULE_KINDS)}, with check and its numbers'))
    try:
        kept = read_rules([{**r, 'column': _COLUMN} for r in given], [{'column': _COLUMN, 'name': name, 'type': base, 'enum': False}], lambda c: False)
    except RuleRefused as exc:
        raise TypeRefused(str(exc).replace(_COLUMN, name)) from None
    return [{k: v for k, v in r.items() if k != 'column'} for r in kept]


def _interval(rules: list[dict]) -> tuple[tuple | None, tuple | None]:
    """((lowest value, included), (highest value, included)) the rules leave a number, each None when nothing bounds that side."""
    low = high = None
    for r in rules:
        sides = {'gt': [('low', r.get('value'), False)], 'ge': [('low', r.get('value'), True)], 'lt': [('high', r.get('value'), False)],
                 'le': [('high', r.get('value'), True)], 'between': [('low', r.get('low'), True), ('high', r.get('high'), True)]}.get(r['check'], [])
        for side, value, included in sides:
            if side == 'low' and (low is None or value > low[0] or (value == low[0] and not included)):
                low = (value, included)
            if side == 'high' and (high is None or value < high[0] or (value == high[0] and not included)):
                high = (value, included)
    return low, high


def _widens(rules: list[dict], under: list[dict]) -> list[dict]:
    """The rules of a shared property that let a number through its value type's bounds would not: each must lie within them."""
    low, high = _interval(under)
    out = []
    for r in rules:
        mine_low, mine_high = _interval([r])
        if low and mine_low and (mine_low[0] < low[0] or (mine_low[0] == low[0] and mine_low[1] and not low[1])):
            out.append(r)
        elif high and mine_high and (mine_high[0] > high[0] or (mine_high[0] == high[0] and mine_high[1] and not high[1])):
            out.append(r)
    return out


def _narrowing(conn, content: dict) -> list[str]:
    """Why a shared property's rules are not within its value type's now, rule by rule; nothing when they are (or it has none)."""
    under = value_types.chain(conn, value_type_id(content['value_type']))
    if not under:
        return [tr(f'没有值类型 {content["value_type"]}', f'There is no value type {content["value_type"]}')]
    wide = _widens(content.get('rules') or [], under[0][1]['content'].get('rules') or [])
    return [tr(f'规则{rule_says({"column": content["name"], **r})}超出了值类型 {content["value_type"]} 的范围：共享属性的规则只能收窄',
               f'The rule {rule_says({"column": content["name"], **r})} goes outside the bounds of the value type {content["value_type"]}: a shared property only narrows them') for r in wide]


def _check(conn, payload: dict, prefix: str, old: dict | None = None) -> dict:
    """The definition as written, checked; what an edit already holds (its old name and description) is not refused again by a newer rule."""
    with keeping(old):
        return _check_body(conn, payload, prefix, old)


def _check_body(conn, payload: dict, prefix: str, old: dict | None = None) -> dict:
    """The definition as written (an edit: what it does not say is kept), checked. Unknown fields are refused."""
    allowed = {*FIELDS[prefix], 'kind', 'who', *(('id', 'version') if old is not None else ())}
    extra = sorted(set(payload) - allowed)
    if extra:
        raise TypeRefused(tr(f'没有这些字段：{"、".join(extra)}', f'No such field: {", ".join(extra)}'))
    if old is not None and 'english_name' in payload and payload['english_name'] != old['english_name']:
        raise TypeRefused(tr('英文名不能改', 'The English name cannot be changed'))
    given = {**(old or {}), **{k: payload[k] for k in FIELDS[prefix] if k in payload}}
    english = given.get('english_name')
    if not isinstance(english, str) or not ENGLISH_NAME.fullmatch(english):
        raise TypeRefused(tr('英文名只能用字母、数字和下划线，字母开头，最多 40 个字符', 'The English name may use only letters, digits and underscores, must start with a letter, and is at most 40 characters'))
    name = _text(given.get('name'), tr('名称', 'The name'), MAX_NAME, field='name')
    description = _text(given.get('description') or '', tr('说明', 'The description'), MAX_DESCRIPTION, required=False, prose=True, field='description')
    also = other_names.clean(given.get('other_names'), tr(f'“{name}”', f'"{name}"'), 'other_names')
    content = other_names.put({'name': name, 'english_name': english, 'description': description}, also)
    if prefix == VALUE_TYPE_PREFIX:
        base = given.get('base')
        if base not in TYPE_NAME:
            raise TypeRefused(tr(f'基础类型要是 {", ".join(TYPE_NAME)} 之一', f'The base type must be one of {", ".join(TYPE_NAME)}'))
        content['base'] = base
        if given.get('unit') not in (None, ''):
            symbol = unit_symbol(given['unit'])
            if symbol is None:
                near = value_types.nearest(str(given['unit']))
                raise TypeRefused(tr(f'单位“{given["unit"]}”不在单位表里' + (f'，最接近的是 {"、".join(f"“{s}”" for s in near)}' if near else ''),
                                     f'The unit "{given["unit"]}" is not in the unit table' + (f'; the nearest are {", ".join(chr(34) + s + chr(34) for s in near)}' if near else '')))
            content['unit'] = symbol
        rules = _rules(given.get('rules'), base, name)
    else:
        under = given.get('value_type')
        held = value_types.chain(conn, value_type_id(under)) if isinstance(under, str) and ENGLISH_NAME.fullmatch(under) else []
        if not held:
            raise TypeRefused(tr(f'没有值类型 {under}', f'There is no value type {under}'))
        content['value_type'] = under
        rules = _rules(given.get('rules'), held[0][1]['content']['base'], name)
    if rules:
        content['rules'] = rules
    if prefix == SHARED_PREFIX:
        wide = _narrowing(conn, content)
        if wide:
            raise TypeRefused(tr('；', '; ').join(wide))
    return content


def edit_kind(prefix: str, old: dict, new: dict) -> str | None:
    """'value' when an edit changes what values are allowed (its reset list), 'wording' when only its words, None when nothing."""
    if any(old.get(k) != new.get(k) for k in VALUE_FIELDS[prefix]):
        return 'value'
    return 'wording' if old != new else None


def _what_changed(prefix: str, old: dict, new: dict) -> str:
    words = {'base': tr('基础类型', 'its base type'), 'unit': tr('单位', 'its unit'), 'rules': tr('规则', 'its rules'), 'value_type': tr('值类型', 'its value type')}
    return tr('、', ', ').join(words[k] for k in VALUE_FIELDS[prefix] if old.get(k) != new.get(k))


def _reads(prefix: str, content: dict) -> list[str]:
    return [value_type_id(content['value_type'])] if prefix == SHARED_PREFIX else []


# --- who may see it, and who may judge it --------------------------------------------------------------------------------------------------------------

def _uses(conn, element_id: str) -> list[dict]:
    """Every column that uses it, directly or (a value type) through a shared property: {type, column, via}, in type and column order."""
    out = []
    readers = [r for (r,) in conn.execute('SELECT element_id FROM element_dep WHERE depends_on = ? ORDER BY element_id', (element_id,))]
    for reader in readers:
        via = reader if reader.startswith(SHARED_PREFIX) else None
        for t in ([reader] if reader.startswith('objtype:') else [r for (r,) in conn.execute("SELECT element_id FROM element_dep WHERE depends_on = ? AND element_id LIKE 'objtype:%' ORDER BY element_id", (reader,))] if via else []):
            row = element_row(conn, t)
            if row is None or not row['content_json']:
                continue
            for p in _content(row)['properties']:
                if value_types.use_of(p) == (via or element_id):
                    out.append({'type': t[len('objtype:'):], 'column': p['column'], 'via': via, 'row': row, 'property': p})
    return sorted(out, key=lambda u: (u['type'], u['column']))


def _shown_uses(conn, user: dict | None, uses: list[dict]) -> list[dict]:
    """The uses this person may see: a type they may open, a column not kept from them."""
    return [u for u in uses if _visible(conn, u['row'], user) and u['column'] not in hidden_columns(conn, u['row']['element_id'], user)]


def visible(conn, row: dict, user: dict | None) -> bool:
    """A builder sees every shared definition; a viewer a confirmed one that a column they may see uses."""
    if _builder(user):
        return True
    return row['state'] == 'confirmed' and bool(_shown_uses(conn, user, _uses(conn, row['element_id'])))


def _clear_on(conn, user: dict | None, types) -> bool:
    """Whether this person is a builder who may open each of these types (English names) and whom no row rule or column limit holds back on any of them."""
    return _builder(user) and all(can_access(conn, type_id(t), user) and restriction(conn, type_id(t), user) is None and not hidden_columns(conn, type_id(t), user) for t in types)


def may_judge(conn, row: dict, user: dict | None) -> bool:
    """Whether this person may confirm it: clear on every type that uses it (the evidence is every using column over all its rows). Said only when they try."""
    return _clear_on(conn, user, value_types.using_types(conn, row['element_id']))


def _seen_types(conn, user: dict | None, uses: list[dict]) -> list[str]:
    return list(dict.fromkeys(u['type'] for u in _shown_uses(conn, user, uses)))


def _clear_uses(conn, user: dict | None, shown: list[dict]) -> list[dict]:
    """The uses whose rows a count may quote to this person: on a type they may see and are clear on (no row rule, no column limit). Decided type by type, so
    whether one type is counted depends on that type alone: never on another using type, kept from them or limited for them."""
    clear = {t: _clear_on(conn, user, [t]) for t in dict.fromkeys(u['type'] for u in shown)}
    return [u for u in shown if clear[u['type']]]


def confirmer_names(conn, row: dict, user: dict | None, uses: list[dict] | None = None) -> list[str]:
    """The builders who could confirm it as far as this reader can tell: clear on the using types the reader may see, and not barred by two-person confirmation."""
    types = _seen_types(conn, user, _uses(conn, row['element_id']) if uses is None else uses)
    return [name for person, name, role in conn.execute("SELECT id, display_name, role FROM user WHERE disabled = 0 AND role IN ('builder', 'admin') ORDER BY display_name")
            if _clear_on(conn, {'id': person, 'role': role}, types) and may_confirm(conn, row, person)]


def cannot_confirm_text() -> str:
    """The one reason a builder reads for not being able to confirm it, the same whatever keeps them out: a type kept from them, or a row rule or column limit
    on one they may see."""
    return tr('要由能打开每一个用到它的类型的人来确认。', 'Needs someone who can open every type that uses it.')


def _not_yours() -> TypeRefused:
    return TypeRefused(cannot_confirm_text(), 403)


# --- what a person reads ---------------------------------------------------------------------------------------------------------------------------------

def _said_rules(content: dict) -> list[dict]:
    return [{**r, 'says': rule_says({'column': content['name'], **r})} for r in content.get('rules') or []]


def _counts(conn, uses: list[dict], override: dict | None = None) -> list[dict]:
    """Per using type, its effective rules from shared definitions counted over all its rows (with `override`, {element id: content}: as an edit would make them)."""
    out = []
    for t in dict.fromkeys(u['type'] for u in uses):
        row = next(u['row'] for u in uses if u['type'] == t)
        content = _content(row)
        rules = value_types.inherited_rules(conn, content, override)
        dataset = current_dataset(conn, content['dataset'])
        cols = dataset_columns(conn, dataset['id']) if dataset else {}
        if not rules or dataset is None or any(c not in cols for c in [*content['key'], *(r['column'] for r in rules)]):
            out.append({'type': t, 'rows_checked': None, 'rules': [{'column': r['column'], 'from': r['from'], 'check': r['check'], 'broken': None} for r in rules]})
            continue
        found = _rule_pass(conn, content, dataset, rules, EXAMPLES)
        names = {p['column']: p['name'] for p in content['properties']}
        out.append({'type': t, 'rows_checked': found['rows_checked'],
                    'rules': [{'column': r['column'], 'from': r['from'], 'check': r['check'], 'says': rule_says(r, names), 'broken': f['broken']} for r, f in zip(rules, found['rules'])]})
    return out


def view(conn, user: dict | None, row: dict, counted: bool = False) -> dict:
    """One definition as this person reads it. `counted`: with the rule counts of each using type a builder may see and is clear on (_clear_uses)."""
    content, element_id = _content(row), row['element_id']
    prefix = _prefix(element_id)
    uses = _uses(conn, element_id)
    shown = _shown_uses(conn, user, uses)
    body = {'id': element_id, 'kind': 'value_type' if prefix == VALUE_TYPE_PREFIX else 'shared_property', 'english_name': content['english_name'], 'name': content['name'],
            'description': content['description'], **({'other_names': other_names.of(content)} if other_names.of(content) else {}),
            'state': row['state'], 'version': row['version'], 'proposed_by': row['proposed_by'], 'rules': _said_rules(content)}
    if prefix == VALUE_TYPE_PREFIX:
        body.update(base=content['base'], unit=unit_view(content.get('unit')))
    else:
        under = value_types.chain(conn, value_type_id(content['value_type']))
        body.update(value_type=content['value_type'], base=under[0][1]['content']['base'] if under else None, unit=unit_view(under[0][1]['content'].get('unit')) if under else None)
    body['used_by'] = [{'type': u['type'], 'name': _content(u['row'])['name'], 'column': u['column'], 'property': u['property']['name'], 'via': u['via'], 'state': u['row']['state']}
                       for u in shown]
    if row['state'] == 'needs_look':
        body['reason'] = row['reason']
    if row['state'] != 'confirmed' and _builder(user):
        waits = value_types.waiting_uses(conn, {'properties': [{'value_type': content['value_type']}]}) if prefix == SHARED_PREFIX else []
        full = may_judge(conn, row, user)   # every using type, those kept from this reader included: the one bit the module docstring says is given
        body.update(can_confirm=bool(full and (user is None or may_confirm(conn, row, user.get('id'))) and not waits), waiting_for=waits,
                    **({} if full else {'cannot_confirm': cannot_confirm_text()}))
        if full:   # who else could, and what holds it: only beside a button that works, so the shape is the same whatever keeps a reader out
            others = confirmer_names(conn, row, user, uses)
            body.update(who_can_confirm=others, held=held_note(conn, row, others))
    clear = _clear_uses(conn, user, shown) if counted and _builder(user) else []
    if clear:
        body['counts'] = _counts(conn, clear)
    return body


def listing(conn, user: dict | None) -> dict:
    """GET /api/workspace/shared: the definitions this person may see, in id order, and the unit table."""
    with _Reading(conn):
        rows = [element_row(conn, e) for (e,) in conn.execute('SELECT element_id FROM element_state WHERE substr(element_id, 1, ?) = ? OR substr(element_id, 1, ?) = ? ORDER BY element_id',
                                                               (len(VALUE_TYPE_PREFIX), VALUE_TYPE_PREFIX, len(SHARED_PREFIX), SHARED_PREFIX)).fetchall()]
        return {'definitions': [view(conn, user, r) for r in rows if r['content_json'] and visible(conn, r, user)],
                'units': [unit_view(u['symbol']) for u in value_types.UNITS]}


def read(conn, user: dict | None, given) -> dict:
    """GET /api/workspace/shared/<id>."""
    with _Reading(conn):
        return view(conn, user, _row(conn, user, given), counted=True)


# --- writing -----------------------------------------------------------------------------------------------------------------------------------------------

def propose(conn, user: dict | None, payload: dict, who: str | None) -> dict:
    """POST /api/workspace/shared: put forward by `who`, waiting for another builder to confirm it."""
    if not _builder(user):
        raise TypeRefused(tr('写共享定义要搭建者', 'Writing a shared definition needs a builder'), 403)
    prefix = KINDS.get(payload.get('kind'))
    if prefix is None:
        raise TypeRefused(tr('kind 要写 value_type 或 shared_property', 'kind must be value_type or shared_property'))
    with _Writing(conn):
        content = _check(conn, payload, prefix)
        element_id = prefix + content['english_name']
        for (other, text) in conn.execute('SELECT element_id, content_json FROM element_state WHERE substr(element_id, 1, ?) = ?', (len(prefix), prefix)).fetchall():
            if other.casefold() == element_id.casefold() or (text and _content({'content_json': text})['name'].casefold() == content['name'].casefold()):
                raise TypeRefused(tr(f'已经有叫“{content["english_name"] if other.casefold() == element_id.casefold() else content["name"]}”的了', f'There is already one called "{content["english_name"] if other.casefold() == element_id.casefold() else content["name"]}"'), 409)
        if conn.execute('SELECT COUNT(*) FROM element_state WHERE element_id LIKE ? OR element_id LIKE ?', (VALUE_TYPE_PREFIX + '%', SHARED_PREFIX + '%')).fetchone()[0] >= MAX_DEFINITIONS:
            raise TypeRefused(tr(f'一个工作区最多 {MAX_DEFINITIONS} 个共享定义', f'A workspace holds at most {MAX_DEFINITIONS} shared definitions'), 409)
        write_elements(conn, [(element_id, 'checked', None, who, content, None, who)], {element_id: _reads(prefix, content)})
        return view(conn, user, element_row(conn, element_id))


def update(conn, user: dict | None, payload: dict, who: str | None) -> dict:
    """POST /api/workspace/shared/update {id, version, ...}: any change puts it forward again as `who`'s. A value edit also sends back every confirmed type that uses it
    (and the shared properties over a value type, and their types), in the same write; a wording edit nothing else. The same content changes nothing."""
    if not _builder(user):
        raise TypeRefused(tr('改共享定义要搭建者', 'Editing a shared definition needs a builder'), 403)
    with _Writing(conn):
        row = _row(conn, user, payload.get('id'))
        _version(row, payload)
        prefix, old = _prefix(row['element_id']), _content(row)
        new = _check(conn, payload, prefix, old)
        kind = edit_kind(prefix, old, new)
        if kind is None:
            return {**view(conn, user, row), 'edit': None}
        element_id = row['element_id']
        reason = tr(f'{value_types.label(element_id)}改了{_what_changed(prefix, old, new)}，要重新确认', f'{value_types.label(element_id)[:1].upper()}{value_types.label(element_id)[1:]} changed ({_what_changed(prefix, old, new)}) and needs confirming again')
        write_elements(conn, [(element_id, 'checked', None, who, new, None, who)], {element_id: _reads(prefix, new)}, {element_id: row['version']},
                       (lambda c: _flag_readers(c, element_id, reason, [])) if kind == 'value' else None)
        return {**view(conn, user, element_row(conn, element_id)), 'edit': kind}


def confirm(conn, user: dict | None, payload: dict, who: str | None) -> dict:
    """POST /api/workspace/shared/confirm {id, version}: confirmed by `who`, unless they may not judge it (403, naming no type), wrote or changed it since it was
    last confirmed (403), it moved since they read it (409), or (a shared property) its value type is not confirmed or its rules no longer narrow it (409)."""
    if not _builder(user):
        raise TypeRefused(tr('确认共享定义要搭建者', 'Confirming a shared definition needs a builder'), 403)
    with _Writing(conn):
        row = _row(conn, user, payload.get('id'))
        if not may_judge(conn, row, user):
            raise _not_yours()
        _version(row, payload)
        if row['state'] == 'confirmed':
            raise TypeRefused(tr('已经确认过了', 'Already confirmed'), 409)
        content = _content(row)
        if row['element_id'].startswith(SHARED_PREFIX):
            waits = value_types.waiting_uses(conn, {'properties': [{'value_type': content['value_type']}]})
            if waits:
                raise TypeRefused(tr(f'它的值类型 {content["value_type"]} 还没有确认，要先确认', f'Its value type {content["value_type"]} is not confirmed yet. Confirm that first'), 409)
            wide = _narrowing(conn, content)
            if wide:
                raise TypeRefused(tr('；', '; ').join(wide), 409)
        try:
            write_confirmation(conn, row['element_id'], content, None, who, None, {}, version=row['version'])
        except SelfConfirmation as exc:
            raise TypeRefused(str(exc), 403) from None
        return view(conn, user, element_row(conn, row['element_id']))


def delete(conn, user: dict | None, payload: dict, who: str | None) -> dict:
    """POST /api/workspace/shared/delete {id, version}: refused (409) while anything uses it, naming the shared properties and the types this person may see and
    counting the rest only as "and N others"."""
    if not _builder(user):
        raise TypeRefused(tr('删共享定义要搭建者', 'Deleting a shared definition needs a builder'), 403)
    with _Writing(conn):
        row = _row(conn, user, payload.get('id'))
        _version(row, payload)
        element_id = row['element_id']
        readers = [r for (r,) in conn.execute('SELECT element_id FROM element_dep WHERE depends_on = ? ORDER BY element_id', (element_id,))]
        if readers:
            props = [r[len(SHARED_PREFIX):] for r in readers if r.startswith(SHARED_PREFIX)]
            types = [r for r in readers if r.startswith('objtype:')]
            direct = [u for u in _shown_uses(conn, user, _uses(conn, element_id)) if u['via'] is None]   # a type named only where its using column is not kept from them
            shown = list(dict.fromkeys(_content(u['row'])['name'] for u in direct))
            rest = len(types) - len(shown)
            named = [*props, *shown]
            more = tr(f'，还有另外 {rest} 个', f', and {rest} other{"s" if rest > 1 else ""}') if rest else ''
            raise TypeRefused(tr(f'还有定义在用它，不能删：{"、".join(named)}{more}。先让它们不再用它', f'Definitions still use it, so it cannot be deleted: {", ".join(named)}{more}. Make them stop using it first'), 409)
        conn.execute('DELETE FROM element_dep WHERE element_id = ?', (element_id,))
        conn.execute('DELETE FROM element_state WHERE element_id = ?', (element_id,))
        log_line(conn, who or tr('未署名', 'unsigned'), element_id, 'deleted', before={'state': row['state'], 'name': _content(row)['name']})
        return {'id': element_id, 'deleted': True}


def reach(conn, user: dict | None, payload: dict) -> dict:
    """POST /api/workspace/shared/reach {id, ...the fields an edit would change}: what saving it would do, nothing written. {'edit': value, wording or none, 'used_by',
    'confirmed' (using types confirmed now), 'would_go_back' (those a value edit sends back), 'counts' (a value edit: each using type's inherited rules counted as they
    would be)}. Any builder: the uses are those they may see, and a count is given for each type they are clear on (_clear_uses), so nothing in it depends
    on a type kept from them or on why they could not confirm it."""
    with _Reading(conn):
        row = _row(conn, user, payload.get('id'))
        uses = _shown_uses(conn, user, _uses(conn, row['element_id']))   # a type kept from this reader is not named or counted
        prefix, old = _prefix(row['element_id']), _content(row)
        new = _check(conn, {k: v for k, v in payload.items() if k != 'version'}, prefix, old)
        kind = edit_kind(prefix, old, new)
        confirmed = sorted({u['type'] for u in uses if u['row']['state'] == 'confirmed'})
        return {'edit': kind or 'none', 'used_by': [{'type': u['type'], 'column': u['column'], 'via': u['via'], 'state': u['row']['state']} for u in uses],
                'confirmed': len(confirmed), 'would_go_back': len(confirmed) if kind == 'value' else 0,
                'counts': _counts(conn, _clear_uses(conn, user, uses), {row['element_id']: new}) if kind == 'value' else []}

