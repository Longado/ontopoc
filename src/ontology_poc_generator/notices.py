"""Notices: who an action tells when one of its changes is approved, and each person's list of what they were told.

An action names up to five recipients, each one of:
- {'kind': 'people', 'user_ids': [...]}: these people;
- {'kind': 'attr', 'column': <a property of the action's type>, 'user_attr': <a person's attribute>}: the people whose attribute equals that column of the row;
- {'kind': 'via', 'relation': <a relation with the action's type at one end>, 'column': <a property of the other end>, 'user_attr': ...}: the people whose attribute
  equals that column of the object the row points to through the relation.

The list is not part of what is confirmed (it changes who hears, not what is written): a builder who may see the action and every type it names sets it, and the
change goes to the action's log. When a change is approved, each person found is told unless they approved it themselves, are disabled, or may not read the row (the
type, a column the action reads kept from them, a row rule): a notice quotes the row. Nobody is told twice of one change.

When new data (or an edit) sends a confirmed definition back to needs another look, the people who can confirm what moved and the person who confirmed it last are
told which definition and why (tell_moved). Such a notice has no record: it names the definition instead, and is shown only while the person may still see it.

When a requirement document gets a new version, everything citing it goes back (D24), and each person who may confirm a sent-back rule item, or confirmed it
last, gets one packet: the part of the change walk (change_walk) on those items, the ones whose clause changed first (packets), told as one notice that names
the document (deliver_packets).
"""
from __future__ import annotations

import json

from ontology_poc_generator import model_text
from ontology_poc_generator.lang import current, speaking, tr
from ontology_poc_generator.accounts import MAX_ATTR_NAME, list_users
from ontology_poc_generator.object_types import (ACTION_PREFIX, CAUSE_WORDS, DERIVED_PREFIX, ENUM_PREFIX, PIPELINE_PREFIX, RELATION_PREFIX, TYPE_PREFIX, VIEW_PREFIX,
                                                 TypeRefused, _content, _label, _state_view, _visible, confirmer_people, element_row, limited_on, type_id, whole_type_row)
from ontology_poc_generator.row_rules import keeps, restriction
from ontology_poc_generator.type_access import hidden_columns, reads_hidden
from ontology_poc_generator.workspace_store import _canonical, current_dataset, dataset_records, log_line, now_text

MAX_RECIPIENTS = 5
LISTED = 100
NOTICE_SEPARATOR = '\x1f'


def recipients_of(conn, action_element_id: str) -> list[dict]:
    row = conn.execute('SELECT spec_json FROM action_notify WHERE action_id = ?', (action_element_id,)).fetchone()
    return json.loads(row[0]) if row else []


def _relation(conn, name) -> dict | None:
    row = element_row(conn, f'relation:{name}') if isinstance(name, str) else None
    return _content(row) if row else None


def _other_end(relation: dict, english: str) -> tuple[str, str, str] | None:
    """(this end's column, the other type, the other end's column) when the relation has the action's type at one end and another type at the other."""
    for here, there in (('from', 'to'), ('to', 'from')):
        if relation[here] == english and relation[there] != english:
            return relation[f'{here}_column'], relation[there], relation[f'{there}_column']
    return None


def lines(conn, recipients: list[dict], type_name: str) -> list[str]:
    """Each recipient in words, for the action page and the log."""
    names = {u['id']: u['display_name'] for u in list_users(conn)}
    out = []
    for r in recipients:
        if r['kind'] == 'people':
            out.append(tr('、', ', ').join(names.get(i, f'#{i}') for i in r['user_ids']))
        elif r['kind'] == 'attr':
            out.append(tr(f'{r["column"]} = 自己的{r["user_attr"]} 的人', f'people whose {r["user_attr"]} equals {r["column"]}'))
        else:
            relation = _relation(conn, r['relation']) or {}
            other = element_row(conn, type_id(relation.get('to') if relation.get('from') == type_name else relation.get('from', '')))
            out.append(tr(f'经关系“{relation.get("name", r["relation"])}”，{_content(other)["name"] if other else "另一端"}的 {r["column"]} = 自己的{r["user_attr"]} 的人', f'through the relation "{relation.get("name", r["relation"])}", people whose {r["user_attr"]} equals {r["column"]} of {_content(other)["name"] if other else "the other end"}'))
    return out


