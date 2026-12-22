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

Since A14 an action's notice also says how it goes (in-app, by e-mail, or both: notice_email.py sends the e-mail) and may carry conditions over the changed
object, all of which must hold: a property compared in the actions' own vocabulary (object_actions: =, ≠, >, ≥, <, ≤, empty, not empty, one of), or an aggregate over
one relation (the number, sum, average, smallest or largest of a column of the objects at its other end), worked out by the derived statistics' relation walk
(derived_properties.evaluate) on every row of the data. A condition that is false, or cannot be worked out (a relation not confirmed, a column gone), sends nothing
and the run record says so. Every time notices are worked out a run is recorded (notify_run), with one line per person and channel (notify_delivery): sent, queued,
failed with a reason code (notice_email.REASONS), or skipped (no access, no address, the approver), and a line in the action's log that the run happened (its
outcome is in the run record, not the log). A person is skipped as "no access" when they may not read the row, or any column the notice quotes or its conditions
read (the text never holds a column kept from them), or, for an aggregate, every row and the column at the other end. A condition, and the outcome of each run,
are shown only to a person who may read every column and row it reads (condition_readable); anyone else sees "a condition you can't see" and no outcomes, and
may not change the notice. Watchers (watches.py) record their runs and deliveries the same way.

An action's notice also says WHEN it goes (`when`): `approved` (the default: an action that never said keeps exactly what it always did), `received` (when an agent's
request is waiting: said as reported and not approved yet, to people who may read what it quotes, never to the token's own person) or `both` (two runs, told apart
by their `trigger`, which every reader of a run or a notice that goes by the record reads with it).

A notice may carry a template (stage 1, item 1.5): a subject and a body that insert, by {{name}}, a property of the object, the recipient ({{recipient}}) and the
operator who approved it ({{operator}}), and an optional link button to the object. The conditions above are its recipient filter. An unknown or unfinished
placeholder is refused when the notice is saved. The text is rendered once for each person, under that person's own access: a property kept from them is blank in
it and never named, in the preview too. In an e-mail the HTML part is escaped (notice_email.html_of). The log of an action names no placeholder. Delivery (item 1.6):
a person test-sends the template to themself (test_send), every try of an e-mail is in the run's deliveries (notice_email: 3 tries, a wait between), and a person
who may edit the action sends one again from there (resend; a token never does), as long as the recipient may still read what it says.
"""
from __future__ import annotations

import json
import re
from urllib.parse import quote

from ontology_poc_generator import model_text, notice_email, reader_rows
from ontology_poc_generator.lang import TrMap, current, speaking, tr
from ontology_poc_generator.accounts import MAX_ATTR_NAME, list_users
from ontology_poc_generator.object_types import (ACTION_PREFIX, CAUSE_WORDS, DERIVED_PREFIX, ENUM_PREFIX, PIPELINE_PREFIX, RELATION_PREFIX, TYPE_PREFIX, VIEW_PREFIX,
                                                 TypeRefused, _content, _label, _state_view, _visible, confirmer_people, element_row, limited_on, type_id, whole_type_row)
from ontology_poc_generator.row_rules import keeps, restriction
from ontology_poc_generator.type_access import hidden_columns, reads_hidden
from ontology_poc_generator.workspace_store import _canonical, current_dataset, each_record, log_line, now_text

MAX_RECIPIENTS = 5
MAX_NOTICE_CONDITIONS = 5
LISTED = 100
RUNS_SHOWN = 20
MAX_SCANNED = 5000   # how many runs are looked through for the RUNS_SHOWN a person may see
NOTICE_SEPARATOR = '\x1f'
CHANNELS = ('in_app', 'email', 'both')
AGGREGATE_FNS = ('count', 'sum', 'avg', 'min', 'max')
AGGREGATE_OPS = ('eq', 'ne', 'gt', 'ge', 'lt', 'le')
SKIP_REASONS = ('no_access', 'no_address', 'approver', 'no_mail_server')
WHENS = ('approved', 'received', 'both')


# Made the first time something is recorded (ensure_schema), so a workspace that never told anyone keeps the tables it had: what reads them checks first (has_schema).
NOTIFY_SCHEMA = '''
-- each time notices were worked out (an approved change of an action that tells people, a watcher's run) and what became of each person on each channel
CREATE TABLE IF NOT EXISTS notify_run (
    id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL, kind TEXT NOT NULL CHECK (kind IN ('action', 'watch')), subject TEXT NOT NULL, record_id INTEGER,
    trigger TEXT, outcome TEXT NOT NULL, reason TEXT, detail_json TEXT);
CREATE TABLE IF NOT EXISTS notify_delivery (
    id INTEGER PRIMARY KEY AUTOINCREMENT, run_id INTEGER NOT NULL, user_id INTEGER NOT NULL, channel TEXT CHECK (channel IN ('in_app', 'email')),
    outcome TEXT NOT NULL CHECK (outcome IN ('queued', 'sending', 'sent', 'failed', 'skipped')), reason TEXT, smtp_status INTEGER, address TEXT, subject TEXT, text TEXT,
    at TEXT NOT NULL, tries INTEGER NOT NULL DEFAULT 0, next_at REAL, resend_of INTEGER, html TEXT, columns_json TEXT);
CREATE INDEX IF NOT EXISTS notify_delivery_run ON notify_delivery(run_id);
-- each try of an e-mail (notice_email.drain)
CREATE TABLE IF NOT EXISTS notify_attempt (
    id INTEGER PRIMARY KEY AUTOINCREMENT, delivery_id INTEGER NOT NULL, attempt INTEGER NOT NULL, at TEXT NOT NULL, outcome TEXT NOT NULL, reason TEXT, smtp_status INTEGER);
CREATE INDEX IF NOT EXISTS notify_attempt_delivery ON notify_attempt(delivery_id);
-- watchers (watches.py): a confirmed number a person watches, who hears, and who subscribed to it
CREATE TABLE IF NOT EXISTS watch (
    id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL UNIQUE, owner_id INTEGER, owner TEXT NOT NULL, spec_json TEXT NOT NULL, version INTEGER NOT NULL,
    created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS watch_subscriber (watch_id INTEGER NOT NULL, user_id INTEGER NOT NULL, at TEXT NOT NULL, PRIMARY KEY (watch_id, user_id));
'''


def ensure_schema(conn) -> None:
    """Make the tables of runs, deliveries and watches, one statement at a time: inside the caller's write, never committing it as executescript would."""
    for statement in (part.strip() for part in NOTIFY_SCHEMA.split(';')):
        if statement and not all(line.startswith('--') for line in statement.splitlines()):
            conn.execute(statement)
    notice_email.migrate(conn)   # a file made before retries: the columns of a delivery that they need


def has_schema(conn) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'watch_subscriber'").fetchone() is not None


def spec_of(conn, action_element_id: str) -> dict:
    """{recipients, channel, conditions, template, when} of an action's notice. A list on file (before A14) is its recipients, in-app, with no condition and no template;
    a setting that never said `when` goes at approval."""
    row = conn.execute('SELECT spec_json FROM action_notify WHERE action_id = ?', (action_element_id,)).fetchone()
    raw = json.loads(row[0]) if row else []
    if isinstance(raw, list):
        return {'recipients': raw, 'channel': 'in_app', 'conditions': [], 'template': None, 'when': 'approved'}
    return {'recipients': raw.get('recipients') or [], 'channel': raw.get('channel') or 'in_app', 'conditions': raw.get('conditions') or [], 'template': raw.get('template') or None,
            'when': raw.get('when') or 'approved'}