def set_notify(conn, payload: dict, who: str | None, user: dict | None) -> dict:
    """{action, recipients}: replace who the action tells. Returns {'recipients', 'lines'}."""
    from ontology_poc_generator.object_actions import _action_row, action_id   # object_actions tells people through this module
    row = _action_row(conn, payload.get('action'), user)
    content = _content(row)
    t = _content(whole_type_row(conn, content['type'], user))   # a type with a column kept from them: not theirs to name people on
    recipients = payload.get('recipients')
    if not isinstance(recipients, list) or len(recipients) > MAX_RECIPIENTS or not all(isinstance(r, dict) for r in recipients):
        raise TypeRefused(tr(f'通知对象要写成列表，最多 {MAX_RECIPIENTS} 项', f'Who to notify must be a list of at most {MAX_RECIPIENTS}'))
    properties = {p['column'] for p in t['properties']}
    known = {u['id'] for u in list_users(conn) if not u['disabled']}
    clean = []
    for r in recipients:
        kind = r.get('kind')
        attr = r.get('user_attr').strip() if isinstance(r.get('user_attr'), str) else ''
        if kind == 'people':
            ids = r.get('user_ids')
            if not isinstance(ids, list) or not ids or not all(isinstance(i, int) and not isinstance(i, bool) for i in ids) or set(ids) - known:
                raise TypeRefused(tr('点名要选至少一个在用的账号', 'Naming people needs at least one active account'))
            clean.append({'kind': 'people', 'user_ids': sorted(set(ids))})
            continue
        if kind not in ('attr', 'via'):
            raise TypeRefused(tr('通知对象只能是点名的人、按人的属性，或经一个关系按人的属性', 'Who to notify can only be named people, a person attribute, or a person attribute through a relation'))
        if not attr or len(attr) > MAX_ATTR_NAME or not attr.isprintable():
            raise TypeRefused(tr(f'人的属性名要写 1 到 {MAX_ATTR_NAME} 个字，不能换行', f'A person attribute name must be 1 to {MAX_ATTR_NAME} characters, on one line'))
        if kind == 'attr':
            if r.get('column') not in properties:
                raise TypeRefused(tr(f'“{r.get("column")}”不是“{t["name"]}”的属性', f'"{r.get("column")}" is not a property of "{t["name"]}"'))
            clean.append({'kind': 'attr', 'column': r['column'], 'user_attr': attr})
            continue
        relation = _relation(conn, r.get('relation'))
        if relation and relation['from'] == relation['to']:
            raise TypeRefused(tr(f'关系“{relation["name"]}”两端都是“{t["name"]}”，分不清从哪一端找人，这一版还不能用', f'Both ends of the relation "{relation["name"]}" are "{t["name"]}", so it is unclear which end to find people from; this version cannot use it'))
        ends = _other_end(relation, content['type']) if relation else None
        if ends is None:
            raise TypeRefused(tr(f'没有一端是“{t["name"]}”的关系“{r.get("relation")}”', f'There is no relation "{r.get("relation")}" with an end at "{t["name"]}"'), 400)
        other = _content(whole_type_row(conn, ends[1], user))
        if r.get('column') not in {p['column'] for p in other['properties']}:
            raise TypeRefused(tr(f'“{r.get("column")}”不是“{other["name"]}”的属性', f'"{r.get("column")}" is not a property of "{other["name"]}"'))
        clean.append({'kind': 'via', 'relation': r['relation'], 'column': r['column'], 'user_attr': attr})
    before = recipients_of(conn, row['element_id'])
    if clean != before:
        conn.execute('BEGIN IMMEDIATE')
        try:
            conn.execute('DELETE FROM action_notify WHERE action_id = ?', (row['element_id'],))
            if clean:
                conn.execute('INSERT INTO action_notify(action_id, spec_json) VALUES (?, ?)', (row['element_id'], json.dumps(clean, ensure_ascii=False)))
            said = lines(conn, clean, content['type'])
            log_line(conn, who or tr('未署名', 'unsigned'), row['element_id'], 'notify_changed', before={'lines': lines(conn, before, content['type'])},
                     after={'lines': said, 'summary': tr('批准后通知：' + (tr('；', '; ').join(said) or '不通知任何人'), 'Notify after approval: ' + ('; '.join(said) or 'nobody'))})
            conn.execute('COMMIT')
        except BaseException:
            conn.execute('ROLLBACK')
            raise
    return {'recipients': clean, 'lines': lines(conn, clean, content['type'])}


def _matching(people: list[dict], attr: str, value) -> list[dict]:
    wanted = _canonical(value)
    return [p for p in people if wanted not in (None, '') and _canonical((p.get('attrs') or {}).get(attr)) == wanted]


def kept_in_both(text) -> str:
    """The text of a notice to keep: written in each language the page speaks, joined by a unit separator, so each reader gets it in theirs. A plain string is kept as it is."""
    if isinstance(text, str):
        return text
    said = {}
    for code in ('zh', 'en'):
        with speaking(code):
            said[code] = text()
    return said['zh'] if said['zh'] == said['en'] else said['zh'] + NOTICE_SEPARATOR + said['en']


def in_language(text: str) -> str:
    """One of the two texts a notice keeps: the one in this reader's language."""
    zh, _, en = text.partition(NOTICE_SEPARATOR)
    return en if en and current() == 'en' else zh


def deliver(conn, action_row: dict, record_id: int, row: dict, text, approver: dict | None) -> int:
    """Tell the people the action names that this change (to `row`, as it is after the change) was approved. Runs inside the approval's write. Returns how many."""
    text = kept_in_both(text)
    recipients = recipients_of(conn, action_row['element_id'])
    if not recipients:
        return 0
    content = _content(action_row)
    people = [p for p in list_users(conn) if not p['disabled']]
    found: dict[int, dict] = {}
    for r in recipients:
        try:   # a recipient that no longer fits (a relation edited or gone) is skipped: telling people never stops the change itself
            if r['kind'] == 'people':
                found.update({p['id']: p for p in people if p['id'] in r['user_ids']})
            elif r['kind'] == 'attr':   # matched on that column: someone kept from it is not found through it
                found.update({p['id']: p for p in _matching(people, r['user_attr'], row.get(r['column']))
                              if r['column'] not in hidden_columns(conn, type_id(content['type']), p)})
            else:
                relation = _relation(conn, r['relation'])
                ends = _other_end(relation, content['type']) if relation else None
                other = element_row(conn, type_id(ends[1])) if ends else None
                dataset = current_dataset(conn, _content(other)['dataset']) if other else None
                if dataset is None:
                    continue
                link = _canonical(row.get(ends[0]))
                for there in (rec for rec in dataset_records(conn, dataset) if link not in (None, '') and _canonical(rec.get(ends[2])) == link):   # every object it points to
                    for p in _matching(people, r['user_attr'], there.get(r['column'])):
                        limit = restriction(conn, other['element_id'], p)   # found through the other type: only by a row and a column of it they may read
                        if _visible(conn, other, p) and r['column'] not in hidden_columns(conn, other['element_id'], p) and (limit is None or keeps(there, limit)):
                            found[p['id']] = p
        except (KeyError, TypeError, AttributeError):
            continue
    type_row = element_row(conn, type_id(content['type']))
    told = 0
    for person in found.values():
        if approver is not None and person['id'] == approver.get('id'):
            continue
        limit = restriction(conn, type_row['element_id'], person)
        if not _visible(conn, type_row, person) or reads_hidden(conn, action_row['element_id'], person, content) or (limit is not None and not keeps(row, limit)):
            continue
        if model_text.ENABLED:   # tests only: a notice is read by the person later (model_text.py)
            model_text.check('record', 'notice/approved', {'text': text})
        conn.execute('INSERT INTO notice(user_id, at, action_name, record_id, text) VALUES (?, ?, ?, ?, ?)', (person['id'], now_text(), content['name'], record_id, text))
        told += 1
    return told


def _still_readable(conn, record_id: int | None, user: dict, cache: dict | None = None) -> bool:
    """Whether this person may still read what a notice quotes: the action (its columns not kept from them), its type, and the object's row as it is now (a row rule
    added since keeps it from them: not shown). A notice whose record or action is gone is not shown either."""
    cache = {} if cache is None else cache
    rec = conn.execute('SELECT action_id, type_id, dataset, key_json FROM action_record WHERE id = ?', (record_id,)).fetchone() if record_id is not None else None
    action, type_row = (element_row(conn, rec[0]), element_row(conn, rec[1])) if rec else (None, None)
    if action is None or type_row is None or not _visible(conn, type_row, user) or reads_hidden(conn, rec[0], user, _content(action)):
        return False
    if type_row['element_id'] not in cache:   # once per type in one listing: the limit and the rows it keeps, by key
        limit = restriction(conn, type_row['element_id'], user)
        dataset = current_dataset(conn, rec[2]) if limit is not None else None
        key = _content(type_row)['key']
        kept = {tuple(_canonical(r.get(c)) for c in key) for r in dataset_records(conn, dataset) if keeps(r, limit)} if dataset else set()
        cache[type_row['element_id']] = (limit, key, kept)
    limit, key, kept = cache[type_row['element_id']]
    if limit is None:
        return True
    wanted = json.loads(rec[3])
    return tuple(_canonical(wanted.get(c)) for c in key) in kept