def recipients_of(conn, action_element_id: str) -> list[dict]:
    return spec_of(conn, action_element_id)['recipients']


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
    """{action, recipients, channel?, conditions?}: replace who the action tells, how, and when (a missing channel is in-app, missing conditions none).
    `when` (approved, received or both; a save that sends none keeps the one on file). Returns {'recipients', 'lines', 'channel', 'conditions', 'condition_lines', 'when'}."""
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
    channel = payload.get('channel') or 'in_app'
    if channel not in CHANNELS:
        raise TypeRefused(tr('通知方式只能是 in_app（站内）、email（邮件）或 both（两种都发）', 'The channel must be in_app, email or both'))
    conditions = _check_notice_conditions(conn, t, payload.get('conditions'), user)
    before = spec_of(conn, row['element_id'])
    template = _check_template(t, payload['template']) if 'template' in payload else before['template']   # a save with none (the page before templates) keeps the one on file
    when = payload['when'] if 'when' in payload else before['when']   # a save with none (the page before `when`) keeps the one on file
    if when not in WHENS:
        raise TypeRefused(tr('通知的时机只能是 approved（批准后）、received（收到请求时）或 both（两次都通知）', 'When to notify must be approved, received or both'))
    spec = {'recipients': clean, 'channel': channel, 'conditions': conditions, 'template': template, 'when': when}
    if not conditions_readable(conn, content['type'], [*before['conditions'], *conditions], user) or not template_readable(conn, content['type'], [before['template'], template], user):   # what they cannot read, they cannot replace or set
        raise TypeRefused(tr('这个通知的条件或文字读到你看不到的列或行，只有能看全的人可以改', 'A condition or the text of this notice reads columns or rows you cannot see: only someone who can read all of it may change the notice'), 403)
    if spec != before:
        conn.execute('BEGIN IMMEDIATE')
        try:
            conn.execute('DELETE FROM action_notify WHERE action_id = ?', (row['element_id'],))
            if clean or conditions or template or channel != 'in_app' or when != 'approved':   # recipients only, in-app, no condition, no template: kept as the plain list it was before A14
                stored = clean if channel == 'in_app' and not conditions and not template and when == 'approved' else {k: v for k, v in spec.items() if (k != 'template' or v) and (k != 'when' or v != 'approved')}
                conn.execute('INSERT INTO action_notify(action_id, spec_json) VALUES (?, ?)', (row['element_id'], json.dumps(stored, ensure_ascii=False)))
            said = lines(conn, clean, content['type'])
            how = _how_text(channel, condition_lines(conn, content['type'], conditions))
            if when != before['when']:
                how += tr('；通知时机：', '; when: ') + _when_words(when)
            if template != before['template']:   # said without a placeholder: the log goes to everyone who may see the action
                how += tr('；通知文字已设置' if template else '；通知文字已清除', '; notice text set' if template else '; notice text cleared')
            log_line(conn, who or tr('未署名', 'unsigned'), row['element_id'], 'notify_changed', before={'lines': lines(conn, before['recipients'], content['type'])},
                     after={'lines': said, 'channel': channel, 'conditions': conditions, 'when': when,
                            'summary': tr('批准后通知：' + (tr('；', '; ').join(said) or '不通知任何人'), 'Notify after approval: ' + ('; '.join(said) or 'nobody')) + how})
            conn.execute('COMMIT')
        except BaseException:
            conn.execute('ROLLBACK')
            raise
    return {'recipients': clean, 'lines': lines(conn, clean, content['type']), 'channel': channel, 'conditions': conditions,
            'condition_lines': condition_lines(conn, content['type'], conditions), 'template': template, 'when': when}


def _when_words(when: str) -> str:
    return {'approved': tr('批准后', 'after approval'), 'received': tr('收到请求时（还没批准）', 'when the request is received (not approved yet)'),
            'both': tr('收到请求时和批准后', 'when received and after approval')}[when]


# --- templates ---------------------------------------------------------------------------------------------------------------------------------------

FIXED_PLACEHOLDERS = ('recipient', 'operator')
MAX_SUBJECT, MAX_BODY, MAX_LINK_LABEL = 200, 4000, 40
_PLACEHOLDER = re.compile(r'\{\{([^{}]*)\}\}')


def _names(t: dict) -> dict[str, str]:
    """What a placeholder may name -> the property's column: a column, or its name (a column wins when both read the same)."""
    names = {p['name']: p['column'] for p in t['properties'] if p.get('name')}
    names.update({p['column']: p['column'] for p in t['properties']})
    return names


def _check_template(t: dict, raw) -> dict | None:
    """The template as it is kept: {subject, body, link: {label} | None}, or None for none. Refused (400) when a field is too long or missing, a placeholder is unknown or
    not closed, or anything else is in it."""
    if raw is None:
        return None
    if not isinstance(raw, dict) or set(raw) - {'subject', 'body', 'link'}:
        raise TypeRefused(tr('通知文字要写成 {subject, body, link}', 'The notice text must be {subject, body, link}'))
    subject, body, link = raw.get('subject'), raw.get('body', ''), raw.get('link')
    if not isinstance(subject, str) or not subject.strip() or len(subject) > MAX_SUBJECT or not isinstance(body, str) or len(body) > MAX_BODY:
        raise TypeRefused(tr(f'主题要写 1 到 {MAX_SUBJECT} 个字，正文最多 {MAX_BODY} 个字', f'The subject must be 1 to {MAX_SUBJECT} characters and the body at most {MAX_BODY}'))
    if link is not None:
        label = link.get('label') if isinstance(link, dict) and set(link) == {'label'} else None
        if not isinstance(label, str) or not label.strip() or len(label) > MAX_LINK_LABEL or not label.isprintable():
            raise TypeRefused(tr(f'链接按钮的文字要写 1 到 {MAX_LINK_LABEL} 个字，不能换行', f'The link button text must be 1 to {MAX_LINK_LABEL} characters, on one line'))
        link = {'label': label.strip()}
    known = _names(t)
    for text in (subject, body):
        for name in (m.strip() for m in _PLACEHOLDER.findall(text)):
            if name not in known and name not in FIXED_PLACEHOLDERS:
                raise TypeRefused(tr(f'“{{{{{name}}}}}”不是“{t["name"]}”的属性，也不是 recipient 或 operator', f'"{{{{{name}}}}}" is not a property of "{t["name"]}", nor recipient or operator'))
        rest = _PLACEHOLDER.sub('', text)
        if '{{' in rest or '}}' in rest:
            raise TypeRefused(tr('有一处 {{ 或 }} 没有配成一个完整的占位符', 'A {{ or }} is not part of a complete placeholder'))
    return {'subject': subject.strip(), 'body': body, 'link': link}


def template_columns(t: dict, template: dict | None) -> set[str]:
    """The properties a template inserts."""
    if not template:
        return set()
    known = _names(t)
    return {known[n] for text in (template['subject'], template['body']) for n in (m.strip() for m in _PLACEHOLDER.findall(text)) if n in known and n not in FIXED_PLACEHOLDERS}


def template_readable(conn, english: str, templates: list, user: dict | None) -> bool:
    """Whether this person may read every property these templates insert (a template is shown, and replaced, only by who can)."""
    row = element_row(conn, type_id(english))
    if row is None:
        return False
    t = _content(row)
    kept = hidden_columns(conn, row['element_id'], user) if user is not None else set()
    return not any(template_columns(t, template) & kept for template in templates if template)


def _plain(value) -> str:
    return '' if value is None else str(value).replace(NOTICE_SEPARATOR, ' ')


def render(t: dict, template: dict, row: dict, kept: set[str], recipient: str, operator: str) -> dict:
    """The template filled for one person: {subject, body, columns (the properties inserted, in the type's order), blanked (how many distinct properties were kept
    from them: blank in the text, never named)}. `kept`: the properties kept from this person. A value is inserted once, as text: a placeholder in a value is not read."""
    known = _names(t)
    used, blank = set(), set()

    def one(match) -> str:
        name = match.group(1).strip()
        if name == 'recipient':
            return recipient
        if name == 'operator':
            return operator
        column = known.get(name)
        if column is None:   # a property gone since it was saved
            return ''
        if column in kept:
            blank.add(column)
            return ''
        used.add(column)
        return _plain(row.get(column))
    subject = ' '.join(_PLACEHOLDER.sub(one, template['subject']).split())
    body = _PLACEHOLDER.sub(one, template['body'])
    return {'subject': subject, 'body': body, 'columns': [p['column'] for p in t['properties'] if p['column'] in used], 'blanked': len(blank)}


def link_of(template: dict | None, type_english: str, t: dict, row: dict) -> dict | None:
    """The link button for an object: its words, the type, and the search that finds it on the type's objects tab (the key's values)."""
    if not template or not template.get('link'):
        return None
    return {'label': template['link']['label'], 'type': type_english, 'q': ' '.join(_plain(row.get(c)) for c in t['key'])}


def _link_line(link: dict | None) -> str | None:
    """The link as a line of an e-mail: its words and where it goes in the app."""
    return f'{link["label"]}: #/types/{quote(link["type"], safe="")}/objects?q={quote(link["q"], safe="")}' if link else None


def _in_app_text(rendered: dict) -> str:
    return rendered['subject'] + ('\n' + rendered['body'] if rendered['body'].strip() else '')


CHANNEL_WORDS = TrMap({'in_app': ('站内', 'in-app'), 'email': ('邮件', 'by e-mail'), 'both': ('站内和邮件', 'in-app and by e-mail')})
AGGREGATE_WORDS = TrMap({'count': ('个数', 'the number'), 'sum': ('合计', 'the sum'), 'avg': ('平均', 'the average'), 'min': ('最小值', 'the smallest'), 'max': ('最大值', 'the largest')})
COMPARE_SIGNS = {'eq': '=', 'ne': '≠', 'gt': '>', 'ge': '≥', 'lt': '<', 'le': '≤'}


def _how_text(channel: str, said: list[str]) -> str:
    word = CHANNEL_WORDS[channel]
    if channel == 'in_app' and not said:
        return ''
    return tr(f'（{word}' + (f'；条件：{"，且 ".join(said)}' if said else '') + '）', f' ({word}' + (f'; when {" and ".join(said)}' if said else '') + ')')