def list_notices(conn, user: dict | None) -> dict:
    """This person's notices, newest first (the last LISTED that they may still read), and how many of those are unread. Each is checked again as it is read:
    access taken away since (the type, a column, a row rule) takes the notice with it."""
    if user is None or user.get('id') is None:
        return {'notices': [], 'unread': 0}
    rows = conn.execute('SELECT id, at, action_name, record_id, text, read_at FROM notice WHERE user_id = ? ORDER BY id DESC LIMIT ?', (user['id'], LISTED)).fetchall()
    cache: dict = {}
    shown = []
    for i, at, a, r, t, read in rows:
        if r is None:   # a definition that went back: action_name holds its id
            definition = _definition_link(conn, a, user)
            if definition is not None:
                shown.append({'id': i, 'at': at, 'action': None, 'record': None, 'text': in_language(t), 'read': read is not None, 'definition': definition})
        elif _still_readable(conn, r, user, cache):
            shown.append({'id': i, 'at': at, 'action': a, 'record': r, 'text': in_language(t), 'read': read is not None})
    return {'notices': shown, 'unread': sum(1 for n in shown if not n['read'])}


# --- a definition that went back ----------------------------------------------------------------------------------------------------------------------

def may_see_definition(conn, row: dict, person: dict | None) -> bool:
    """Whether this person may see the definition today, through the check its own pages use, and all of its data: what a notice about it quotes (the reason,
    with counts of the whole data) is for them only then."""
    from ontology_poc_generator.derived_properties import derived_visible   # these read this module's neighbours: imported here, where they are used
    from ontology_poc_generator.object_actions import action_visible
    from ontology_poc_generator.object_relations import _relation_visible
    from ontology_poc_generator.object_views import view_visible
    from ontology_poc_generator.workspace_pipelines import pipeline_visible
    element_id = row['element_id']
    if element_id.startswith('document:'):   # a requirement document whose new version a packet told of: whoever may read it
        from ontology_poc_generator.document_answers import may_read
        return may_read(conn, person, row)
    if element_id.startswith(ENUM_PREFIX):   # a meaning follows its type, unless its column is kept from them
        type_row = element_row(conn, type_id(_content(row)['type']))
        seen = type_row is not None and _visible(conn, type_row, person) and not reads_hidden(conn, element_id, person)
    else:
        check = {TYPE_PREFIX: _visible, RELATION_PREFIX: _relation_visible, VIEW_PREFIX: view_visible, DERIVED_PREFIX: derived_visible, ACTION_PREFIX: action_visible,
                 PIPELINE_PREFIX: pipeline_visible}.get(element_id[:element_id.index(':') + 1] if ':' in element_id else '')
        seen = check is not None and check(conn, row, person)
    return seen and not limited_on(conn, row, person)


def _where(conn, row: dict) -> dict:
    """What the page needs to link to the definition, in the words of the confirm queue (review_queue): its kind and the id of the page it is on."""
    content, element_id = _content(row), row['element_id']
    if element_id.startswith(TYPE_PREFIX):
        return {'kind': 'type', 'id': content['english_name']}
    if element_id.startswith(ENUM_PREFIX):
        return {'kind': 'meaning', 'id': content['type'], 'column': content['column']}
    if element_id.startswith(RELATION_PREFIX):
        return {'kind': 'relation', 'id': content['english_name']}
    if element_id.startswith(PIPELINE_PREFIX):
        return {'kind': 'pipeline', 'id': content['name']}
    return {'kind': 'view' if element_id.startswith(VIEW_PREFIX) else 'derived' if element_id.startswith(DERIVED_PREFIX) else 'action', 'id': content['type']}


def _definition_link(conn, element_id: str, user: dict) -> dict | None:
    """The definition a notice names, as this person may follow it now (None when it is gone or no longer theirs to see: the notice goes with it): where it is, its
    state now, and whether they may confirm it now (the proposer, while two-person is on, may not: their link only opens it)."""
    row = element_row(conn, element_id)
    if row is None or not may_see_definition(conn, row, user):
        return None
    if element_id.startswith('document:'):
        from ontology_poc_generator.workspace_store import may_confirm
        builder = user.get('role') in ('builder', 'admin')
        return {'kind': 'document', 'id': element_id, 'state': row['state'], 'can_confirm': builder and row['state'] != 'confirmed' and may_confirm(conn, row, user.get('id'))}
    return {**_where(conn, row), 'state': row['state'], 'can_confirm': bool(_state_view(conn, row, user)['can_confirm'])}


def _moved_label(conn, row: dict) -> str:
    content = _content(row)
    if row['element_id'].startswith(ENUM_PREFIX):   # a meaning is named with its type: a column name alone is not enough
        type_row = element_row(conn, type_id(content['type']))
        owner = _content(type_row)['name'] if type_row else content['type']
        return tr(f'“{owner}”的“{content["column"]}”含义', f'the meanings of "{content["column"]}" on "{owner}"')
    return _label(conn, row['element_id'])


def _moved_text(conn, row: dict, others: int) -> str:
    """What a person is told: which definition went back, the cause and the reason it was given, and how many more of what they may see went back in the same move."""
    label, cause, reason = _moved_label(conn, row), CAUSE_WORDS.get(row['cause']) or '', (row['reason'] or '').strip()   # the reason is kept in the language it was written in
    said = tr(f'{label}退回到“需要再看”（{cause}）：{reason.rstrip("。")}。', f'{label[:1].upper() + label[1:]} went back to needs another look ({cause}): {reason.rstrip(".")}.')
    if others:
        plural = '' if others == 1 else 's'
        said += tr(f'同一次变动里还有 {others} 项你能看到的定义也退回了。', f' In the same change, {others} more definition{plural} you can see went back too.')
    return said


def tell_moved(conn, moved: list[str]) -> int:
    """One move sent these definitions back to needs another look (the first is where it started, the rest stand on it). Each person who can confirm one of them, or
    who confirmed it last, and who may see it, is told once, of the first of them that is theirs, with how many more they may see; a person who may not see any of
    them is told nothing. Runs inside the write that moved them. Returns how many were told."""
    rows = [r for r in (element_row(conn, e) for e in moved) if r is not None]
    if not rows:
        return 0
    people = [p for p in list_users(conn) if not p['disabled']]
    told: set[int] = set()
    seen: dict[tuple[str, int], bool] = {}

    def sees(row, person):   # once per definition and person in one move
        key = (row['element_id'], person['id'])
        if key not in seen:
            seen[key] = may_see_definition(conn, row, person)
        return seen[key]

    for row in rows:
        asked = {person for person, _ in confirmer_people(conn, row)}
        last = conn.execute('SELECT confirmed_by_user_id FROM confirmation WHERE element_id = ? ORDER BY id DESC LIMIT 1', (row['element_id'],)).fetchone()
        if last and last[0] is not None:
            asked.add(last[0])
        for person in people:
            if person['id'] in told or person['id'] not in asked or not sees(row, person):
                continue
            others = sum(1 for other in rows if other is not row and sees(other, person))
            text = kept_in_both(lambda: _moved_text(conn, row, others))
            if model_text.ENABLED:   # tests only: a notice is read by the person later (model_text.py)
                model_text.check('record', 'notice/moved', {'text': text})
            conn.execute('INSERT INTO notice(user_id, at, action_name, record_id, text) VALUES (?, ?, ?, NULL, ?)', (person['id'], now_text(), row['element_id'], text))
            told.add(person['id'])
    return len(told)


def mark_read(conn, user: dict | None, payload: dict) -> dict:
    """{ids: [...]} or {all: true}: mark this person's notices read (another's are left alone)."""
    if user is None or user.get('id') is None:
        return {'unread': 0}
    if payload.get('all') is True:
        conn.execute('UPDATE notice SET read_at = ? WHERE user_id = ? AND read_at IS NULL', (now_text(), user['id']))
    else:
        ids = payload.get('ids')
        if not isinstance(ids, list) or not all(isinstance(i, int) and not isinstance(i, bool) for i in ids) or len(ids) > LISTED:
            raise TypeRefused(tr(f'要写 ids（最多 {LISTED} 个）或 all: true', f'Write ids (at most {LISTED}) or all: true'))
        if ids:
            conn.execute(f'UPDATE notice SET read_at = ? WHERE user_id = ? AND read_at IS NULL AND id IN ({",".join("?" * len(ids))})', (now_text(), user['id'], *ids))
    return list_notices(conn, user)