def _number(value) -> float | None:
    """A condition's number: a JSON number, or the text of a plain number (1e3, inf and 1_0 are not)."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value) if value == value and abs(value) != float('inf') else None
    if isinstance(value, str):
        from ontology_poc_generator.workspace_store import _DECIMAL, _INTEGER
        text = value.strip()
        return float(text) if _INTEGER.fullmatch(text) or _DECIMAL.fullmatch(text) else None
    return None


def _aggregate_ends(conn, english: str, name) -> tuple[dict, tuple[str, str, str]] | None:
    """(the relation's content, its ends seen from `english`) for a relation with this type at one end and another type at the other."""
    relation = _relation(conn, name)
    ends = _other_end(relation, english) if relation and relation['from'] != relation['to'] else None
    return (relation, ends) if ends else None


def _check_notice_conditions(conn, t: dict, raw, user: dict | None) -> list[dict]:
    """The notice's conditions as stored: each a property condition in the actions' vocabulary (object_actions._check_conditions) or
    {aggregate: {relation, fn, column}, op, value} with a number. 400 for anything else."""
    from ontology_poc_generator.object_actions import _check_conditions   # object_actions reads this module
    if raw in (None, []):
        return []
    if not isinstance(raw, list) or len(raw) > MAX_NOTICE_CONDITIONS or not all(isinstance(c, dict) for c in raw):
        raise TypeRefused(tr(f'通知的条件要写成列表，最多 {MAX_NOTICE_CONDITIONS} 条', f'Notice conditions must be a list of at most {MAX_NOTICE_CONDITIONS}'))
    props = {p['column']: p for p in t['properties']}
    out = []
    for c in raw:
        if 'aggregate' not in c:
            conditions, order = _check_conditions(conn, t, props, [c])
            if order:   # the order between actions is the action's own, checked at its submit: a notice has none
                raise TypeRefused(tr('通知的条件只能是属性或统计条件，行为之间的先后写在行为本身', 'A notice condition is a property or an aggregate condition: the order between actions belongs to the action itself'))
            out += conditions
            continue
        agg = c['aggregate'] if isinstance(c['aggregate'], dict) else {}
        found = _aggregate_ends(conn, t['english_name'], agg.get('relation'))
        if found is None:
            raise TypeRefused(tr(f'没有一端是“{t["name"]}”、另一端是别的类型的关系“{agg.get("relation")}”', f'There is no relation "{agg.get("relation")}" between "{t["name"]}" and another type'))
        relation, ends = found
        other = _content(whole_type_row(conn, ends[1], user))
        fn, column = agg.get('fn'), agg.get('column') or None
        if fn not in AGGREGATE_FNS:
            raise TypeRefused(tr('统计方式只能是 count、sum、avg、min、max', 'The aggregate must be count, sum, avg, min or max'))
        others = {p['column']: p for p in other['properties']}
        if fn == 'count':
            if column is not None:
                raise TypeRefused(tr('count 数的是关联对象的个数，不选列', 'count counts the related objects and takes no column'))
        elif column not in others or others[column]['type'] not in ('integer', 'decimal') or others[column].get('enum'):
            raise TypeRefused(tr(f'{fn} 要选“{other["name"]}”的一个数字列', f'{fn} needs a number column of "{other["name"]}"'))
        op, number = c.get('op'), _number(c.get('value'))
        if op not in AGGREGATE_OPS:
            raise TypeRefused(tr('比较方式只能是 eq、ne、gt、ge、lt、le', 'The comparison must be eq, ne, gt, ge, lt or le'))
        if number is None:
            raise TypeRefused(tr('统计条件要和一个数比较', 'An aggregate condition is compared with a number'))
        out.append({'aggregate': {'relation': relation['english_name'], 'fn': fn, 'column': column}, 'op': op, 'value': int(number) if number.is_integer() else number})
    return out


def condition_lines(conn, english: str, conditions: list[dict]) -> list[str]:
    """Each condition in words, in the language being spoken."""
    from ontology_poc_generator.object_actions import _phrase
    type_row = element_row(conn, type_id(english))
    names = {p['column']: p['name'] for p in _content(type_row)['properties']} if type_row else {}
    out = []
    for c in conditions:
        if 'aggregate' not in c:
            out.append(_phrase(conn, english, {**{c['column']: c['column']}, **names}, c))
            continue
        agg = c['aggregate']
        relation = _relation(conn, agg['relation']) or {'name': agg['relation']}
        found = _aggregate_ends(conn, english, agg['relation'])
        other_row = element_row(conn, type_id(found[1][1])) if found else None
        other = _content(other_row) if other_row else {'name': '?', 'properties': []}
        column = next((p['name'] for p in other['properties'] if p['column'] == agg['column']), agg['column'])
        word = AGGREGATE_WORDS[agg['fn']]
        what = tr(f'{other["name"]}的{word}' if agg['fn'] == 'count' else f'{other["name"]}的{column}{word}', f'{word} of {other["name"]}' if agg['fn'] == 'count' else f'{word} of {column} of {other["name"]}')
        out.append(tr(f'经关系“{relation["name"]}”，{what} {COMPARE_SIGNS[c["op"]]} {c["value"]}', f'{what} through "{relation["name"]}" {COMPARE_SIGNS[c["op"]]} {c["value"]}'))
    return out


def aggregate_of(conn, english: str, aggregate: dict, row: dict) -> tuple[object, str | None]:
    """(the aggregate over the relation for this object of `english`, why it could not be worked out). See _aggregate."""
    value, problem, _ = _aggregate(conn, english, aggregate, row)
    return value, problem


def _every_row(conn, dataset: dict) -> list[tuple[int, dict]]:
    """Every row of a dataset with its row number, as a notice's run reads the team's data (whose work it runs in, an approver a rule limits included): who a
    relation reaches (deliver) and an aggregate condition (_aggregate). What came of it goes only to who reads every row it read (counts_readable,
    _aggregates_readable)."""
    return reader_rows.everything(conn, dataset, 'integrity')


def _aggregate(conn, english: str, aggregate: dict, row: dict) -> tuple[object, str | None, dict | None]:
    """(the aggregate over the relation for this object of `english`, why it could not be worked out, the doubled-sum flag of the statistic or None). Worked out
    by the derived statistics' walk (derived_properties.evaluate, over every row: a notice condition is about the data, and who may hear of it is decided per
    person after), on confirmed relations only: a many-to-many relation (through its link table or a shared key) and one on several column pairs too. A sum
    or an average across a many-to-many relation carries the flag when this object's own value counted one far object more than once (derived_properties.
    doubled_over over this one object: the flag follows the rows a value is worked out over). The object is found again in the type's current data by its key."""
    from ontology_poc_generator.derived_properties import _output_type, _walk, doubled_over, evaluate
    from ontology_poc_generator.object_types import dataset_columns
    from ontology_poc_generator.workspace_store import _key_of
    hops, problems = _walk(conn, english, [aggregate['relation']], None, confirmed_only=True)
    if problems:
        return None, problems[0], None
    far = element_row(conn, type_id(hops[0]['to_type']))
    dataset = current_dataset(conn, _content(far)['dataset']) if far else None
    if dataset is None:
        return None, tr('关系另一端的数据不在了', 'The data at the other end of the relation is gone'), None
    cols = dataset_columns(conn, dataset['id'])
    column = aggregate.get('column')
    if column and column not in cols:
        return None, tr(f'“{column}”这一列不在了', f'The column "{column}" is gone'), None
    content = {'type': english, 'kind': 'statistic', 'path': [aggregate['relation']], 'measure': {'column': column}, 'fn': aggregate['fn'], 'conditions': [], 'latest': None,
               'output_type': _output_type(aggregate['fn'], cols[column]['type'] if column else None)}
    result = evaluate(conn, content, None)
    if result['problems']:
        return None, result['problems'][0], None
    owner = _content(element_row(conn, type_id(english)))
    mine = current_dataset(conn, owner['dataset'])
    wanted = _key_of(row, owner['key'])
    at = [n for n, r in _every_row(conn, mine) if _key_of(r, owner['key']) == wanted] if mine else []   # by row number, as `result` is keyed
    if len(at) != 1:
        return None, tr('在现在的数据里找不到这个对象', 'This object cannot be found in the data now'), None
    return result['values'].get(at[0]), None, doubled_over(result.get('doubled_rows'), [at[0]])


def _condition_holds(conn, english: str, props: dict, cond: dict, row: dict, flags: list | None = None) -> tuple[bool | None, str | None]:
    """(whether the condition holds for the row, why it could not be worked out). An aggregate condition whose statistic carries the doubled-sum flag adds
    {'relation', 'fn', 'column', **the flag} to `flags`."""
    from ontology_poc_generator.object_actions import _holds
    if 'aggregate' not in cond:
        if cond['column'] not in props:
            return None, tr(f'条件读的“{cond["column"]}”不在了', f'The column "{cond["column"]}" the condition reads is gone')
        return _holds(cond, row.get(cond['column']), props[cond['column']]['type']), None
    value, problem, doubled = _aggregate(conn, english, cond['aggregate'], row)
    if problem:
        return None, problem
    if doubled and flags is not None:
        agg = cond['aggregate']
        flags.append({'relation': agg['relation'], 'fn': agg['fn'], 'column': agg.get('column'), **doubled})
    number = _number(value) if not isinstance(value, (int, float)) else float(value)
    if number is None:   # no related rows to average, or nothing readable: the comparison does not hold
        return False, None
    wanted = float(cond['value'])
    return {'eq': number == wanted, 'ne': number != wanted, 'gt': number > wanted, 'ge': number >= wanted, 'lt': number < wanted, 'le': number <= wanted}[cond['op']], None


def _doubled_sentence(flags: list[dict]) -> str:
    """The doubled-sum flag of a notice's conditions, in one sentence for its text."""
    names = tr('、', ', ').join(dict.fromkeys(tr(f'“{n}”', f'"{n}"') for f in flags for n in f['relations']))
    return tr(f'（条件里的合计经过多对多关系{names}：有的对象算进了不止一个值，把这些值加起来会重复算。）',
              f'(The total in the condition goes across the many-to-many relation {names}: some objects went into more than one value, so adding those values up counts them twice.)')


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


def deliver(conn, action_row: dict, record_id: int, row: dict, text, approver: dict | None, columns: list[str] | None = None, readable=None, trigger: str = 'approved',
            requester: dict | None = None) -> int:
    """Tell the people the action names that this change (to `row`, as it is after the change) was approved, when its conditions hold. Runs inside the approval's
    write: in-app notices are written, e-mails queued (the service's sender sends them once the write is committed: notice_email.wake). `columns`: the properties the text quotes (the
    key besides). `readable`: a further check of each person (a chain's: every object its steps reached; object_actions.chain_readable), failing which they are
    skipped as no access. Records the run and each person's outcome, and logs the run. Returns how many were told. `trigger`: `approved`, or `received` for an agent's
    request that is waiting (`row` is then the object as the request would leave it, `requester` the token's person, skipped as the approver is): a run is made only
    when the action's `when` names that trigger."""
    spec = spec_of(conn, action_row['element_id'])
    recipients = spec['recipients']
    if not recipients or spec['when'] not in (trigger, 'both'):
        return 0
    content = _content(action_row)
    type_row = element_row(conn, type_id(content['type']))
    t = _content(type_row)
    props = {p['column']: p for p in t['properties']}
    run_id = open_run(conn, 'action', action_row['element_id'], record_id, trigger)
    flags: list[dict] = []   # the doubled-sum flags of the aggregate conditions: kept on the run, and said in the notice
    for cond in spec['conditions']:
        holds, problem = _condition_holds(conn, content['type'], props, cond, row, flags)
        if problem is not None or not holds:
            outcome = 'not_evaluated' if problem is not None else 'condition_false'
            close_run(conn, run_id, outcome, problem, {'doubled': flags} if flags else None)
            _log_run(conn, action_row['element_id'], record_id, run_id, outcome, problem)
            return 0
    if flags:   # every reader of the notice may read every row the aggregates read (_aggregates_readable): the flag may go into its text
        said = text
        text = lambda: f'{said() if callable(said) else said} {_doubled_sentence(flags)}'
    text = kept_in_both(text)
    template = spec['template']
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
                every = [rec for _, rec in _every_row(conn, dataset)]   # who it reaches is found over every row, each judged by their own rule below; the count goes only to who reads them all (counts_readable)
                for there in (rec for rec in every if link not in (None, '') and _canonical(rec.get(ends[2])) == link):   # every object it points to
                    for p in _matching(people, r['user_attr'], there.get(r['column'])):
                        limit = restriction(conn, other['element_id'], p)   # found through the other type: only by a row and a column of it they may read
                        if _visible(conn, other, p) and r['column'] not in hidden_columns(conn, other['element_id'], p) and (limit is None or keeps(there, limit)):
                            found[p['id']] = p
        except (KeyError, TypeError, AttributeError):
            continue
    # a template quotes nothing the person may not read: what it inserts is blank for them (below), so only the key and the conditions' columns decide
    quoted = (set(t['key']) | {c['column'] for c in spec['conditions'] if 'aggregate' not in c} if template
              else set(t['key']) | set(columns if columns is not None else content.get('properties') or []) | {c['column'] for c in spec['conditions'] if 'aggregate' not in c})
    told = 0
    for person in found.values():
        if (approver is not None and person['id'] == approver.get('id')) or (requester is not None and person['id'] == requester.get('id')):
            skip(conn, run_id, person['id'], 'approver')
            continue
        limit = restriction(conn, type_row['element_id'], person)
        if (not _visible(conn, type_row, person) or reads_hidden(conn, action_row['element_id'], person, content) or (limit is not None and not keeps(row, limit))
                or quoted & hidden_columns(conn, type_row['element_id'], person) or not _aggregates_readable(conn, content['type'], spec['conditions'], person)
                or (readable is not None and not readable(person))):
            skip(conn, run_id, person['id'], 'no_access')
            continue
        if template:   # this person's own text: what they may not read is blank in it
            made = render(t, template, row, hidden_columns(conn, type_row['element_id'], person), person['display_name'], (approver or {}).get('display_name') or (approver or {}).get('username') or '')
            link = _link_line(link_of(template, content['type'], t, row))
            if trigger == 'received':   # a fixed line first in the body and the subject, whatever the template says: reported, not approved when it was reported
                made = {**made, 'subject': _received_prefix() + made['subject'], 'body': _received_line() + ('\n\n' + made['body'] if made['body'].strip() else '')}
            mail = made['body'] + (('\n\n' if made['body'] else '') + link if link else '')   # after the line: the plain text, the HTML and the in-app text all carry it
            if model_text.ENABLED:
                model_text.check('record', f'notice/{trigger}', {'text': _in_app_text(made)})
            told += send(conn, run_id, person, spec['channel'], content['name'], record_id, _in_app_text(made), made['subject'], email_text=mail,
                         page=notice_email.html_of(made['subject'], made['body'], link), columns=made['columns'], run=run_id)
            continue
        if model_text.ENABLED:   # tests only: a notice is read by the person later (model_text.py)
            model_text.check('record', f'notice/{trigger}', {'text': text})
        told += send(conn, run_id, person, spec['channel'], content['name'], record_id, text, f'OntoPoc: {content["name"]}' + (_received_subject() if trigger == 'received' else ''), run=run_id)
    outcome = close_run(conn, run_id, detail={'doubled': flags} if flags else None)
    _log_run(conn, action_row['element_id'], record_id, run_id, outcome, None)
    return told


def _received_prefix() -> str:
    return tr('已报告，发出时未批准：', 'Reported, not approved when sent: ')


def _received_subject() -> str:
    return tr('（已报告，发出时未批准）', ' (reported, not approved when sent)')


def _received_line() -> str:
    """The line a notice at receipt always opens with, which a template cannot take out: what it says was true when it was sent; the state now is shown with the notice."""
    return tr('已报告，报告时还没批准（这条通知旁边显示的状态才是现在的状态）。', 'Reported, not approved when it was reported (the state shown with this notice is the current one).')


def _aggregates_readable(conn, english: str, conditions: list[dict], person: dict) -> bool:
    """Whether this person may read everything an aggregate condition read: the relation, every row of the other end and the column it measured. A notice that
    fired on it says something of those rows."""
    from ontology_poc_generator.object_relations import _relation_visible
    for c in conditions:
        if 'aggregate' not in c:
            continue
        found = _aggregate_ends(conn, english, c['aggregate']['relation'])
        rel = element_row(conn, f'relation:{c["aggregate"]["relation"]}')
        other = element_row(conn, type_id(found[1][1])) if found else None
        if (other is None or rel is None or not _relation_visible(conn, rel, person) or not _visible(conn, other, person) or restriction(conn, other['element_id'], person) is not None
                or (c['aggregate']['column'] and c['aggregate']['column'] in hidden_columns(conn, other['element_id'], person))):
            return False
    return True


# --- runs and deliveries (shared with watches.py) -----------------------------------------------------------------------------------------------------

def open_run(conn, kind: str, subject: str, record_id: int | None, trigger: str) -> int:
    ensure_schema(conn)
    return conn.execute('INSERT INTO notify_run(at, kind, subject, record_id, trigger, outcome) VALUES (?, ?, ?, ?, ?, ?)',
                        (now_text(), kind, subject, record_id, trigger, 'open')).lastrowid


def close_run(conn, run_id: int, outcome: str | None = None, reason: str | None = None, detail: dict | None = None) -> str:
    """Set the run's outcome (by default: sent when anyone was told or an e-mail queued, else nobody)."""
    if outcome is None:
        reached = conn.execute("SELECT COUNT(*) FROM notify_delivery WHERE run_id = ? AND outcome IN ('sent', 'queued', 'sending')", (run_id,)).fetchone()[0]
        outcome = 'sent' if reached else 'nobody'
    conn.execute('UPDATE notify_run SET outcome = ?, reason = ?, detail_json = ? WHERE id = ?', (outcome, reason, json.dumps(detail, ensure_ascii=False) if detail is not None else None, run_id))
    return outcome


def skip(conn, run_id: int, user_id: int, reason: str, channel: str | None = None) -> None:
    conn.execute("INSERT INTO notify_delivery(run_id, user_id, channel, outcome, reason, at) VALUES (?, ?, ?, 'skipped', ?, ?)", (run_id, user_id, channel, reason, now_text()))


def send(conn, run_id: int, person: dict, channel: str, name: str, record_id: int | None, text: str, subject: str, email_text: str | None = None,
         page: str | None = None, columns: list[str] | None = None, run: int | None = None) -> int:
    """Tell one person on the channel(s): an in-app notice (named `name`: an action's name, or watch:<id>), and/or an e-mail queued to their address. 1 when
    anything reached them or was queued for them. A template's notice sends its own e-mail text and HTML part, and records the properties it inserted (`columns`)."""
    reached = 0
    shown = json.dumps(columns, ensure_ascii=False) if columns is not None else None
    if channel in ('in_app', 'both'):
        conn.execute('INSERT INTO notice(user_id, at, action_name, record_id, text, run_id) VALUES (?, ?, ?, ?, ?, ?)', (person['id'], now_text(), name, record_id, text, run))
        conn.execute("INSERT INTO notify_delivery(run_id, user_id, channel, outcome, columns_json, at) VALUES (?, ?, 'in_app', 'sent', ?, ?)", (run_id, person['id'], shown, now_text()))
        reached = 1
    if channel in ('email', 'both'):
        address = notice_email.address_of((person.get('attrs') or {}).get(notice_email.EMAIL_ATTR))
        if address is None:
            skip(conn, run_id, person['id'], 'no_address', 'email')
        elif not notice_email.ready(conn):
            skip(conn, run_id, person['id'], 'no_mail_server', 'email')
        else:
            conn.execute("INSERT INTO notify_delivery(run_id, user_id, channel, outcome, address, subject, text, html, columns_json, at) VALUES (?, ?, 'email', 'queued', ?, ?, ?, ?, ?, ?)",
                         (run_id, person['id'], address, subject, (email_text if email_text is not None else text).replace(NOTICE_SEPARATOR, '\n\n'), page, shown, now_text()))
            reached = 1
    return reached


REACHED = ('sent', 'nobody')   # a run's outcomes that say whether anyone was reached (close_run); the others say whether a condition held


def _unseen(conn, run_id: int, user: dict | None) -> set[int]:
    """The deliveries of a run that inserted a property kept from this person: not there for them (not counted, not listed, not numbered)."""
    if user is None or not _migrated(conn):
        return set()
    row = conn.execute('SELECT subject FROM notify_run WHERE id = ?', (run_id,)).fetchone()
    action = element_row(conn, row[0]) if row else None
    type_element = type_id(_content(action)['type']) if action is not None and action.get('content_json') else None
    kept = hidden_columns(conn, type_element, user) if type_element else set()
    if not kept:
        return set()
    return {i for i, c in conn.execute('SELECT id, columns_json FROM notify_delivery WHERE run_id = ? AND columns_json IS NOT NULL', (run_id,)) if kept & set(json.loads(c))}


def _every_delivery_unseen(conn, run_id: int, user: dict | None) -> bool:
    unseen = _unseen(conn, run_id, user)
    if not unseen:
        return False
    return conn.execute('SELECT COUNT(*) FROM notify_delivery WHERE run_id = ? AND outcome != ?', (run_id, 'skipped')).fetchone()[0] == len(unseen)


def run_counts(conn, run_id: int, user: dict | None = None) -> dict:
    """What one run did, as this person may count it: a delivery that inserted a property kept from them is left out (no `user`: all)."""
    counts = {'in_app_sent': 0, 'email_sent': 0, 'email_failed': 0, 'email_queued': 0, **{f'skipped_{r}': 0 for r in SKIP_REASONS}}
    unseen = _unseen(conn, run_id, user)
    for channel, outcome, reason, n in conn.execute(f'SELECT channel, outcome, reason, COUNT(*) FROM notify_delivery WHERE run_id = ? {"AND id NOT IN (%s)" % ",".join("?" * len(unseen)) if unseen else ""} GROUP BY channel, outcome, reason',
                                                    (run_id, *sorted(unseen))):
        if outcome == 'skipped':
            counts[f'skipped_{reason}'] = counts.get(f'skipped_{reason}', 0) + n
        elif channel == 'in_app':
            counts['in_app_sent'] += n
        else:
            counts['email_sent' if outcome == 'sent' else 'email_failed' if outcome == 'failed' else 'email_queued'] += n
    return counts


def _log_run(conn, element_id: str, record_id: int | None, run_id: int, outcome: str, reason: str | None) -> None:
    """The run in the action's log, as an action line about the record (object_types.log_entries: read only by whoever may read the row). It says that the run
    happened, not what came of it: an outcome tells whether a condition held, which says something of what the condition reads (notify_view shows it to whoever
    may read that)."""
    text = tr(f'#{record_id} 的通知已处理（第 {run_id} 次）', f'Notices for #{record_id} worked out (run {run_id})')   # in the language being spoken, as the action's other log lines
    log_line(conn, 'system', element_id, 'action_notified', None, {'record': record_id, 'run': run_id, 'text': text}, user_id=None)


def _migrated(conn) -> bool:
    """Whether a workspace file has the delivery columns of retries (a read of one made before them shows no tries until a write or the sender moves it)."""
    return any(row[1] == 'tries' for row in conn.execute('PRAGMA table_info(notify_delivery)'))


def action_runs(conn, action_row: dict, user: dict | None) -> list[dict]:
    """The last RUNS_SHOWN notice runs of an action this person may read (a run about a row a rule keeps from them is not shown). A test send is shown to the
    person who made it only. Each run lists its e-mails with every try (`deliveries`), to whoever reads the counts."""
    from ontology_poc_generator.object_types import _action_line_readable
    out = []
    if not has_schema(conn):
        return out
    english = _content(action_row)['type']
    told = counts_readable(conn, english, spec_of(conn, action_row['element_id']), user)   # how many it reached: only to who reads every row they were found over
    people = {u['id']: u for u in list_users(conn)}
    caches: dict = {}
    for run_id, at, record_id, outcome, reason, detail, trigger in conn.execute(   # another person's test send is not a run of this person's, before the limit counts it
            "SELECT id, at, record_id, outcome, reason, detail_json, trigger FROM notify_run WHERE kind = 'action' AND subject = ? "
            "AND (detail_json IS NULL OR json_extract(detail_json, '$.test') IS NOT 1 OR json_extract(detail_json, '$.by') IS ?) ORDER BY id DESC LIMIT ?",
            (action_row['element_id'], user.get('id') if user else None, MAX_SCANNED)):
        if len(out) >= RUNS_SHOWN:   # the limit counts the runs this person is shown, not the ones skipped for them
            break
        info = json.loads(detail) if detail else {}
        test = bool(info.get('test'))
        if test and (user is None or info.get('by') != user.get('id')):
            continue
        if _every_delivery_unseen(conn, run_id, user):   # all it sent says what this person may not read: no run for them
            continue
        if test or _action_line_readable(conn, action_row['element_id'], {'record': record_id}, user):
            doubled = info.get('doubled') or []
            seen = [f for f in doubled if user is None or _aggregates_readable(conn, english, [{'aggregate': {'relation': f['relation'], 'column': f['column']}}], user)]   # what it says of the far rows: to whoever may read them all
            shown = outcome if told or test or outcome not in REACHED else None   # sent or nobody says whether anyone was reached: as the counts, only to who reads what they were found over
            out.append({'id': run_id, 'at': at, 'record': record_id, 'trigger': trigger or 'approved', 'outcome': shown, 'reason': reason, **({'counts': run_counts(conn, run_id, user)} if told or test else {}),
                        **({'doubled': seen} if seen else {}), **({'test': True} if test else {}),
                        **({'deliveries': _deliveries(conn, run_id, action_row, user, people, caches)} if (told or test) and _migrated(conn) else {})})
    return out


def _handle(conn, run_id: int, delivery_id: int, user: dict | None = None) -> str:
    """What a page calls an e-mail of a run: "<run>.<its place among the run's e-mails>". Not the row's own number, which counts every delivery of the workspace, and so
    every one to a person or about a row this reader cannot see."""
    unseen = _unseen(conn, run_id, user)   # numbered over what this person sees: a gap would say something was left out
    place = sum(1 for (i,) in conn.execute("SELECT id FROM notify_delivery WHERE run_id = ? AND channel = 'email' AND outcome != 'skipped' AND id <= ? ORDER BY id", (run_id, delivery_id)) if i not in unseen)
    return f'{run_id}.{place}'


def _delivery_of(conn, handle, user: dict | None = None) -> int | None:
    """The row of a handle (_handle), or None when there is no such e-mail."""
    found = re.fullmatch(r'([1-9][0-9]{0,15})\.([1-9][0-9]{0,6})', handle) if isinstance(handle, str) else None
    if found is None:
        return None
    unseen = _unseen(conn, int(found[1]), user)
    seen = [i for (i,) in conn.execute("SELECT id FROM notify_delivery WHERE run_id = ? AND channel = 'email' AND outcome != 'skipped' ORDER BY id", (int(found[1]),)) if i not in unseen]
    place = int(found[2]) - 1
    return seen[place] if place < len(seen) else None


def _deliveries(conn, run_id: int, action_row: dict, user: dict | None, people: dict, caches: dict) -> list[dict]:
    """The e-mails of one run, each with every try, and whether this person may send it again."""
    out = []
    kept = hidden_columns(conn, type_id(_content(action_row)['type']), user) if user is not None else set()
    for d in conn.execute("SELECT id, user_id, outcome, reason, smtp_status, at, tries, resend_of, columns_json FROM notify_delivery WHERE run_id = ? AND channel = 'email' AND outcome != 'skipped' ORDER BY id LIMIT ?",
                          (run_id, MAX_SCANNED)).fetchall():
        if kept & set(json.loads(d[8] or '[]')):   # it says what this person may not read: not there for them
            continue
        if len(out) >= RUNS_SHOWN:   # the limit counts what they are shown
            break
        who = people.get(d[1])
        out.append({'id': _handle(conn, run_id, d[0], user), 'user': who['display_name'] if who else f'#{d[1]}', 'outcome': d[2], 'reason': d[3] if d[2] in ('failed', 'queued') else None, 'status': d[4], 'at': d[5],
                    'resend_of': _handle(conn, run_id, d[7], user) if d[7] else None, 'can_resend': _resend_problem(conn, d[0], action_row, user, people, caches) is None,
                    'tries': [{'attempt': n, 'at': when, 'outcome': result, 'reason': why, 'status': code}
                              for n, when, result, why, code in conn.execute('SELECT attempt, at, outcome, reason, smtp_status FROM notify_attempt WHERE delivery_id = ? ORDER BY attempt', (d[0],))]})
    return out


def aggregate_relations(conn, english: str, user: dict | None) -> list[dict]:
    """The relations an aggregate condition of this type's action may walk, with the number columns at their other end, as this person may see them."""
    out = []
    for (element_id,) in conn.execute("SELECT element_id FROM element_state WHERE element_id LIKE 'relation:%' ORDER BY element_id").fetchall():
        relation = _content(element_row(conn, element_id))
        found = _aggregate_ends(conn, english, relation['english_name'])
        if not found:
            continue
        try:
            other = _content(whole_type_row(conn, found[1][1], user))
        except TypeRefused:
            continue
        if restriction(conn, type_id(found[1][1]), user) is not None:   # an aggregate reads every row there: not for someone a row rule limits on it
            continue
        out.append({'relation': relation['english_name'], 'name': relation['name'], 'other_type': other['english_name'], 'other_name': other['name'],
                    'columns': [{'column': p['column'], 'name': p['name'], 'type': p['type']} for p in other['properties'] if p['type'] in ('integer', 'decimal') and not p.get('enum')]})
    return out


def condition_readable(conn, english: str, condition: dict, user: dict | None) -> bool:
    """Whether this person may read everything a condition reads: the type and its column, or for an aggregate the relation, the other end's column and every
    row there. Only then are the condition, and whether it held on a run, shown to them."""
    if 'aggregate' in condition:
        return _aggregates_readable(conn, english, [condition], user)
    type_row = element_row(conn, type_id(english))
    return type_row is not None and _visible(conn, type_row, user) and condition.get('column') not in hidden_columns(conn, type_row['element_id'], user)


def conditions_readable(conn, english: str, conditions: list[dict], user: dict | None) -> bool:
    return all(condition_readable(conn, english, c, user) for c in conditions)


def _via_readable(conn, english: str, recipients: list[dict], person: dict | None) -> bool:
    """Whether this person may read everything a recipient found through a relation was found over: the relation, every row of the other end and the column
    matched. How many a run reached says something of those rows (security review of be66b118)."""
    from ontology_poc_generator.object_relations import _relation_visible
    for r in recipients:
        if r.get('kind') != 'via':
            continue
        relation = _relation(conn, r.get('relation'))
        ends = _other_end(relation, english) if relation else None
        if ends is None:   # a relation edited or gone: nobody is found through it
            continue
        rel, other = element_row(conn, f'relation:{relation["english_name"]}'), element_row(conn, type_id(ends[1]))
        if (rel is None or other is None or not _relation_visible(conn, rel, person) or not _visible(conn, other, person) or restriction(conn, other['element_id'], person) is not None
                or r.get('column') in hidden_columns(conn, other['element_id'], person)):
            return False
    return True


def counts_readable(conn, english: str, spec: dict, person: dict | None) -> bool:
    """Whether this person may be told how many a notice reached: they read what its conditions read (conditions_readable) and everything a recipient found
    through a relation was found over (_via_readable)."""
    return conditions_readable(conn, english, spec['conditions'], person) and _via_readable(conn, english, spec['recipients'], person)


def email_queued(conn, record_id: int, trigger: str = 'approved') -> int:
    """How many e-mails the notice of this record queued at this trigger (the approval's by default: a notice at receipt is a run of its own)."""
    if not has_schema(conn):
        return 0
    return conn.execute("SELECT COUNT(*) FROM notify_delivery d JOIN notify_run r ON r.id = d.run_id WHERE r.kind = 'action' AND r.record_id = ? AND d.channel = 'email' "
                        "AND d.outcome = 'queued' AND COALESCE(r.trigger, 'approved') = ?", (record_id, trigger)).fetchone()[0]


def notify_line_readable(conn, element_id: str, after: dict, user: dict | None) -> bool:
    """Whether a notify_changed log line may be shown as written: every condition it names is one this person may read."""
    action = element_row(conn, element_id)
    english = _content(action)['type'] if action is not None and action.get('content_json') else None
    return english is not None and conditions_readable(conn, english, after.get('conditions') or [], user)


def notify_view(conn, action_row: dict, user: dict | None) -> dict:
    """What the action page shows of its notice: who, how, when, whether e-mail is set up, and the last runs. A condition this person may not read is shown as
    "a condition you can't see"; while any is, no run's outcome is shown either."""
    spec = spec_of(conn, action_row['element_id'])
    english = _content(action_row)['type']
    readable = [condition_readable(conn, english, c, user) for c in spec['conditions']]
    said = condition_lines(conn, english, spec['conditions'])
    hidden = not all(readable)
    t = _content(element_row(conn, type_id(english)))
    kept = hidden_columns(conn, type_id(english), user) if user is not None else set()
    template_shown = template_readable(conn, english, [spec['template']], user)
    return {'recipients': spec['recipients'], 'lines': lines(conn, spec['recipients'], english), 'channel': spec['channel'], 'when': spec['when'],
            'template': (spec['template'] if template_shown else {'hidden': True}) if spec['template'] else None,
            'placeholders': {'properties': [{'column': p['column'], 'name': p.get('name') or p['column']} for p in t['properties'] if p['column'] not in kept], 'fixed': list(FIXED_PLACEHOLDERS)},
            'conditions': [c if ok else {'hidden': True} for c, ok in zip(spec['conditions'], readable)],
            'condition_lines': [line if ok else tr('一个你看不到的条件', "a condition you can't see") for line, ok in zip(said, readable)], 'conditions_hidden': hidden,
            'email_ready': notice_email.ready(conn), 'aggregate_relations': aggregate_relations(conn, english, user), 'runs': [] if hidden else action_runs(conn, action_row, user)}


def _still_readable(conn, record_id: int | None, user: dict, cache: dict | None = None) -> bool:
    """Whether this person may still read what a notice quotes: the action (its columns not kept from them), its type, and the object's row as it is now (a row rule
    added since keeps it from them: not shown). A notice whose record or action is gone is not shown either."""
    cache = {} if cache is None else cache
    rec = conn.execute('SELECT action_id, type_id, dataset, key_json, op, steps_json FROM action_record WHERE id = ?', (record_id,)).fetchone() if record_id is not None else None
    action, type_row = (element_row(conn, rec[0]), element_row(conn, rec[1])) if rec else (None, None)
    if action is None or type_row is None or not _visible(conn, type_row, user) or reads_hidden(conn, rec[0], user, _content(action)):
        return False
    if rec[4] == 'chain':   # a chain's notice quotes every object its steps reached: shown while the person may still read them all
        from ontology_poc_generator.object_actions import chain_readable   # object_actions tells people through this module
        if not rec[5] or not chain_readable(conn, json.loads(rec[5])['steps'], user):
            return False
    if type_row['element_id'] not in cache:   # once per type in one listing: the limit and the rows it keeps, by key
        limit = restriction(conn, type_row['element_id'], user)
        dataset = current_dataset(conn, rec[2]) if limit is not None else None
        key = _content(type_row)['key']
        reading = reader_rows.reader_of(conn, user).limit(conn, dataset['name']) if dataset else None   # the rows this person reads (reader_rows), key columns included
        kept = {tuple(_canonical(r.get(c)) for c in key) for r in each_record(conn, dataset, reader_rows.reader_marker(dataset, reading)) if keeps(r, reading.clauses)} if dataset else set()
        cache[type_row['element_id']] = (limit, key, kept)
    limit, key, kept = cache[type_row['element_id']]
    if limit is None:
        return True
    wanted = json.loads(rec[3])
    return tuple(_canonical(wanted.get(c)) for c in key) in kept


def _inserted_readable(conn, record_id: int, user: dict, cache: dict, run: int | None = None) -> bool:
    """Whether this person may still read every property the notice about this record inserted (its in-app delivery's columns_json): one kept from them since
    takes the notice with it, as an e-mail is not sent again for it (_resend_problem). A notice of one run (`run`) is read by that run's columns only: a record told
    at receipt and again at approval has two runs, and what one inserted says nothing of the other."""
    if not has_schema(conn) or not _migrated(conn):
        return True
    rec = conn.execute('SELECT type_id FROM action_record WHERE id = ?', (record_id,)).fetchone()
    if rec is None:
        return True
    if ('hidden', rec[0]) not in cache:
        cache[('hidden', rec[0])] = hidden_columns(conn, rec[0], user)
    kept = cache[('hidden', rec[0])]
    if not kept:
        return True
    return not any(set(json.loads(c)) & kept for (c,) in conn.execute(
        "SELECT d.columns_json FROM notify_delivery d JOIN notify_run r ON r.id = d.run_id WHERE r.record_id = ? AND r.kind = 'action' AND d.user_id = ? AND d.channel = 'in_app' AND d.columns_json IS NOT NULL"
        + (' AND r.id = ?' if run is not None else ''), (record_id, user['id']) + ((run,) if run is not None else ())))


def _received_state(conn, run: int | None, record_id: int) -> dict:
    """A notice told at receipt carries the record's state as it is now (pending, approved, rejected ...), so a later decision is on the same line."""
    if run is None or not has_schema(conn):
        return {}
    told = conn.execute('SELECT trigger FROM notify_run WHERE id = ?', (run,)).fetchone()
    if told is None or told[0] != 'received':
        return {}
    state = conn.execute('SELECT state FROM action_record WHERE id = ?', (record_id,)).fetchone()
    return {} if state is None else {'trigger': 'received', 'state': state[0]}


def _object_link(conn, record_id: int, cache: dict) -> dict:
    """{'link': {label, type, q}} for a notice whose action's template has a link button, else nothing: where the button goes (the object on its type's objects tab)."""
    rec = conn.execute('SELECT action_id, type_id, key_json FROM action_record WHERE id = ?', (record_id,)).fetchone()
    if rec is None:
        return {}
    spec = cache.setdefault(('spec', rec[0]), spec_of(conn, rec[0]))
    link = (spec['template'] or {}).get('link')
    if not link:
        return {}
    key = json.loads(rec[2])
    return {'link': {'label': link['label'], 'type': rec[1][len(TYPE_PREFIX):], 'q': ' '.join(_plain(v) for v in key.values())}}


def list_notices(conn, user: dict | None) -> dict:
    """This person's notices, newest first (the last LISTED that they may still read), and how many of those are unread. Each is checked again as it is read:
    access taken away since (the type, a column, a row rule) takes the notice with it."""
    if user is None or user.get('id') is None:
        return {'notices': [], 'unread': 0}
    rows = conn.execute('SELECT id, at, action_name, record_id, text, read_at, run_id FROM notice WHERE user_id = ? ORDER BY id DESC LIMIT ?', (user['id'], LISTED)).fetchall()
    cache: dict = {}
    shown = []
    for i, at, a, r, t, read, run in rows:
        if r is None and a.startswith('watch:'):   # a watcher's: shown while the person may still read what it watches
            from ontology_poc_generator.watches import notice_link   # watches reads this module
            watch = notice_link(conn, a, user)
            if watch is not None:
                shown.append({'id': i, 'at': at, 'action': None, 'record': None, 'text': in_language(t), 'read': read is not None, 'watch': watch})
        elif r is None and a.startswith('askrun:'):   # a question run in the background has ended: told to its asker, with the answer to open while it is still theirs to read
            from ontology_poc_generator.ask_tasks import notice_link as ask_link   # ask_tasks reads workspace_questions
            ran = ask_link(conn, a, user)
            if ran is not None:
                shown.append({'id': i, 'at': at, 'action': None, 'record': None, 'text': in_language(t), 'read': read is not None, 'ask': ran})
        elif r is None and a.startswith('asksched:'):   # a scheduled question's or board's: shown while the person may still read what it repeats
            from ontology_poc_generator.ask_schedules import notice_link   # ask_schedules reads this module
            schedule = notice_link(conn, a, user, i)
            if schedule is not None:
                shown.append({'id': i, 'at': at, 'action': None, 'record': None, 'text': in_language(t), 'read': read is not None, 'schedule': schedule})
        elif r is None:   # a definition that went back: action_name holds its id
            definition = _definition_link(conn, a, user)
            if definition is not None:
                shown.append({'id': i, 'at': at, 'action': None, 'record': None, 'text': in_language(t), 'read': read is not None, 'definition': definition})
        elif _still_readable(conn, r, user, cache) and _inserted_readable(conn, r, user, cache, run):
            shown.append({'id': i, 'at': at, 'action': a, 'record': r, 'text': in_language(t), 'read': read is not None, **_object_link(conn, r, cache), **_received_state(conn, run, r)})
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
    a rule item the walk reaches, or confirmed it last, and may see it, the walk's touched items, siblings and referrers on those items, the conflict pairs
    with one of them whose two items they may see, and the copies among those items, naming only the changed items they may see too, at most
    change_walk.COPIES_LISTED with the rest counted (a packet of copies only is sent: it is how a confirmer of a copy in another document hears of it); in the walk's own words, so a packet is a part of the walk. By name; with `ids`, with the account
    too."""
    from ontology_poc_generator import change_walk, rule_items   # they read this module's neighbours
    people = [p for p in list_users(conn) if not p['disabled'] and p['role'] in ('builder', 'admin')]
    reached = ({t['id'] for t in walk['touched']} | {s['item'] for s in walk['siblings']} | {r['id'] for r in walk['referrers']}
               | {i for k in ('added', 'removed') for c in walk['conflicts'][k] for i in c['items']} | {c['id'] for c in walk.get('copies') or []})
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
                  'conflicts': {k: [c for c in walk['conflicts'][k] if set(c['items']) & own and set(c['items']) <= seen] for k in ('added', 'removed')},
                  'copies': []}
        packet['copies'], packet['copies_more'], packet['copy_items'] = change_walk.copy_listing(walk.get('copies') or [], mine=own, seen=seen)   # capped, the rest counted
        if packet['touched'] or packet['siblings'] or packet['referrers'] or any(packet['conflicts'].values()) or packet['copies']:
            out.append(packet)
    return out


def _packet_text(name: str, changes: int, packet: dict) -> str:
    t, s, r = len(packet['touched']), len(packet['siblings']), len(packet['referrers'])
    c = sum(item.get('label') == 'clause_changed' for item in packet['touched'])
    a, d = len(packet['conflicts']['added']), len(packet['conflicts']['removed'])
    k = packet.get('copy_items') or 0   # every item of theirs that may copy, listed or not
    copied = tr(f'你有 {k} 条条目可能照抄了改动条款的旧值，二者之间没有引用：请逐条核对。',
                f' {k} of your items may copy an old value of a changed clause, with no reference between them: check each.') if k else ''   # none: today's text, byte for byte
    return tr(f'《{name}》有了新版本：{changes} 条编号条款改了。和你有关的：{t} 条规则条目退回再看，其中 {c} 条引用的条款改了（先看这些），其余条款原文没变、文档在它周围变了，再次确认前先看它周围改了什么；'
              f'{s} 个条件的反例可能翻转，{r} 条条目引用或链接到改了的条目，冲突对新增 {a}、消失 {d}。',
              f'"{name}" has a new version: {changes} numbered clauses changed. For you: {t} rule items were sent back for another look, {c} of them with their '
              f'clause changed (look at these first), the rest with their clause unchanged and the document changed around it (check what changed around it before confirming again); {s} conditions whose negative may '
              f'flip, {r} items refer or link to a changed one, conflict pairs +{a} / -{d}.') + copied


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


# --- preview, test send and resend --------------------------------------------------------------------------------------------------------------------

def _person(conn, user: dict | None) -> dict:
    """This person's own account, as the people notices go to are read (their attributes, their address): never a token's."""
    if user is None or user.get('token_id') is not None:
        raise TypeRefused(tr('通知文字的预览、试发和重发要由本人登录页面来做，令牌不能做', 'Previewing, test-sending and resending a notice are done by a person signed in to the page, not by a token'), 403)
    found = next((u for u in list_users(conn) if u['id'] == user.get('id')), None)
    if found is None:
        raise TypeRefused(tr('没有这个账号', 'There is no such account'), 403)
    return found


def _rendered(conn, payload: dict, user: dict | None, person: dict):
    """(action row, content, type, spec, template, the chosen row, its rendering for this person): the template of the request, or the saved one, filled for the
    object they chose, under their own access."""
    from ontology_poc_generator.object_actions import _action_row
    from ontology_poc_generator.writeback import _chosen_row   # the row a person may read, picked by its key, as a test send of a write-back picks it
    row = _action_row(conn, payload.get('action'), user)
    content = _content(row)
    spec = spec_of(conn, row['element_id'])
    full = _content(element_row(conn, type_id(content['type'])))
    seen = {**full, 'properties': [p for p in full['properties'] if p['column'] not in hidden_columns(conn, type_id(content['type']), user)]}   # a draft names only what its writer sees
    template = _check_template(seen, payload['template']) if payload.get('template') is not None else spec['template']
    if template is None:
        raise TypeRefused(tr('这个通知还没有写文字', 'This notice has no text yet'), 409)
    t, found, _ = _chosen_row(conn, content, payload, user)
    name = person['display_name']
    made = render(t, template, found, hidden_columns(conn, type_id(content['type']), user), name, name)   # a preview and a test name the reader as both: they are the only person in it
    return row, content, t, spec, template, found, made


def preview(conn, payload: dict, who: str | None, user: dict | None) -> dict:
    """{action, key, template?}: the text for the object the key names, filled as this person would read it (a property kept from them blank, and not
    a count). The template is the one sent, or the saved one. Nothing is written."""
    person = _person(conn, user)
    _, content, t, _, template, found, made = _rendered(conn, payload, user, person)
    return {'subject': made['subject'], 'body': made['body'], 'link': link_of(template, content['type'], t, found)}   # no count of what was kept from this person: that is kept from them too


def test_send(conn, payload: dict, who: str | None, user: dict | None) -> dict:
    """{action, key}: send the saved template, filled for the object the key names, by e-mail to this person only, marked as a test (the subject begins [Test]).
    Needs a mail server and an address of their own; the sender sends it, with the same tries as any e-mail."""
    person = _person(conn, user)
    from ontology_poc_generator.object_actions import _action_row
    saved = spec_of(conn, _action_row(conn, payload.get('action'), user)['element_id'])['template']
    if saved is None:
        raise TypeRefused(tr('这个通知还没有写文字，先保存再试发', 'This notice has no text yet: save it before a test send'), 409)
    address = notice_email.address_of((person.get('attrs') or {}).get(notice_email.EMAIL_ATTR))
    if address is None:
        raise TypeRefused(tr('你自己还没有邮箱地址，试发要发到你自己', 'You have no e-mail address of your own, and a test goes to you'), 409)
    if not notice_email.ready(conn):
        raise TypeRefused(tr('还没有设置邮件服务器', 'No mail server is set up'), 409)
    row, content, t, _, template, found, made = _rendered(conn, {**payload, 'template': None}, user, person)
    link = _link_line(link_of(template, content['type'], t, found))
    mail = made['body'] + (('\n\n' if made['body'] else '') + link if link else '')
    subject = f'[Test] {made["subject"]}'
    conn.execute('BEGIN IMMEDIATE')
    try:
        run_id = open_run(conn, 'action', row['element_id'], None, 'test')
        delivery = conn.execute("INSERT INTO notify_delivery(run_id, user_id, channel, outcome, address, subject, text, html, columns_json, at) VALUES (?, ?, 'email', 'queued', ?, ?, ?, ?, ?, ?)",
                                (run_id, person['id'], address, subject, mail, notice_email.html_of(subject, made['body'], link), json.dumps(made['columns'], ensure_ascii=False), now_text())).lastrowid
        close_run(conn, run_id, detail={'test': True, 'by': person['id']})
        log_line(conn, who or tr('未署名', 'unsigned'), row['element_id'], 'notify_test', after={'delivery': delivery, 'summary': tr('给自己试发了一封通知邮件', 'Sent a test notice e-mail to themself')})
        conn.execute('COMMIT')
    except BaseException:
        conn.execute('ROLLBACK')
        raise
    notice_email.wake(conn)
    return {'delivery': _handle(conn, run_id, delivery, user), 'state': 'queued'}


def _resend_problem(conn, delivery_id: int, action_row: dict, user: dict | None, people: dict, caches: dict) -> tuple[int, str] | None:
    """Why this e-mail cannot be sent again by this person: (status, words), or None when it can. A person, not a token; an e-mail of this action that went or
    failed, not a test and not one still on its way; to a person who is active, has an address and may still read what it says (the properties it inserted and the
    object's row)."""
    if user is None or user.get('token_id') is not None or user.get('role') == 'viewer':
        return 403, tr('只有能改这个行为的人可以重发', 'Only a person who may edit the action can send it again')
    d = conn.execute("SELECT d.outcome, d.user_id, d.columns_json, d.subject, d.text, d.html, r.record_id, r.detail_json, r.subject FROM notify_delivery d JOIN notify_run r ON r.id = d.run_id "
                     "WHERE d.id = ? AND d.channel = 'email' AND r.kind = 'action'", (delivery_id,)).fetchone()
    if d is None or d[8] != action_row['element_id']:
        return 404, tr('没有这封邮件', 'There is no such e-mail')
    if not notice_email.ready(conn):
        return 409, tr('还没有设置邮件服务器', 'No mail server is set up')
    if (json.loads(d[7]) if d[7] else {}).get('test'):
        return 409, tr('试发不重发：再试发一次', 'A test is not sent again: test again')
    if d[0] not in ('sent', 'failed'):
        return 409, tr('这封邮件还没有结束', 'This e-mail has not finished yet')
    who = people.get(d[1])
    if who is None or who['disabled']:
        return 409, tr('这个人已停用', 'This person is disabled')
    if notice_email.address_of((who.get('attrs') or {}).get(notice_email.EMAIL_ATTR)) is None:
        return 409, tr('这个人没有邮箱地址', 'This person has no e-mail address')
    english = _content(action_row)['type']
    if hidden_columns(conn, type_id(english), who) & set(json.loads(d[2] or '[]')) or not _still_readable(conn, d[6], who, caches.setdefault(who['id'], {})):
        return 409, tr('这个人现在已经不能读这封邮件里的内容', 'This person may no longer read what this e-mail says')
    return None


def resend(conn, payload: dict, who: str | None, user: dict | None) -> dict:
    """{delivery}: send an e-mail of a run again: the same subject, text and HTML part, to the person's address now, recorded as a new delivery of the same run
    (`resend_of`) with its own tries. Refused as _resend_problem says. The sender sends it."""
    _person(conn, user)
    if has_schema(conn) and not _migrated(conn):   # a workspace made before the columns of retries and templates
        conn.execute('BEGIN IMMEDIATE')
        try:
            ensure_schema(conn)
            conn.execute('COMMIT')
        except BaseException:
            conn.execute('ROLLBACK')
            raise
    delivery_id = _delivery_of(conn, payload.get('delivery'), user) if has_schema(conn) else None
    if delivery_id is None:
        raise TypeRefused(tr('没有这封邮件', 'There is no such e-mail'), 404)
    found = conn.execute("SELECT r.subject, r.record_id, r.detail_json FROM notify_delivery d JOIN notify_run r ON r.id = d.run_id WHERE d.id = ? AND d.channel = 'email' AND r.kind = 'action'", (delivery_id,)).fetchone() if has_schema(conn) else None
    action = element_row(conn, found[0]) if found else None
    if action is None:
        raise TypeRefused(tr('没有这封邮件', 'There is no such e-mail'), 404)
    from ontology_poc_generator.object_actions import action_visible
    if not action_visible(conn, action, user):   # an action this person may not see: the same answer as no such e-mail
        raise TypeRefused(tr('没有这封邮件', 'There is no such e-mail'), 404)
    english = _content(action)['type']
    info = json.loads(found[2]) if found[2] else {}
    spec = spec_of(conn, action['element_id'])
    from ontology_poc_generator.object_types import _action_line_readable
    inserted = set(json.loads(conn.execute('SELECT columns_json FROM notify_delivery WHERE id = ?', (delivery_id,)).fetchone()[0] or '[]'))
    seen = not (inserted & hidden_columns(conn, type_id(english), user)) and ((info.get('by') == user.get('id')) if info.get('test')
                                                                           else (_action_line_readable(conn, action['element_id'], {'record': found[1]}, user) and conditions_readable(conn, english, spec['conditions'], user)))
    if not seen or not counts_readable(conn, english, spec, user):   # a run is shown only to who may read it (action_runs): any other is as if it were not there
        raise TypeRefused(tr('没有这封邮件', 'There is no such e-mail'), 404)
    people = {u['id']: u for u in list_users(conn)}
    problem = _resend_problem(conn, delivery_id, action, user, people, {})
    if problem is not None:
        raise TypeRefused(problem[1], problem[0])
    conn.execute('BEGIN IMMEDIATE')
    try:
        old = conn.execute('SELECT run_id, user_id, subject, text, html, columns_json FROM notify_delivery WHERE id = ?', (delivery_id,)).fetchone()
        address = notice_email.address_of((people[old[1]].get('attrs') or {}).get(notice_email.EMAIL_ATTR))
        made = conn.execute("INSERT INTO notify_delivery(run_id, user_id, channel, outcome, address, subject, text, html, columns_json, resend_of, at) VALUES (?, ?, 'email', 'queued', ?, ?, ?, ?, ?, ?, ?)",
                            (old[0], old[1], address, old[2], old[3], old[4], old[5], delivery_id, now_text())).lastrowid
        log_line(conn, who or tr('未署名', 'unsigned'), action['element_id'], 'notify_resend', after={'delivery': made, 'resend_of': delivery_id,
                                                                                                  'summary': tr('把一封通知邮件又发了一次', 'Sent a notice e-mail again')})
        conn.execute('COMMIT')
    except BaseException:
        conn.execute('ROLLBACK')
        raise
    notice_email.wake(conn)
    return {'delivery': _handle(conn, old[0], made, user), 'state': 'queued'}