# --- a new version of a requirement document ----------------------------------------------------------------------------------------------------------

def packets(conn, walk: dict, rows: dict[str, dict], ids: bool = False) -> list[dict]:
    """One packet per confirmer of a change walk (change_walk.walk, its entries already only what its reader may see): for each builder or admin who may confirm
    a rule item the walk reaches, or confirmed it last, and may see it, the walk's touched items, siblings and referrers on those items, and the conflict pairs
    with one of them whose two items they may see; in the walk's own words, so a packet is a part of the walk. By name; with `ids`, with the account too."""
    from ontology_poc_generator import rule_items   # it reads this module's neighbours
    people = [p for p in list_users(conn) if not p['disabled'] and p['role'] in ('builder', 'admin')]
    reached = ({t['id'] for t in walk['touched']} | {s['item'] for s in walk['siblings']} | {r['id'] for r in walk['referrers']}
               | {i for k in ('added', 'removed') for c in walk['conflicts'][k] for i in c['items']})
    mine: dict[int, set] = {}
    sees: dict[int, set] = {}
    for element_id in sorted(reached):
        row = rows.get(element_id) or element_row(conn, element_id)
        if row is None:
            continue
        asked = {person for person, _ in confirmer_people(conn, row)}
        last = conn.execute('SELECT confirmed_by_user_id FROM confirmation WHERE element_id = ? ORDER BY id DESC LIMIT 1', (element_id,)).fetchone()
        if last and last[0] is not None:
            asked.add(last[0])
        for person in people:
            if rule_items.visible(conn, row, person):
                sees.setdefault(person['id'], set()).add(element_id)
                if person['id'] in asked:
                    mine.setdefault(person['id'], set()).add(element_id)
    out = []
    for person in sorted(people, key=lambda p: (p['display_name'], p['id'])):
        own, seen = mine.get(person['id'], set()), sees.get(person['id'], set())
        packet = {'person': person['display_name'], **({'user_id': person['id']} if ids else {}),
                  'touched': [t for t in walk['touched'] if t['id'] in own], 'siblings': [s for s in walk['siblings'] if s['item'] in own],
                  'referrers': [r for r in walk['referrers'] if r['id'] in own],
                  'conflicts': {k: [c for c in walk['conflicts'][k] if set(c['items']) & own and set(c['items']) <= seen] for k in ('added', 'removed')}}
        if packet['touched'] or packet['siblings'] or packet['referrers'] or any(packet['conflicts'].values()):
            out.append(packet)
    return out


def _packet_text(name: str, changes: int, packet: dict) -> str:
    t, s, r = len(packet['touched']), len(packet['siblings']), len(packet['referrers'])
    c = sum(item.get('label') == 'clause_changed' for item in packet['touched'])
    a, d = len(packet['conflicts']['added']), len(packet['conflicts']['removed'])
    return tr(f'《{name}》有了新版本：{changes} 条编号条款改了。和你有关的：{t} 条规则条目退回再看，其中 {c} 条引用的条款改了（先看这些），其余条款原文没变、文档在它周围变了，再次确认前先看它周围改了什么；'
              f'{s} 个条件的反例可能翻转，{r} 条条目引用或链接到改了的条目，冲突对新增 {a}、消失 {d}。',
              f'"{name}" has a new version: {changes} numbered clauses changed. For you: {t} rule items were sent back for another look, {c} of them with their '
              f'clause changed (look at these first), the rest with their clause unchanged and the document changed around it (check what changed around it before confirming again); {s} conditions whose negative may '
              f'flip, {r} items refer or link to a changed one, conflict pairs +{a} / -{d}.')


def deliver_packets(conn, document_row: dict, walk: dict) -> int:
    """Inside the upload of a new version: each packet of the walk (made with `ids`) told to its person as one notice naming the document, shown while they may
    read it (_definition_link). Returns how many were told."""
    name = _content(document_row)['name']
    told = 0
    for packet in walk['packets']:
        text = kept_in_both(lambda: _packet_text(name, walk['counts']['changes'], packet))
        if model_text.ENABLED:   # tests only: a notice is read by the person later (model_text.py)
            model_text.check('record', 'notice/packet', {'text': text})
        conn.execute('INSERT INTO notice(user_id, at, action_name, record_id, text) VALUES (?, ?, ?, NULL, ?)', (packet['user_id'], now_text(), document_row['element_id'], text))
        told += 1
    return told
