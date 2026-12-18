"""Actions: the one way a person changes data in the workspace. Four kinds, on one object type:
- edit (the default): change one or more properties of one object;
- create (R12a): add one object: its key and the properties the action names, every value checked against its property's type; a key that is already there is
  refused, never written over;
- delete (R12a): remove one object, with a reason. The whole row is kept on the request, so an undo puts the same row back. It reads every column of the row, so
  a person kept from one of them is not shown the action;
- chain (V2): ordered steps on one object (the root) and on what it reaches. A step sets properties of the root (set), edits every object reached from it through
  a relation (edit), or creates one object there (create: the relation's columns take the root's values); a step may copy a property of the root into the
  object it writes (copy). Up to MAX_STEPS steps, each on a dataset of its own and not on the root's (the root's own set step aside). Steps run in order:
  a later step reads the root as the set steps before it left it (a copy takes the value just set), and no step reads another dataset a step wrote. The chain reads every relation and type its steps reach (element_dep): it is confirmed once they all are, and goes to needs_look
  when one does. The notice and the write-back the action has come after the steps, on the same approval. See "Chains" below.

The definition is an element like the others (objaction:<name>, the name is the id and is fixed): a name, the kind, the type, the properties it writes, up to
MAX_CONDITIONS conditions the object has to meet (edit and delete: =, ≠, >, ≥, <, ≤ on numbers and dates, empty, not empty, one of; all must hold; the old single
`condition` reads as one "="), and optionally the people who may submit it. A person puts it forward (checked), another builder confirms it; it reads its
type and the meanings of the code columns it writes or tests (element_dep), so it goes to needs_look when one of them does. An edit that writes a property a row
rule on its type reads cannot be confirmed (row_rules says why); a create must make a row its submitter may read, a delete removes only one they may read. The
parameters are the written properties (a create's key first); one with confirmed meanings takes one of them (a code and its label), the others a value that
fits the property's type.

Running it makes a record, not a change. A builder submits {action, the object's key, a value for each property, a reason}; the record keeps the values the
object has now (before), the values asked for (after) and the version of the dataset it was read on, and waits in 待确认 for another builder, who approves or
rejects. The submitter can withdraw it; a record nobody decides in EXPIRE_DAYS expires. Records are never deleted: they end approved, rejected, withdrawn or
expired, and one whose data moved ends the way "needs_look" says (a person can reject it or the submitter withdraw it; a new submit starts again).
At approval nothing is written unless the dataset is still at the version the submitter read and the object still holds the before-values: otherwise the record
goes to needs_look ("数据在提交后变了") and the data is untouched. When it holds, the change is written as a new version of the dataset by key (the same update by
key an upload uses), with the action and the record on the version, and what stands on the dataset is rechecked as after an upload.

"Can read it" is checked at submit and at approval: the type is visible to the person and a row rule that names them keeps the object's row; a person who may
not read it is told there is no such object. The log is always on: every submit, approval, rejection, withdrawal, expiry, and every refused or failed attempt
(who, when, why, what was asked) is a line on the action's element, shown on the type's 日志 tab and the action's page.

Chains. A submit names the root by its key and gives a value for each property a step writes, as params {"<step>:<column>": value}; it checks every step as
the approval will run it (the objects each reaches, the values, what the submitter may read) and keeps the plan on the record (steps_json: the params, and for
each step the dataset version it read and each object's key with its values before and after). One approval runs the whole chain in one write (BEGIN
IMMEDIATE): each step is checked again on the data as it is then (the relation and the type still confirmed, the dataset still at the version the submit read,
every object one the approver may read and write) and written as a new version of its dataset; the first step that fails rolls the whole write back, so no
step is written, and the request goes to needs_look saying which step and why. A step that reaches a row the approver may not read is refused to them, with a
reason that names no row and no count, and the request stays pending for another builder. Each step written is one line on the action's log
('action_step': the objects' keys with their values before and after). A column holding what a model wrote keeps its mark on the version a step writes
(workspace_store.carry_model_marks), and a property a step copies from such a column is marked too (D36). The write-back is what it is for every action
(writeback.py): an HTTP request to an outside system, rendered from the root object as written, queued inside the approval's write (a write that rolls back
queues nothing) and sent by the service's sender after the commit; a send that fails is recorded on the send and logged, and never touches the data. The
notice is the same: in-app notices are rows of the same write, e-mails are queued in it and sent after the commit (notice_email). A chain's notice quotes every
step, so it goes only to a recipient who may read every object the steps reached (chain_readable), and is listed only while they still may; anyone else gets
no notice at all (skipped as no_access), since even a notice cut down to what they read would say the chain ran on rows kept from them. The write-back is
nobody's view: its body is the template the action's two people confirmed, rendered from the root object as written and the action's fields (writeback:
${row.<column>} of the root's type, never a column a column rule keeps from anyone, and ${action.*}); it can name nothing of a step. A token can neither submit
nor approve a chain (agent_requests; access.PERSON_ONLY_POSTS), and a chain cannot be undone in one request: its undo is the reverse changes, submitted anew.
"""
from __future__ import annotations

from ontology_poc_generator.lang import TrMap, tr
from ontology_poc_generator.name_text import keeping
from datetime import datetime, timedelta, timezone
import json

from ontology_poc_generator.accounts import get_user, list_users, two_person
from ontology_poc_generator import reader_rows, rights
from ontology_poc_generator.agent_requests import agent_of
from ontology_poc_generator.object_types import (
    edit_sends_back,
    keep_unsaid,
    ACTION_PREFIX, MAX_DESCRIPTION, MAX_NAME, TYPE_NAME, TypeRefused, _content, _edit_names, _state_view, _text, _type_row, _visible,
    element_row, enum_id, log_entries, recheck_after_write, type_id, whole_type_row, write_confirmation, write_elements)
from ontology_poc_generator.object_views import meaning_labels
from ontology_poc_generator.row_rules import conflict_with_actions, keeps, restriction
from ontology_poc_generator.type_access import hidden_columns, reads_hidden
from ontology_poc_generator.workspace_store import (
    _DECIMAL, _INTEGER, _canonical, _key_of, apply_upload, carry_model_marks, current_dataset, dataset_records, infer_type, log_line, model_written_columns, now_text,
    plan_upload, rows_with_key)
from ontology_poc_generator.rights import RightsRefused, withheld

EXPIRE_DAYS = 14
MAX_PROPERTIES = 5
MAX_CREATE_PROPERTIES = 20   # a create fills in an object: more of its properties than an edit changes at once
MAX_CONDITIONS = 5
MAX_IN = 20
MAX_SUBMITTERS = 20
MAX_REASON = 300
MAX_VALUE = 500   # a text value goes into the dataset, the pending record and the log
KINDS = ('edit', 'create', 'delete', 'chain')
KIND_WORD = TrMap({'edit': ('改', 'change'), 'create': ('新建', 'create'), 'delete': ('删除', 'delete'), 'chain': ('链', 'chain')})
MAX_STEPS = 5
MAX_CHAIN_OBJECTS = 200   # the objects one edit step may reach: each is kept on the record and on the step's log line
STEP_OPS = ('set', 'edit', 'create')
MAX_FORM_GROUPS = 5   # the form settings (stage 1.2): collapsible groups of parameters, extra parameters, a submit label and a message
MAX_FORM_EXTRA = 3
MAX_FORM_TEXT = 40
MAX_FORM_MESSAGE = 200
FORM_KEYS = ('groups', 'extra', 'submit_label', 'success_message')
ORDER_OPS = TrMap({'after': ('在…之后', 'after'), 'not_after': ('没有做过…', 'not after')})   # order between actions (row 27): another confirmed action of the same type, approved on this object
OPS = TrMap({'eq': ('是', 'is'), 'ne': ('不是', 'is not'), 'gt': ('大于', 'is greater than'), 'ge': ('大于等于', 'is at least'), 'lt': ('小于', 'is less than'), 'le': ('小于等于', 'is at most'), 'empty': ('为空', 'is empty'), 'not_empty': ('不为空', 'is not empty'), 'in': ('是…之一', 'is one of')})
ORDERED = ('gt', 'ge', 'lt', 'le')
NUMBER_TYPES = ('integer', 'decimal')
DATE_TYPES = ('date', 'datetime', 'month')
STATE_WORDS = TrMap({'proposed': ('还是模型的草稿', 'is still a model draft'), 'checked': ('还没有另一位确认', 'has not been confirmed by another person'), 'needs_look': ('需要再看', 'needs review'), 'rejected': ('被退回了', 'was sent back')})


def action_id(name: str) -> str:
    return f'{ACTION_PREFIX}{name}'


def kind_of(content: dict) -> str:
    """edit, create or delete: a definition written before R12a is an edit."""
    return content.get('kind') or 'edit'


def order_of(content: dict) -> list[dict]:
    """The definition's order between actions as [{op, action}]: 'after' (an approved request of that action on this object, not undone) or 'not_after'."""
    return content.get('order') or []


def conditions_of(content: dict) -> list[dict]:
    """The definition's conditions as [{column, op, value}]: the old single `condition` reads as one "="."""
    if content.get('conditions') is not None:
        return content['conditions']
    old = content.get('condition')
    return [{'column': old['column'], 'op': 'eq', 'value': old['value']}] if old else []


# --- the definition a person writes -------------------------------------------------------------------------------------------------------------------

def check_definition(conn, payload: dict, user: dict | None, name: str | None = None) -> dict:
    """The content of an action as a person wrote it: a name, its kind, a type this person may see, the properties it writes (not the key), its conditions and
    who may submit it. TypeRefused says what is wrong."""
    name = _text(payload.get('name') if name is None else name, tr('行为的名字', 'The action name'), MAX_NAME, field='name')
    description = _text(payload.get('description') or '', tr('说明', 'The description'), MAX_DESCRIPTION, required=False, prose=True, field='description')
    kind = payload.get('kind') or 'edit'
    if kind not in KINDS:
        raise TypeRefused(tr('kind 只能是 edit（改）、create（新建）、delete（删除）或 chain（链）', 'kind must be edit, create, delete or chain'))
    t = _content(whole_type_row(conn, payload.get('type'), user))
    if kind == 'chain':
        content = _check_chain(conn, payload, user, name, description, t)
        return _with_form(content, payload.get('form'), [f'{i}:{c}' for i, step in enumerate(content['steps'], 1) for c in step['properties']])
    columns = payload.get('properties')
    props = {p['column']: p for p in t['properties']}
    if kind == 'delete':
        if columns not in (None, []):
            raise TypeRefused(tr('删除行为不写要改的属性：删掉的是整个对象', 'A delete action does not list properties to change: it deletes the whole object'))
        columns = []
    else:
        most, least = (MAX_CREATE_PROPERTIES, 0) if kind == 'create' else (MAX_PROPERTIES, 1)
        if (not isinstance(columns, list) or not least <= len(columns) <= most or not all(isinstance(c, str) for c in columns)
                or len(set(columns)) != len(columns)):
            raise TypeRefused(tr(f'要选 {least} 到 {most} 个要{"填" if kind == "create" else "改"}的属性，不重复', f'Pick {least} to {most} properties to {"fill in" if kind == "create" else "change"}, without repeats'))
    for column in columns:
        if column not in props:
            raise TypeRefused(tr(f'“{column}”不是“{t["name"]}”的属性', f'"{column}" is not a property of "{t["name"]}"'))
        if column in t['key']:
            raise TypeRefused(tr(f'“{column}”是主键，行为不能改它：主键决定改的是哪一个对象', f'"{column}" is the key and an action cannot change it: the key decides which object is changed') if kind == 'edit' else tr(f'“{column}”是主键：新建时总要填，不用另外选', f'"{column}" is the key: it is always filled in when creating, so do not pick it'))
    for column in [*columns, *(t['key'] if kind == 'create' else [])]:
        if props[column]['enum'] and element_row(conn, enum_id(t['english_name'], column)) is None:
            raise TypeRefused(tr(f'“{column}”是代码列，先给它写含义：行为的参数要从含义里选', f'"{column}" is a code column. Write its meanings first: an action takes its values from the meanings'))
    raw = payload.get('conditions')
    if raw is None and payload.get('condition') is not None:   # the old form: one "property = value"
        old = payload['condition']
        raw = [{'column': old.get('column'), 'op': 'eq', 'value': old.get('value')}] if isinstance(old, dict) else old
    conditions, order = _check_conditions(conn, t, props, raw, user, name)
    if kind == 'create' and (conditions or order):
        raise TypeRefused(tr('新建行为不能设条件：要新建的对象还不存在，没有可以检查的值', 'A create action cannot have conditions: the object to create does not exist yet, so there is no value to check'))
    if kind == 'edit':
        clash = conflict_with_actions(conn, type_id(t['english_name']), columns)
        if clash:
            raise TypeRefused(clash, 409)
    choices = _check_choices(conn, payload.get('choices'), columns, props, user)
    submitters = _check_submitters(conn, payload.get('submitters'))
    content = {'name': name, 'description': description, 'kind': kind, 'type': t['english_name'], 'properties': list(columns), 'conditions': conditions,
               **({'order': order} if order else {}), **({'choices': choices} if choices else {}), **({'submitters': submitters} if submitters else {})}
    return _with_form(content, payload.get('form'), [*(t['key'] if kind == 'create' else []), *columns])


def _form_line(value, label: str, most: int, required: bool = True) -> str:
    text = value.strip() if isinstance(value, str) else ''
    if (required and not text) or len(text) > most or '\n' in text or '\r' in text or (value is not None and not isinstance(value, str)):
        raise TypeRefused(tr(f'{label}要写 {1 if required else 0} 到 {most} 个字，不能换行', f'{label} must be {1 if required else 0} to {most} characters, on one line'))
    return text


def check_form(raw, columns: list[str]) -> dict:
    """The form settings of an action as a person wrote them: {groups: [{title, columns, open}], extra: [{label, required}], submit_label, success_message}. A group
    names parameters of the action (`columns`: the columns it asks for; a chain's are "<step>:<column>"), each in one group at most; the extra parameters are
    inputs a person fills in beside the values (the page keeps them with the reason). {} for none. TypeRefused says what is wrong."""
    if raw in (None, {}):
        return {}
    if not isinstance(raw, dict) or set(raw) - set(FORM_KEYS):
        raise TypeRefused(tr('表单设置要写成 {groups, extra, submit_label, success_message}', 'The form settings must be {groups, extra, submit_label, success_message}'))
    out: dict = {}
    groups = raw.get('groups', [])
    if not isinstance(groups, list) or len(groups) > MAX_FORM_GROUPS or not all(isinstance(g, dict) for g in groups):
        raise TypeRefused(tr(f'参数分组最多 {MAX_FORM_GROUPS} 组', f'At most {MAX_FORM_GROUPS} groups of parameters'))
    placed: set = set()
    clean = []
    for g in groups:
        title = _form_line(g.get('title'), tr('分组的标题', 'A group title'), MAX_FORM_TEXT)
        cols = g.get('columns', [])
        if not isinstance(cols, list) or not all(isinstance(c, str) for c in cols):
            raise TypeRefused(tr('分组里要列出参数的列', 'A group lists the columns of its parameters'))
        for c in cols:
            if c not in columns:
                raise TypeRefused(tr(f'“{c}”不是这个行为要填的参数', f'"{c}" is not a parameter of this action'))
            if c in placed:
                raise TypeRefused(tr(f'“{c}”在两个分组里：一个参数只放进一组', f'"{c}" is in two groups: a parameter goes in one group only'))
            placed.add(c)
        if not isinstance(g.get('open', False), bool):
            raise TypeRefused(tr('分组的 open 要写 true 或 false', 'A group\'s open must be true or false'))
        clean.append({'title': title, 'columns': list(cols), 'open': g.get('open', False)})
    if clean:
        out['groups'] = clean
    extra = raw.get('extra', [])
    if not isinstance(extra, list) or len(extra) > MAX_FORM_EXTRA or not all(isinstance(e, dict) for e in extra):
        raise TypeRefused(tr(f'额外的参数最多 {MAX_FORM_EXTRA} 个', f'At most {MAX_FORM_EXTRA} extra parameters'))
    if extra:
        if not all(isinstance(e.get('required', False), bool) for e in extra):
            raise TypeRefused(tr('额外参数的 required 要写 true 或 false', 'An extra parameter\'s required must be true or false'))
        out['extra'] = [{'label': _form_line(e.get('label'), tr('额外参数的名字', 'An extra parameter name'), MAX_FORM_TEXT), 'required': e.get('required', False)} for e in extra]
    for key, label, most in (('submit_label', tr('提交按钮的字', 'The submit label'), MAX_FORM_TEXT), ('success_message', tr('成功提示', 'The success message'), MAX_FORM_MESSAGE)):
        text = _form_line(raw.get(key), label, most, required=False)
        if text:
            out[key] = text
    return out


def _with_form(content: dict, raw, columns: list[str]) -> dict:
    form = check_form(raw, columns)
    return {**content, 'form': form} if form else content


def _condition_value(value) -> str:
    return str(value).strip() if isinstance(value, (str, int, float)) and not isinstance(value, bool) else ''


def _check_conditions(conn, t: dict, props: dict, raw, user: dict | None = None, name: str | None = None) -> tuple[list[dict], list[dict]]:
    """([{column, op, value}], [{op, action}]) checked against the type: an operator it has, a value that fits the property (a code column's from its meanings; a
    number or a date to compare in order), none for empty / not empty, 1 to MAX_IN values for "one of"; and the order between actions ('after', 'not_after':
    _check_order). Both count among MAX_CONDITIONS."""
    if raw in (None, []):
        return [], []
    if not isinstance(raw, list) or not all(isinstance(c, dict) for c in raw):
        raise TypeRefused(tr('条件要写成 [{column, op, value}] 的列表', 'Conditions must be a list of [{column, op, value}]'))
    if len(raw) > MAX_CONDITIONS:
        raise TypeRefused(tr(f'条件最多 {MAX_CONDITIONS} 条', f'At most {MAX_CONDITIONS} conditions'))
    out, order = [], []
    for c in raw:
        column, op, value = c.get('column'), c.get('op') or 'eq', c.get('value')
        if op in ORDER_OPS:
            order.append(_check_order(conn, t, c, user, name))
            continue
        if column not in props:
            raise TypeRefused(tr('条件要选对象的一个属性', 'A condition must pick a property of the object'))
        if op not in OPS:
            raise TypeRefused(tr(f'条件的比较方式只能是：{tr("、", ", ").join(OPS.values())}', f'A condition must compare with one of: {", ".join(OPS.values())}'))
        name, ptype = props[column]['name'], props[column]['type']
        labels = meaning_labels(conn, t['english_name'], column) if props[column]['enum'] else None
        if op in ('empty', 'not_empty'):
            if value not in (None, '', []):
                raise TypeRefused(tr(f'“{name} {OPS[op]}”不写取值', f'"{name} {OPS[op]}" takes no value'))
            out.append({'column': column, 'op': op})
            continue
        if op == 'in':
            values = [_condition_value(v) for v in value] if isinstance(value, list) else []
            if not 1 <= len(values) <= MAX_IN or not all(values) or any(len(v) > 100 or '\n' in v for v in values):
                raise TypeRefused(tr(f'“{name} 是…之一”要列 1 到 {MAX_IN} 个取值，每个 1 到 100 个字', f'"{name} is one of" needs 1 to {MAX_IN} values, each 1 to 100 characters'))
            bad = [v for v in values if labels is not None and v not in labels]
            if bad:
                raise TypeRefused(tr(f'“{bad[0]}”不是“{name}”已写含义里的取值', f'"{bad[0]}" is not one of the values with meanings written for "{name}"'))
            out.append({'column': column, 'op': op, 'value': list(dict.fromkeys(values))})
            continue
        text = _condition_value(value)
        if not text or len(text) > 100 or '\n' in text:
            raise TypeRefused(tr('条件的取值要写 1 到 100 个字，不能换行', 'A condition value must be 1 to 100 characters, on one line'))
        if op in ORDERED:
            if labels is not None or ptype not in (*NUMBER_TYPES, *DATE_TYPES):
                raise TypeRefused(tr(f'“{name}”不是数字或日期，不能比大小', f'"{name}" is not a number or a date and cannot be compared by size'))
            if ptype in NUMBER_TYPES and infer_type([text]) not in NUMBER_TYPES:
                raise TypeRefused(tr(f'“{name}”要和一个数字比较，“{text}”不是数字', f'"{name}" must be compared with a number, and "{text}" is not a number'))
            if ptype in DATE_TYPES and infer_type([text]) not in DATE_TYPES:
                raise TypeRefused(tr(f'“{name}”要和一个日期比较，“{text}”不是日期', f'"{name}" must be compared with a date, and "{text}" is not a date'))
        elif labels is not None and text not in labels:
            raise TypeRefused(tr(f'“{text}”不是“{name}”已写含义里的取值', f'"{text}" is not one of the values with meanings written for "{name}"'))
        out.append({'column': column, 'op': op, 'value': text})
    return out, order


def _check_order(conn, t: dict, c: dict, user: dict | None, name: str | None) -> dict:
    """{op, action}: the action named is another confirmed action on the same type, one this person may see, and no cycle runs back to this one along the
    order of the actions it names."""
    other = c.get('action')
    if c.get('column') is not None or c.get('value') is not None or not isinstance(other, str) or not other.strip():
        raise TypeRefused(tr('“之后”和“没有做过”要写 {op, action}：action 是另一个行为的名字', '"after" and "not after" take {op, action}: action is the name of another action'))
    other = other.strip()
    if name is not None and other.casefold() == name.casefold():
        raise TypeRefused(tr('行为不能排在自己之后', 'An action cannot come after itself'))
    row = element_row(conn, action_id(other))
    if row is None or not action_visible(conn, row, user):
        raise TypeRefused(tr(f'没有叫“{other}”的行为', f'There is no action named "{other}"'))
    if _content(row)['type'] != t['english_name']:
        raise TypeRefused(tr(f'“{other}”不在“{t["name"]}”上：先后只能排同一个对象类型上的行为', f'"{other}" is not on "{t["name"]}": an order can only name an action on the same object type'))
    if row['state'] != 'confirmed':
        raise TypeRefused(tr(f'“{other}”{STATE_WORDS.get(row["state"], row["state"])}：先后只能排已确认的行为', f'"{other}" {STATE_WORDS.get(row["state"], row["state"])}: an order can only name a confirmed action'))
    if name is not None:
        seen, todo = set(), [other]
        while todo:
            here = todo.pop()
            if here.casefold() == name.casefold():
                raise TypeRefused(tr(f'“{other}”已经（直接或间接）排在这个行为之后：先后不能成环', f'"{other}" already comes (directly or not) after this action: an order cannot run in a cycle'), 409)
            if here in seen:
                continue
            seen.add(here)
            held = element_row(conn, action_id(here))
            todo += [o['action'] for o in order_of(_content(held))] if held else []
    return {'op': c['op'], 'action': other}


def _check_submitters(conn, raw) -> list[int]:
    """The ids of the people who may submit the action (none: every builder who may see it)."""
    if raw in (None, []):
        return []
    if not isinstance(raw, list) or len(raw) > MAX_SUBMITTERS or not all(isinstance(i, int) and not isinstance(i, bool) for i in raw):
        raise TypeRefused(tr(f'能提交的人要写成账号 id 的列表，最多 {MAX_SUBMITTERS} 个', f'Who can submit must be a list of account ids, at most {MAX_SUBMITTERS}'))
    known = {u['id'] for u in list_users(conn)}
    if set(raw) - known:
        raise TypeRefused(tr('能提交的人里有不存在的账号', 'Some of the people who can submit have no account'))
    return sorted(set(raw))


# --- a chain's steps ------------------------------------------------------------------------------------------------------------------------------------

def _ends(relation: dict, english: str) -> tuple[list[str], str, list[str]] | None:
    """(the root's columns, the other type, its columns) of a relation with the root's type at one end and another type at the other; None otherwise."""
    from ontology_poc_generator.object_relations import key_columns
    for here, there in (('from', 'to'), ('to', 'from')):
        if relation[here] == english and relation[there] != english:
            return key_columns(relation, here), relation[there], key_columns(relation, there)
    return None


def _relation_row(conn, name) -> dict | None:
    from ontology_poc_generator.object_relations import relation_id
    return element_row(conn, relation_id(name)) if isinstance(name, str) and name else None


def step_target(conn, content: dict, step: dict) -> tuple[str, list[str], list[str]] | None:
    """(the type a step writes, the root's columns its relation joins on, that type's columns): the root's own type and no columns for a set step; None when
    the relation is gone or no longer has the root's type at one end."""
    if step['op'] == 'set':
        return content['type'], [], []
    row = _relation_row(conn, step.get('relation'))
    ends = _ends(_content(row), content['type']) if row else None
    return (ends[1], ends[0], ends[2]) if ends else None


def chain_writes(conn, content: dict) -> list[tuple[str, str]]:
    """(type, column) for each property a chain writes over objects that are there (its set and edit steps, copies included): what a row rule may not read."""
    out = []
    for step in content.get('steps') or []:
        target = step_target(conn, content, step) if step['op'] != 'create' else None
        if target:
            out += [(target[0], c) for c in [*step['properties'], *(step.get('copy') or {})]]
    return out


def chain_columns(conn, content: dict) -> set[tuple[str, str]]:
    """(type element id, column) of everything a chain reads besides the root's written and tested properties: what each step writes, the columns its relation
    joins on at both ends, the root's properties it copies, and a created object's key."""
    out = set()
    for step in content.get('steps') or []:
        target = step_target(conn, content, step)
        if target is None:
            continue
        english, here, there = target
        out |= {(type_id(english), c) for c in [*step['properties'], *(step.get('copy') or {}), *there]}
        out |= {(type_id(content['type']), c) for c in [*here, *(step.get('copy') or {}).values()]}
        if step['op'] == 'create':
            row = element_row(conn, type_id(english))
            out |= {(type_id(english), c) for c in (_content(row)['key'] if row else [])}
    return out


def _check_chain(conn, payload: dict, user: dict | None, name: str, description: str, t: dict) -> dict:
    """The content of a chain as a person wrote it: its steps in order, each checked against the type it writes; conditions and who may submit as any action's."""
    from ontology_poc_generator.object_relations import _relation_visible
    if payload.get('properties') not in (None, []) or payload.get('choices') not in (None, {}):
        raise TypeRefused(tr('链的属性写在每一步里，也不设可选值', 'A chain names its properties in its steps, and has no choices'))
    raw = payload.get('steps')
    if not isinstance(raw, list) or not 1 <= len(raw) <= MAX_STEPS or not all(isinstance(s, dict) for s in raw):
        raise TypeRefused(tr(f'链要写 1 到 {MAX_STEPS} 步，每一步是 {{op, properties, relation, copy}}', f'A chain needs 1 to {MAX_STEPS} steps, each {{op, properties, relation, copy}}'))
    props = {p['column']: p for p in t['properties']}
    steps, datasets, joined, set_columns = [], {}, set(), []
    for i, s in enumerate(raw, 1):
        op, columns, copy = s.get('op'), s.get('properties'), s.get('copy') or {}

        def refuse(message, status=400):
            raise TypeRefused(tr(f'第 {i} 步：{message}', f'Step {i}: {message}'), status)
        if op not in STEP_OPS:
            refuse(tr('op 只能是 set（改这个对象）、edit（改经关系找到的每个对象）或 create（经关系新建一个对象）',
                      'op must be set (this object), edit (every object reached through a relation) or create (one object through a relation)'))
        if not isinstance(copy, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in copy.items()):
            refuse(tr('copy 要写成 {要写的属性: 这个对象的属性}', 'copy must be written as {property to write: property of this object}'))
        if op == 'set':
            if s.get('relation') is not None or copy:
                refuse(tr('set 改的是这个对象本身：不走关系，也不抄值', 'set changes this object itself: it follows no relation and copies nothing'))
            other, here, there = t, [], []
        else:
            row = _relation_row(conn, s.get('relation'))
            if row is None or not _relation_visible(conn, row, user):
                refuse(tr(f'没有“{s.get("relation")}”这个关系', f'There is no relation "{s.get("relation")}"'))
            relation = _content(row)
            if relation.get('link'):
                refuse(tr(f'“{relation["name"]}”经过链接表：链的一步只走两头列对列的关系', f'"{relation["name"]}" goes through a link table: a chain step follows only a relation whose two ends join column to column'))
            ends = _ends(relation, t['english_name'])
            if ends is None:
                refuse(tr(f'“{relation["name"]}”的一头要是“{t["name"]}”，另一头是别的对象类型', f'"{relation["name"]}" must have "{t["name"]}" at one end and another object type at the other'))
            here, english, there = ends
            other = _content(whole_type_row(conn, english, user))
            joined |= set(here)
        most, least = (MAX_CREATE_PROPERTIES if op == 'create' else MAX_PROPERTIES), (0 if copy or op == 'create' else 1)
        if (not isinstance(columns, list) or not least <= len(columns) <= most or not all(isinstance(c, str) for c in columns)
                or len(set(columns)) != len(columns) or set(columns) & set(copy)):
            refuse(tr(f'要选 {least} 到 {most} 个要写的属性，不重复', f'Pick {least} to {most} properties to write, without repeats'))
        other_props = {p['column']: p for p in other['properties']}
        for column in [*columns, *copy]:
            if column not in other_props:
                refuse(tr(f'“{column}”不是“{other["name"]}”的属性', f'"{column}" is not a property of "{other["name"]}"'))
            if column in there:
                refuse(tr(f'“{column}”是关系连接的列：它的值来自“{t["name"]}”，不能另写', f'"{column}" is the column the relation joins on: its value comes from "{t["name"]}" and cannot be written otherwise'))
            if op != 'create' and column in other['key']:
                refuse(tr(f'“{column}”是主键，链不能改它：主键决定改的是哪一个对象', f'"{column}" is the key and a chain cannot change it: the key decides which object is changed'))
        for column in columns:
            if other_props[column]['enum'] and element_row(conn, enum_id(other['english_name'], column)) is None:
                refuse(tr(f'“{column}”是代码列，先给它写含义：链的参数要从含义里选', f'"{column}" is a code column. Write its meanings first: a chain takes its values from the meanings'))
        for column, source in copy.items():
            if source not in props:
                refuse(tr(f'“{source}”不是“{t["name"]}”的属性', f'"{source}" is not a property of "{t["name"]}"'))
            if other_props[column]['enum']:
                refuse(tr(f'“{column}”是代码列，值要从含义里选，不能抄', f'"{column}" is a code column: its value is picked from its meanings and cannot be copied'))
        if op == 'create':
            missing = [c for c in other['key'] if c not in columns and c not in copy and c not in there]
            if missing:
                refuse(tr(f'新建要填主键“{tr("、", ", ").join(missing)}”', f'A create must fill in the key {", ".join(missing)}'))
        else:
            clash = conflict_with_actions(conn, type_id(other['english_name']), [*columns, *copy])
            if clash:
                refuse(clash, 409)
        if other['dataset'] in datasets or (op != 'set' and other['dataset'] == t['dataset']):
            refuse(tr(f'又写数据集“{other["dataset"]}”：一条链里每个数据集只写一步，经关系的那一步也不写这个对象自己的数据集', f'It writes the dataset "{other["dataset"]}" again: in a chain each dataset is written by one step, and a step through a relation does not write this object\'s own dataset'))
        datasets[other['dataset']] = i
        if op == 'set':
            set_columns += columns
        steps.append({'op': op, 'properties': list(columns), **({'relation': s['relation']} if op != 'set' else {}), **({'copy': dict(copy)} if copy else {})})
    if joined & set(set_columns):
        raise TypeRefused(tr(f'“{tr("、", ", ").join(sorted(joined & set(set_columns)))}”是关系连接的列：链改了它，后面的步骤就找不到原来的对象', f'{", ".join(sorted(joined & set(set_columns)))} is a column a relation joins on: a chain changing it would leave its later steps without the objects they reach'))
    conditions, order = _check_conditions(conn, t, props, payload.get('conditions'), user, name)
    submitters = _check_submitters(conn, payload.get('submitters'))
    return {'name': name, 'description': description, 'kind': 'chain', 'type': t['english_name'], 'properties': list(dict.fromkeys(set_columns)), 'conditions': conditions,
            **({'order': order} if order else {}), 'steps': steps, **({'submitters': submitters} if submitters else {})}


def _holds(cond: dict, value, ptype: str) -> bool:
    """Whether one condition holds for this value of the object."""
    empty = value is None or str(value).strip() == ''
    op = cond['op']
    if op == 'empty':
        return empty
    if op == 'not_empty':
        return not empty
    if op == 'ne':
        return empty or _canonical(value) != _canonical(cond['value'])
    if empty:
        return False
    if op == 'eq':
        return _canonical(value) == _canonical(cond['value'])
    if op == 'in':
        return _canonical(value) in {_canonical(v) for v in cond['value']}
    if ptype in NUMBER_TYPES:
        if not all(_INTEGER.fullmatch(str(v).strip()) or _DECIMAL.fullmatch(str(v).strip()) for v in (value, cond['value'])):
            return False   # not a plain number: not more or less than one (1e3, inf and 1_0 are text here, as everywhere a value is matched)
        a, b = float(str(value).strip()), float(str(cond['value']).strip())
    else:
        a, b = str(value).strip(), str(cond['value']).strip()
    return {'gt': a > b, 'ge': a >= b, 'lt': a < b, 'le': a <= b}[op]


def _approved_on(conn, other: str, key_columns: list[str], obj: dict) -> bool:
    """Whether an approved request of the action named `other` is on this object (its key resolved as every key is: _key_of) and no approved undo took it back."""
    wanted = _key_of(obj, key_columns)
    for record_id, key_json in conn.execute("SELECT id, key_json FROM action_record WHERE action_id = ? AND state = 'approved' AND undo_of IS NULL ORDER BY id",
                                            (action_id(other),)).fetchall():
        key = json.loads(key_json)
        if (tuple(_canonical(None if key.get(c) is None else str(key[c])) for c in key_columns) == wanted
                and conn.execute("SELECT 1 FROM action_record WHERE undo_of = ? AND state = 'approved'", (record_id,)).fetchone() is None):
            return True
    return False


def order_failed(conn, content: dict, key_columns: list[str], obj: dict) -> dict | None:
    """The first of the action's order between actions that does not hold on this object, or None."""
    for o in order_of(content):
        if _approved_on(conn, o['action'], key_columns, obj) != (o['op'] == 'after'):
            return o
    return None


def _order_text(o: dict, shown: str) -> str:
    if o['op'] == 'after':
        return tr(f'先后不满足：{shown} 上还没有批准过“{o["action"]}”（或者已经撤销），这个行为要在它之后', f'The order is not met: "{o["action"]}" has not been approved on {shown} (or was undone), and this action comes after it')
    return tr(f'先后不满足：{shown} 上已经批准过“{o["action"]}”，这个行为只在没有做过它时可以提交', f'The order is not met: "{o["action"]}" was already approved on {shown}, and this action is only for objects it has not been approved on')


class OrderMoved(Exception):
    """Inside an approval's write: the order between actions no longer holds on the object (str(): why)."""


def _phrase(conn, english: str, names: dict, cond: dict) -> str:
    """One condition as a person reads it: 状态码 是「生产中」, 金额 大于 3000, 客户编号 是 KH001、KH002 之一."""
    name, op = names[cond['column']], cond['op']
    if op in ('empty', 'not_empty'):
        return f'{name} {OPS[op]}'
    if op == 'in':
        return tr(f'{name} 是 {tr("、", ", ").join(_label(conn, english, cond["column"], v) for v in cond["value"])} 之一', f'{name} is one of {", ".join(_label(conn, english, cond["column"], v) for v in cond["value"])}')
    if op in ('eq', 'ne'):
        return tr(f'{name} {OPS[op]}「{_label(conn, english, cond["column"], cond["value"])}」', f'{name} {OPS[op]} "{_label(conn, english, cond["column"], cond["value"])}"')
    return f'{name} {OPS[op]} {cond["value"]}'


def _condition_view(conn, english: str, names: dict, cond: dict) -> dict:
    value = cond.get('value')
    label = (tr('、', ', ').join(_label(conn, english, cond['column'], v) for v in value) if isinstance(value, list)
             else _label(conn, english, cond['column'], value) if value is not None else '')
    return {**cond, 'name': names[cond['column']], 'label': label}


def _check_choices(conn, choices, columns: list[str], props: dict, user: dict | None) -> dict:
    """{column: {type, column}}: a written property whose new value must be one of a column of a type (another, or its own). A code column picks from its meanings
    already, so it has none."""
    if choices in (None, {}):
        return {}
    if not isinstance(choices, dict) or len(choices) > MAX_PROPERTIES:
        raise TypeRefused(tr('可选值要写成 {属性: {type, column}}', 'Choices must be written as {property: {type, column}}'))
    out = {}
    for column, source in choices.items():
        if column not in columns:
            raise TypeRefused(tr(f'“{column}”不是这个行为要改的属性', f'"{column}" is not a property this action changes'))
        if props[column]['enum']:
            raise TypeRefused(tr(f'“{column}”是代码列，参数已经从含义里选', f'"{column}" is a code column, so its values are already picked from the meanings'))
        if not isinstance(source, dict) or not isinstance(source.get('type'), str) or not isinstance(source.get('column'), str):
            raise TypeRefused(tr(f'“{column}”的可选值要写明从哪个对象类型的哪一列来', f'The choices for "{column}" must say which column of which object type they come from'))
        other = _content(whole_type_row(conn, source['type'], user))
        if source['column'] not in {p['column'] for p in other['properties']}:
            raise TypeRefused(tr(f'“{source["column"]}”不是“{other["name"]}”的属性', f'"{source["column"]}" is not a property of "{other["name"]}"'))
        out[column] = {'type': other['english_name'], 'column': source['column']}
    return out


MAX_OPTIONS = 500


def _allowed_values(conn, source: dict, user: dict | None, everyone: bool = False) -> tuple[list[str], dict | None]:
    """(the distinct values of the source column, its type's content or None when the type is gone): over the rows this person may read, or with `everyone`
    over all of them (what an approval checks against: whether the value exists, not who may see it)."""
    row = element_row(conn, type_id(source['type']))
    if row is None:
        return [], None
    other = _content(row)
    dataset = current_dataset(conn, other['dataset'])
    if dataset is None:
        return [], other
    values: dict = {}
    records = [r for _, r in (reader_rows.everything(conn, dataset, 'integrity') if everyone else reader_rows.rows(conn, dataset, reader_rows.reader_of(conn, user)))]
    for r in records:
        text = str(r.get(source['column']) or '').strip()
        if text:
            values.setdefault(_canonical(text), text)   # 1 and 1.0 are one value: the first spelling met is offered
    return sorted(values.values()), other


def check_names_free(conn, content: dict) -> None:
    mine = action_id(content['name'])
    for (element_id,) in conn.execute("SELECT element_id FROM element_state WHERE element_id LIKE 'objaction:%'"):
        if element_id != mine and element_id.casefold() == mine.casefold():
            raise TypeRefused(tr(f'已经有叫“{element_id[len(ACTION_PREFIX):]}”的行为（名字不分大小写）', f'There is already an action named "{element_id[len(ACTION_PREFIX):]}" (names ignore case)'), 409)


def _reset_reasons(old: dict, new: dict) -> list[str]:
    read = {'kind': kind_of, 'conditions': conditions_of, 'order': order_of, 'submitters': lambda c: c.get('submitters') or [], 'choices': lambda c: c.get('choices')}
    return [label for key, label in (('kind', tr('种类', 'the kind')), ('type', tr('对象类型', 'the object type')), ('properties', tr('要改的属性', 'the properties to change')), ('conditions', tr('条件', 'the conditions')), ('order', tr('先后', 'the order')), ('choices', tr('可选值', 'the choices')), ('submitters', tr('能提交的人', 'who can submit')), ('steps', tr('步骤', 'the steps')), ('form', tr('表单设置', 'the form settings')))
            if read.get(key, lambda c: c.get(key))(old) != read.get(key, lambda c: c.get(key))(new)]


def _enum_columns(content: dict, key: list[str] | None = None) -> list[str]:
    """The columns whose meanings the action uses: what it writes (a create's key too) and what its conditions test."""
    return list(dict.fromkeys([*(key or []), *content['properties'], *(c['column'] for c in conditions_of(content))]))


def _reads(conn, content: dict) -> list[str]:
    if kind_of(content) == 'chain':
        return _chain_reads(conn, content)
    t = _content(element_row(conn, type_id(content['type'])))
    coded = {p['column'] for p in t['properties'] if p['enum']}
    written_key = t['key'] if kind_of(content) == 'create' else []
    return list(dict.fromkeys([type_id(content['type']), *(enum_id(content['type'], c) for c in _enum_columns(content, written_key) if c in coded),
                               *(type_id(src['type']) for src in (content.get('choices') or {}).values()),   # the type its choices come from
                               *(action_id(o['action']) for o in order_of(content))]))   # the actions it comes after (or not)


def _chain_reads(conn, content: dict) -> list[str]:
    """What a chain stands on: its type and the meanings of the code columns its conditions test, and for each step its relation, the type it writes and the
    meanings of the code columns it writes (a create's key too)."""
    from ontology_poc_generator.object_relations import relation_id
    t = _content(element_row(conn, type_id(content['type'])))
    out = [type_id(content['type']), *(enum_id(content['type'], c['column']) for c in conditions_of(content) if any(p['column'] == c['column'] and p['enum'] for p in t['properties']))]
    for step in content['steps']:
        if step['op'] != 'set':
            out.append(relation_id(step['relation']))
        target = step_target(conn, content, step)
        row = element_row(conn, type_id(target[0])) if target else None
        if row is None:
            continue
        other = _content(row)
        written = [*step['properties'], *(other['key'] if step['op'] == 'create' else [])]
        out += [type_id(target[0]), *(enum_id(target[0], p['column']) for p in other['properties'] if p['enum'] and p['column'] in written)]
    out += [action_id(o['action']) for o in order_of(content)]
    return list(dict.fromkeys(out))


def waiting_on(conn, content: dict) -> list[dict]:
    """What the action stands on that is not confirmed: its type, and the meanings of the code columns it writes or tests."""
    out = []
    for element_id in _reads(conn, content):
        row = element_row(conn, element_id)
        if row is None or row['state'] != 'confirmed':
            c = _content(row) if row else {}
            out.append({'id': element_id, 'name': c.get('name') or f'{c.get("type", "")}.{c.get("column", "")}', 'state': row['state'] if row else None})
    return out


def describe(conn, content: dict) -> str:
    """The definition as a sentence: 改 订单 的「状态码」；只在 状态码 是「生产中」时可以提交 / 新建 订单，要填「订单号」「金额」 / 删除 订单."""
    t = _content(element_row(conn, type_id(content['type'])))
    names = {p['column']: p['name'] for p in t['properties']}
    text = tr('、', ', ').join(_phrase(conn, content['type'], names, c) for c in conditions_of(content))
    when = tr(f'；只在 {text}{"" if text.endswith("」") else " "}时可以提交', f'; can be submitted only when {text}') if text else ''
    when += ''.join(_order_phrase(o) for o in order_of(content))
    picks = ''.join(tr(f'；「{names[c]}」从 {_type_name(conn, s["type"])} 的 {s["column"]} 里选', f'; "{names[c]}" is picked from {s["column"]} of {_type_name(conn, s["type"])}') for c, s in (content.get('choices') or {}).items())
    kind = kind_of(content)
    if kind == 'chain':
        said = [_step_text(conn, content, i, step) for i, step in enumerate(content['steps'], 1)]
        head = tr(f'对 {t["name"]} 依次做：{"；".join(said)}', f'On {t["name"]}, in order: {"; ".join(said)}')
    elif kind == 'create':
        head = tr(f'新建 {t["name"]}，要填{"".join(f"「{names[c]}」" for c in [*t["key"], *content["properties"]])}', f'Create {t["name"]}, filling in {", ".join(f"{names[c]}" for c in [*t["key"], *content["properties"]])}')
    elif kind == 'delete':
        head = tr(f'删除 {t["name"]}', f'Delete {t["name"]}')
    else:
        head = tr(f'改 {t["name"]} 的{tr("、", ", ").join(f"「{names[c]}」" for c in content["properties"])}', f'Change {", ".join(f"{names[c]}" for c in content["properties"])} of {t["name"]}')
    return f'{head}{picks}{when}'


def _order_phrase(o: dict) -> str:
    if o['op'] == 'after':
        return tr(f'；要在这个对象上批准过“{o["action"]}”之后', f'; only after "{o["action"]}" was approved on the object')
    return tr(f'；只在这个对象上没有批准过“{o["action"]}”时', f'; only while "{o["action"]}" has not been approved on the object')


def _step_text(conn, content: dict, i: int, step: dict) -> str:
    """One step as a sentence: 2. 改经“工单属于订单”找到的每个 售后工单 的「处理状态」."""
    target = step_target(conn, content, step)
    if target is None:
        return tr(f'{i}. 走“{step.get("relation")}”（这个关系已经不在了）', f'{i}. follow "{step.get("relation")}" (that relation is gone)')
    english = target[0]
    names = _names(conn, english)
    own = _names(conn, content['type'])
    columns = tr('', ', ').join(tr(f'「{names.get(c, c)}」', names.get(c, c)) for c in step['properties'])
    copied = ''.join(tr(f'，「{names.get(c, c)}」抄它的「{own.get(source, source)}」', f', copying its {own.get(source, source)} into {names.get(c, c)}') for c, source in (step.get('copy') or {}).items())
    if step['op'] == 'set':
        return tr(f'{i}. 改它的{columns}', f'{i}. change its {columns}')
    relation = _relation_row(conn, step['relation'])
    said = _content(relation)['name'] if relation else step['relation']
    other = _type_name(conn, english)
    if step['op'] == 'create':
        return tr(f'{i}. 经“{said}”新建一个 {other}{"，要填" + columns if columns else ""}{copied}', f'{i}. create one {other} through "{said}"{", filling in " + columns if columns else ""}{copied}')
    return tr(f'{i}. 改经“{said}”找到的每个 {other}{"的" + columns if columns else ""}{copied}', f'{i}. change {columns + " of " if columns else ""}every {other} reached through "{said}"{copied}')


def _type_name(conn, english: str) -> str:
    row = element_row(conn, type_id(english))
    return _content(row)['name'] if row else english


def _label(conn, english: str, column: str, value) -> str:
    """A value as a person reads it: its meaning when the column has one on file, else the value."""
    return meaning_labels(conn, english, column).get(str(value), str(value)) if value is not None else tr('（空）', '(empty)')


def _anchors(conn, content: dict) -> dict:
    dataset = current_dataset(conn, _content(element_row(conn, type_id(content['type'])))['dataset'])
    return {'dataset': dataset['name'], 'version': dataset['version']} if dataset else {}


def create_action(conn, payload: dict, who: str | None, user: dict | None) -> dict:
    content = check_definition(conn, payload, user)
    if element_row(conn, action_id(content['name'])):
        raise TypeRefused(tr(f'已经有叫“{content["name"]}”的行为', f'There is already an action named "{content["name"]}"'), 409)
    check_names_free(conn, content)
    anchors = _anchors(conn, content)
    write_elements(conn, [(action_id(content['name']), 'checked', f'dataset:{anchors.get("dataset")}@v{anchors.get("version")}', who, content, anchors, who)],
                   {action_id(content['name']): _reads(conn, content)})
    return {'id': content['name']}


def update_action(conn, payload: dict, who: str | None, user: dict | None) -> dict:
    """{id, version, ...}: a change to the type, the properties or the condition puts it forward again (a confirmed one stops being confirmed); the description
    keeps the state (on one that waits; a confirmed one is put forward again by any change of what it says, whoever makes it: object_types.edit_sends_back)."""
    row = _action_row(conn, payload.get('id'), user)
    if payload.get('version') != row['version']:
        raise TypeRefused(tr('这个行为在你打开之后被改了，请刷新后再改', 'This action was changed after you opened it. Refresh and edit again'), 409)
    old = _content(row)
    if 'form' not in payload and old.get('form'):   # a save that leaves the form settings out keeps them
        payload = {**payload, 'form': old['form']}
    with keeping(old):   # a name or text it already holds is not refused again by a newer rule
        content = check_definition(conn, keep_unsaid(payload, old), user, old['name'])
    if old.get('writeback'):   # set on its own route (writeback.save); an edit here keeps it, and is refused when it would leave a reference naming nothing
        from ontology_poc_generator.writeback import carry
        content = carry(conn, old, content)
    reset = _reset_reasons(old, content) or edit_sends_back(row, user, old['description'] != content['description'])
    if reset or row['state'] in ('proposed', 'rejected'):
        anchors = _anchors(conn, content)
        write_elements(conn, [(row['element_id'], 'checked', f'dataset:{anchors.get("dataset")}@v{anchors.get("version")}', who, content, anchors, who)],
                       {row['element_id']: _reads(conn, content)}, {row['element_id']: row['version']},
                       after=(lambda c: _flag_ordered(c, row['element_id'], old['name'])) if row['state'] == 'confirmed' else None)
    elif old['description'] != content['description']:
        _edit_names(conn, row, content, who)
    return {'id': old['name'], 'state': element_row(conn, row['element_id'])['state'], 'reset': reset}


def _flag_ordered(conn, element_id: str, name: str) -> None:
    """An action that stopped being confirmed sends back the confirmed actions whose order names it (element_dep), inside the same write."""
    from ontology_poc_generator.object_types import _flag   # the move every definition makes when what it reads goes back
    for (reader,) in conn.execute("SELECT element_id FROM element_dep WHERE depends_on = ? AND element_id LIKE 'objaction:%'", (element_id,)).fetchall():
        _flag(conn, reader, tr(f'它排在“{name}”的先后里，“{name}”改了，要重新确认', f'Its order names "{name}", which was changed and needs confirming again'), None, [], 'definition', 'parent')


def confirm_action(conn, payload: dict, who: str | None, user: dict | None) -> dict:
    """{id, version}: another builder confirms the definition they read. Its type and the meanings it uses must be confirmed, and no row rule on the type may read
    a property it writes."""
    row = _action_row(conn, payload.get('id'), user)
    if payload.get('version') != row['version']:
        raise TypeRefused(tr('确认要带上你看到的那一版；它在你看过之后被改了，请刷新后重新看一遍', 'Confirming needs the version you saw; it was changed after you looked, so refresh and look again'), 409)
    if row['state'] == 'confirmed':
        raise TypeRefused(tr('已经确认过了', 'Already confirmed'), 409)
    if row['state'] == 'rejected':
        raise TypeRefused(tr('已经被退回了：要先按退回的理由改，再重新提出', 'It was sent back: change it as the reason says, then put it forward again'), 409)
    content = _content(row)
    waiting = waiting_on(conn, content)
    if waiting:
        raise TypeRefused(tr(f'行为用到的{tr("、", ", ").join("“" + w["name"] + "”" for w in waiting)}还没有确认，要先确认它们', f'The action uses {", ".join(w["name"] for w in waiting)}, which are not confirmed yet. Confirm them first'), 409)
    clash = conflict_with_actions(conn, type_id(content['type']), content['properties']) if kind_of(content) == 'edit' else None
    if clash:
        raise TypeRefused(tr(f'不能确认：{clash}', f'It cannot be confirmed: {clash}'), 409)
    anchors = _anchors(conn, content)
    write_confirmation(conn, row['element_id'], content, f'dataset:{anchors.get("dataset")}@v{anchors.get("version")}', who, anchors, {anchors['dataset']: anchors['version']} if anchors else {},
                       row['version'], _reads(conn, content))
    return {'state': 'confirmed'}


# --- what a person reads ------------------------------------------------------------------------------------------------------------------------------

def _action_row(conn, name, user: dict | None) -> dict:
    row = element_row(conn, action_id(str(name)))
    if row is None or not action_visible(conn, row, user):
        raise TypeRefused(tr('没有这个行为', 'There is no such action'), 404)
    return row


def action_visible(conn, row: dict, user: dict | None, _seen: frozenset = frozenset()) -> bool:
    """Actions are for builders (a viewer can run nothing): those who may see the action's type."""
    if user is not None and user['role'] == 'viewer':
        return False
    content = _content(row)
    type_row = element_row(conn, type_id(content['type']))
    sources = [element_row(conn, type_id(s['type'])) for s in (content.get('choices') or {}).values()]   # the types its values are offered from: theirs to see too
    if kind_of(content) == 'chain':   # and every relation its steps follow, and the types they reach
        from ontology_poc_generator.object_relations import _relation_visible
        relations = [_relation_row(conn, s['relation']) for s in content['steps'] if s['op'] != 'set']
        targets = [step_target(conn, content, s) for s in content['steps']]
        sources += [element_row(conn, type_id(target[0])) if target else None for target in targets]
        if not all(r is not None and _relation_visible(conn, r, user) for r in relations):
            return False
    if not (type_row is not None and _visible(conn, type_row, user) and not reads_hidden(conn, row['element_id'], user, content)
            and all(s is not None and _visible(conn, s, user) for s in sources)):
        return False
    for o in order_of(content):   # the actions it comes after (or not): theirs to see too (no cycle: checked at definition; `_seen` stops one written another way)
        other = element_row(conn, action_id(o['action']))
        if other is None or other['element_id'] in _seen or not action_visible(conn, other, user, _seen | {row['element_id']}):
            return False
    return True


def action_state(conn, row: dict, user: dict | None) -> dict:
    state = _state_view(conn, row, user)
    waiting = waiting_on(conn, _content(row))
    return {**state, 'can_confirm': state['can_confirm'] and not waiting, 'waiting_on': waiting}


def parameters(conn, content: dict, user: dict | None = None) -> list[dict]:
    """The parameters the action asks for: each written property with its type and, for a code column, the meanings to pick from; for a property with choices, the
    values of the source column over the rows this person may read (at most MAX_OPTIONS). A create asks for the key first ('key': True); a delete asks for none."""
    if kind_of(content) == 'chain':
        return _chain_parameters(conn, content)
    t = _content(element_row(conn, type_id(content['type'])))
    props = {p['column']: p for p in t['properties']}
    out = []
    key = t['key'] if kind_of(content) == 'create' else []
    for column in [*key, *content['properties']]:
        source = (content.get('choices') or {}).get(column)
        if source:
            values, other = _allowed_values(conn, source, user)
            out.append({'column': column, 'name': props[column]['name'], 'type': props[column]['type'], 'type_name': TYPE_NAME[props[column]['type']], 'key': False,
                        'choices_from': {'type': source['type'], 'type_name': other['name'] if other else source['type'], 'column': source['column']},
                        'options': [{'value': v, 'label': v} for v in values[:MAX_OPTIONS]], 'options_cut': len(values) > MAX_OPTIONS})
            continue
        labels = meaning_labels(conn, content['type'], column) if props[column]['enum'] else None
        out.append({'column': column, 'name': props[column]['name'], 'type': props[column]['type'], 'type_name': TYPE_NAME[props[column]['type']],
                    'key': column in key, 'choices_from': None,
                    'options': _options(labels)})
    return out


def _options(labels: dict | None) -> list[dict] | None:
    """A code column's meanings to pick from, numbers in their order first."""
    return None if labels is None else [{'value': v, 'label': labels[v]} for v in sorted(labels, key=lambda v: (not v.lstrip('-').isdigit(), int(v) if v.lstrip('-').isdigit() else 0, v))]


def _chain_parameters(conn, content: dict) -> list[dict]:
    """A chain asks for a value of each property a step writes (copies aside), named "<step>:<column>", in the order of its steps."""
    out = []
    for i, step in enumerate(content['steps'], 1):
        target = step_target(conn, content, step)
        row = element_row(conn, type_id(target[0])) if target else None
        if row is None:
            continue
        other = _content(row)
        props = {p['column']: p for p in other['properties']}
        for column in step['properties']:
            labels = meaning_labels(conn, other['english_name'], column) if props[column]['enum'] else None
            out.append({'column': f'{i}:{column}', 'step': i, 'name': tr(f'第 {i} 步 · {other["name"]} · {props[column]["name"]}', f'Step {i} · {other["name"]} · {props[column]["name"]}'),
                        'type': props[column]['type'], 'type_name': TYPE_NAME[props[column]['type']], 'key': False, 'choices_from': None, 'options': _options(labels)})
    return out


def _line(conn, row: dict, user: dict | None) -> dict:
    content = _content(row)
    t = _content(element_row(conn, type_id(content['type'])))
    names = {p['column']: p['name'] for p in t['properties']}
    people = {u['id']: u for u in list_users(conn)}
    return {'id': content['name'], 'name': content['name'], 'description': content['description'], 'kind': kind_of(content), 'type': content['type'], 'type_name': t['name'],
            'properties': content['properties'], 'conditions': [_condition_view(conn, content['type'], names, c) for c in conditions_of(content)],
            'order': [{**o, 'word': ORDER_OPS[o['op']]} for o in order_of(content)], 'form': content.get('form') or {},
            'submitters': [{'id': i, 'name': people[i]['display_name'] if i in people else f'#{i}'} for i in content.get('submitters') or []],
            'can_submit': not content.get('submitters') or (user is not None and user['id'] in content['submitters']),
            'says': describe(conn, content), 'parameters': parameters(conn, content, user), **action_state(conn, row, user),
            **({'steps': _steps_view(conn, content)} if kind_of(content) == 'chain' else {})}


def _steps_view(conn, content: dict) -> list[dict]:
    out = []
    for i, step in enumerate(content['steps'], 1):
        target = step_target(conn, content, step)
        out.append({'step': i, 'op': step['op'], 'relation': step.get('relation'), 'type': target[0] if target else None, 'type_name': _type_name(conn, target[0]) if target else None,
                    'properties': step['properties'], 'copy': step.get('copy') or {}, 'says': _step_text(conn, content, i, step)})
    return out


def list_actions(conn, english_name: str, user: dict | None) -> list[dict]:
    _type_row(conn, english_name, user)
    out = []
    for (element_id,) in conn.execute("SELECT element_id FROM element_state WHERE element_id LIKE 'objaction:%' ORDER BY element_id").fetchall():
        row = element_row(conn, element_id)
        if _content(row)['type'] == english_name and action_visible(conn, row, user):
            out.append(_line(conn, row, user))
    return out


def action_form(conn, english_name: str, user: dict | None) -> dict:
    """What the form for a new action offers: the type's properties (not the key) with whether each is a code column, and the code columns' meanings."""
    t = _content(whole_type_row(conn, english_name, user))
    shown = lambda p: {'column': p['column'], 'name': p['name'], 'enum': p['enum'], 'type': p['type'], 'key': p['column'] in t['key'],
                       'labels': sorted(set(meaning_labels(conn, english_name, p['column']).values())) if p['enum'] else None,
                       'values': [{'value': v, 'label': l} for v, l in sorted(meaning_labels(conn, english_name, p['column']).items())] if p['enum'] else None}
    builders = [{'id': u['id'], 'name': u['display_name']} for u in list_users(conn) if u['role'] != 'viewer' and not u['disabled']]
    others = [element_row(conn, element_id) for (element_id,) in conn.execute("SELECT element_id FROM element_state WHERE element_id LIKE 'objaction:%' AND state = 'confirmed' ORDER BY element_id").fetchall()]
    return {'properties': [shown(p) for p in t['properties'] if p['column'] not in t['key']], 'condition_properties': [shown(p) for p in t['properties']],
            'ops': [{'op': k, 'word': w} for k, w in OPS.items()], 'kinds': [{'kind': k, 'word': w} for k, w in KIND_WORD.items()], 'people': builders,
            'order_ops': [{'op': k, 'word': w} for k, w in ORDER_OPS.items()],   # the actions an action may come after (or not): confirmed ones on this type this person sees
            'order_actions': [{'name': _content(r)['name'], 'kind': kind_of(_content(r))} for r in others if _content(r)['type'] == english_name and action_visible(conn, r, user)]}


def action_detail(conn, name: str, user: dict | None) -> dict:
    row = _action_row(conn, name, user)
    expire_old(conn)
    records = [record_view(conn, r, user) for r in _records(conn, 'action_id = ?', (row['element_id'],), limit=50)]
    from ontology_poc_generator.notices import notify_view
    from ontology_poc_generator.action_batches import batches_of   # it reads this module
    return {**_line(conn, row, user), 'records': [r for r in records if r], 'batches': batches_of(conn, row, user), 'log': log_entries(conn, [row['element_id']], user), 'notify': notify_view(conn, row, user)}


# --- records -------------------------------------------------------------------------------------------------------------------------------------------

def _records(conn, where: str, args: tuple = (), limit: int | None = None) -> list[dict]:
    cursor = conn.execute(f'SELECT * FROM action_record WHERE {where} ORDER BY id DESC' + (f' LIMIT {limit}' if limit else ''), args)
    names = [c[0] for c in cursor.description]
    return [dict(zip(names, r)) for r in cursor]


def _record(conn, record_id, user: dict | None) -> dict:
    found = _records(conn, 'id = ?', (record_id,)) if isinstance(record_id, int) and not isinstance(record_id, bool) else []
    if not found:
        raise TypeRefused(tr('没有这条提交', 'There is no such submission'), 404)
    rec = found[0]
    action = element_row(conn, rec['action_id'])
    if action is None or not action_visible(conn, action, user):
        raise TypeRefused(tr('没有这条提交', 'There is no such submission'), 404)
    return rec


def key_index(conn, type_content: dict, dataset: dict, reader=False) -> dict:
    """The rows _find searches for `reader`, read once and grouped by their key (_find's grouped form): for a caller that looks up many keys on one version
    (a batch, action_batches), passed back to _find as its `index`."""
    return _find(conn, type_content, dataset, None, reader=reader, grouped=True)


def _find(conn, type_content: dict, dataset: dict, key: dict, ambiguous_as_missing: bool = False, reader=False, every: bool = False, index: dict | None = None,
          grouped: bool = False):
    """The row of the dataset with this key (matched in its plain form: workspace_store.rows_with_key), or None. When more than one row holds the key (3 and
    3.00, in a version written after the key check passed) no row is chosen: TypeRefused (409), so an action never lands on a row other than the one named.
    The refusal names neither the rows nor how many: it can come before the check of whether this person may read them (the type's own key check says
    which keys repeat, to whoever may see it). `ambiguous_as_missing`: None instead, for a page that only shows a record. `reader`: the person whose rows
    are searched when a row rule limits them on the dataset (a preview, a submit, a page: a row they may not read is not there for them, so neither is a
    repeat it makes; the approval reads every row and stops it, decide); False, every row. `every`: the list of every row holding the key. `index`: key_index of the same dataset for the same reader, read once by the caller. `grouped`: no key looked up, the rows searched
    grouped by their key in its plain form (_key_of, as rows_with_key matches): {key tuple: [rows]}, the `index` of later calls."""
    if index is not None:
        found = list(index.get(tuple(_canonical(None if key.get(c) is None else str(key[c])) for c in type_content['key']), []))
    else:
        limited = reader is not False and reader_rows.reader_of(conn, reader).limit(conn, dataset['name']).clauses is not None
        records = reader_rows.rows(conn, dataset, reader_rows.reader_of(conn, reader)) if limited else reader_rows.everything(conn, dataset, 'integrity')   # every row: a key taken is the team's fact; who may be told is decided after
        if grouped:
            out: dict = {}
            for _, r in records:
                out.setdefault(_key_of(r, type_content['key']), []).append(r)
            return out
        found = rows_with_key([r for _, r in records], type_content['key'], key)
    if every:
        return found
    if len(found) > 1:
        if ambiguous_as_missing:
            return None
        shown = ' + '.join(str(key[c]) for c in type_content['key'])
        raise TypeRefused(tr(f'主键“{shown}”不止一行有，主键检查已经不成立，分不清是哪一个对象，没有动任何一行',
                             f'More than one row holds the key "{shown}": the key check no longer holds, so which object is meant cannot be told, and no row was touched'), 409)
    return found[0] if found else None


def _may_read(conn, type_row: dict, record: dict | None, user: dict | None) -> bool:
    """Whether this person can read the object: they may see its type and, when a row rule limits the type, one that names them keeps its row. `record` None is
    a row that is not there: only someone who is not limited may be told so."""
    limit = restriction(conn, type_row['element_id'], user)
    return _visible(conn, type_row, user) and (limit is None or (record is not None and keeps(record, limit)))


def _object_text(t: dict, key: dict) -> str:
    return f'{t["name"]} {" + ".join(str(key[c]) for c in t["key"])}'


def _names(conn, english: str) -> dict:
    row = element_row(conn, type_id(english))
    return {p['column']: p['name'] for p in _content(row)['properties']} if row else {}


def _pairs(conn, english: str, columns, values: dict) -> str:
    names = _names(conn, english)
    return tr('，', ', ').join(f'{names.get(c, c)} {_label(conn, english, c, values.get(c))}' for c in columns)


def _change(conn, english: str, columns, before: dict, after: dict) -> str:
    """'状态码 从 生产中 改成 已交付', one clause per property an edit writes."""
    names = _names(conn, english)
    label = lambda c, v: _label(conn, english, c, v)
    return tr('，', ', ').join(tr(f'{names.get(c, c)} 从 {label(c, before.get(c))} 改成 {label(c, after.get(c))}', f'{names.get(c, c)}: {label(c, before.get(c))} to {label(c, after.get(c))}') for c in columns)


def _op(rec: dict) -> str:
    """What a request does: edit, create or delete (a request made before R12a is an edit; an undo of a create is a delete, of a delete a create)."""
    return rec.get('op') or 'edit'


def _shown_columns(conn, t: dict, user: dict | None, values: dict) -> list[str]:
    """The type's properties (not the key) that are in `values` and this person may read, in the type's order: what a create or a delete is shown with."""
    hidden = hidden_columns(conn, type_id(t['english_name']), user) if user is not None else set()
    return [p['column'] for p in t['properties'] if p['column'] not in t['key'] and p['column'] in values and p['column'] not in hidden]


def _named_columns(content: dict, t: dict, values: dict) -> list[str]:
    """The properties a log line or a notice about this action may name, in the type's order: what the action reads (a delete reads them all), since the log and
    the notices go to everyone who may see the action, and seeing it says nothing about other columns."""
    allowed = None if kind_of(content) == 'delete' else set(content['properties'])
    return [p['column'] for p in t['properties'] if p['column'] not in t['key'] and p['column'] in values and (allowed is None or p['column'] in allowed)]


def _of_type(t: dict, values: dict) -> dict:
    """Only the type's own properties of a stored row: the dataset may hold columns the type does not take up, and a request shows nothing beyond the type."""
    columns = {p['column'] for p in t['properties']}
    return {c: v for c, v in values.items() if c in columns}


def _subject(op: str, current: dict | None, key: dict, before: dict, after: dict) -> dict | None:
    """The row a request is about, for who may read it: the object as it is now; while it is not there, the row a create would add or a delete removed."""
    if current is not None:
        return current
    if op == 'create':
        return {**after, **key}
    if op == 'delete':
        return before or None
    return None


def _texts(conn, op: str, t: dict, user: dict | None, before: dict, after: dict) -> tuple[str, str, str]:
    """(before_text, after_text, change_text) of a request as this person reads it."""
    english = t['english_name']
    if op == 'create':
        shown = _pairs(conn, english, _shown_columns(conn, t, user, after), after)
        return tr('（还没有）', 'does not exist yet'), shown, tr(f'新建：{shown}', f'Create: {shown}')
    if op == 'delete':
        shown = _pairs(conn, english, _shown_columns(conn, t, user, before), before)
        return shown, tr('（删除）', 'deleted'), tr(f'删除：{shown}', f'Delete: {shown}')
    columns = list(after)
    return _pairs(conn, english, columns, before), _pairs(conn, english, columns, after), _change(conn, english, columns, before, after)


def record_view(conn, rec: dict, user: dict | None, light: bool = False) -> dict | None:
    """One record as a page shows it; None when this person may not read the object it is about (a person never reads a row a rule keeps from them). A column
    kept from them is left out of what a create or a delete shows."""
    action = element_row(conn, rec['action_id'])
    type_row = element_row(conn, rec['type_id'])
    if action is None or type_row is None or reads_hidden(conn, rec['action_id'], user, _content(action)):   # an action on a column kept from them: none of its records
        return None
    content, t = _content(action), _content(type_row)
    op = _op(rec)
    dataset = current_dataset(conn, rec['dataset'])
    key, before, after = json.loads(rec['key_json']), json.loads(rec['before_json']), json.loads(rec['after_json'])
    current = _find(conn, t, dataset, key, ambiguous_as_missing=True, reader=user) if dataset else None
    if op == 'create' and rec['state'] != 'approved':   # a create not written yet is about the row it would add: a row its key already names may be one kept from the reader
        current = None
    elif current is not None and not _may_read(conn, type_row, current, user):   # a row kept from the reader is not there for them: the record reads as one whose row is gone
        current = None
    if not _may_read(conn, type_row, _subject(op, current, key, before, after), user):
        return None
    steps = json.loads(rec['steps_json'])['steps'] if op == 'chain' and rec.get('steps_json') else None
    if op == 'chain' and (steps is None or not chain_readable(conn, steps, user, rec['state'] == 'approved')):   # it quotes every object its steps reach
        return None
    hidden = hidden_columns(conn, type_row['element_id'], user) if user is not None else set()
    before, after = ({c: v for c, v in _of_type(t, d).items() if c not in hidden} for d in (before, after))
    before_text, after_text, change_text = _texts(conn, op, t, user, before, after)
    if steps is not None:
        change_text = tr('；', '; ').join(_plan_text(conn, p) for p in steps)
    same_person = user is not None and rec['submitted_by_user_id'] is not None and user['id'] == rec['submitted_by_user_id']
    rule = two_person(conn)
    agent = agent_of(conn, rec['id'])   # an agent's request: its token's owner never decides it (agent_requests)
    child = rec.get('batch_id') is not None   # decided and withdrawn with its batch (action_batches)
    can_decide = (not child and rec['state'] == 'pending' and user is not None and user['role'] != 'viewer' and not (same_person and (rule['active'] or agent is not None)))
    return {'id': rec['id'], 'action': content['name'], 'kind': op, 'type': t['english_name'], 'type_name': t['name'], 'object': _object_text(t, key), 'key': key,
            'before_text': before_text, 'after_text': after_text, 'change_text': change_text, 'before': before, 'after': after, 'reason': rec['reason'],
            'state': rec['state'], 'submitted_by': rec['submitted_by'], 'submitted_at': rec['submitted_at'], 'decided_by': rec['decided_by'], 'decided_at': rec['decided_at'],
            'note': rec['note'], 'why': rec['why'], 'new_version': rec['new_version'], 'dataset': rec['dataset'], 'dataset_version': rec['dataset_version'],
            'dataset_now': dataset['version'] if dataset else None, 'stale': rec['state'] == 'pending' and (dataset is None or dataset['version'] != rec['dataset_version']),
            'can_decide': can_decide, 'can_withdraw': not child and rec['state'] in ('pending', 'needs_look') and same_person, 'undo_of': rec.get('undo_of'),
            **({'batch': rec['batch_id']} if child else {}),
            'can_undo': rec['state'] == 'approved' and op != 'chain' and user is not None and user['role'] != 'viewer' and _undone_by(conn, rec['id']) is None,
            **({'agent': agent} if agent is not None else {}),
            **({'steps': [{'step': p['step'], 'op': p['op'], 'type': p['type'], 'type_name': _type_name(conn, p['type']), 'relation': p.get('relation'), 'count': p['count'],
                           'objects': p['objects'], 'says': _plan_text(conn, p)} for p in steps]} if steps is not None else {})}


def open_records(conn, user: dict | None) -> list[dict]:
    """The records waiting for a person's look (pending, or needs another look) that they may read, newest first."""
    expire_old(conn)
    out = []
    if user is not None and user['role'] == 'viewer':
        return out
    for rec in _records(conn, "state IN ('pending', 'needs_look') AND batch_id IS NULL"):   # a batch's children wait under their batch (action_batches.open_batches)
        view = record_view(conn, rec, user)
        if view:
            out.append(view)
    return out


def expired_line(conn, rec: dict) -> None:
    log_line(conn, 'system', rec['action_id'], 'action_expired', after={'record': rec['id'], 'text': tr(f'#{rec["id"]}（{rec["submitted_by"]} 提交）{EXPIRE_DAYS} 天没人处理，过期了', f'#{rec["id"]} (submitted by {rec["submitted_by"]}) expired after {EXPIRE_DAYS} days without anyone acting on it')}, user_id=None)


def expire_old(conn) -> None:
    """A pending record nobody decided in EXPIRE_DAYS ends as expired (the log says so); a batch's children expire with their batch (action_batches)."""
    cutoff = (datetime.now(timezone.utc) - timedelta(days=EXPIRE_DAYS)).isoformat(timespec='seconds')
    from ontology_poc_generator import action_batches   # it reads this module
    action_batches.expire_old(conn, cutoff)
    for rec in _records(conn, "state = 'pending' AND submitted_at < ? AND batch_id IS NULL", (cutoff,)):
        conn.execute('BEGIN IMMEDIATE')
        try:
            if conn.execute("UPDATE action_record SET state = 'expired', decided_at = ? WHERE id = ? AND state = 'pending'", (now_text(), rec['id'])).rowcount:
                expired_line(conn, rec)
            conn.execute('COMMIT')
        except BaseException:
            conn.execute('ROLLBACK')
            raise


# --- running an action ---------------------------------------------------------------------------------------------------------------------------------

def _refuse(conn, who: str | None, element_id: str, message: str, attempt: dict, status: int = 409, change: str = 'action_refused', record: int | None = None,
            code: str | None = None):
    """Write the refused attempt to the action's log (who, what was asked, why), then raise it; `code`: a rights refusal's reason code, said in the reply."""
    what = {'submit': tr('提交', 'submit'), 'approve': tr('批准', 'approve'), 'reject': tr('驳回', 'reject'), 'undo': tr('撤销', 'undo')}[attempt['op']]
    log_line(conn, who or tr('未署名', 'unsigned'), element_id, change, after={'record': record, 'text': tr(f'{who or "未署名"} 的{what}被拒：{message}', f'{who or "unsigned"}: {what} refused: {message}'), 'reason': message, 'attempt': attempt})
    raise TypeRefused(message, status, {'code': code} if code else None)


def _fits(kind: str, wanted: str) -> bool:
    return wanted == 'text' or kind == wanted or (wanted == 'decimal' and kind == 'integer') or (wanted == 'datetime' and kind == 'date')


def _check_values(conn, content: dict, t: dict, params, user: dict | None = None, everyone: bool = True) -> tuple[dict, str | None]:
    """(the values as strings, what is wrong in words or None): a value for every written property and no other, of the property's type, a code column's from its
    meanings."""
    if params is None and not content['properties']:   # a create that asks for the key alone
        params = {}
    if not isinstance(params, dict):
        return {}, tr('要给出每个属性的新值', 'Give a new value for each property')
    props = {p['column']: p for p in t['properties']}
    extra = [c for c in params if c not in content['properties']]
    if extra:
        return {}, tr(f'这个行为不改“{tr("、", ", ").join(extra)}”', f'This action does not change {", ".join(extra)}')
    out = {}
    for column in content['properties']:
        value = params.get(column)
        text = str(value).strip() if isinstance(value, (str, int, float)) and not isinstance(value, bool) else ''
        if not text:
            return {}, tr(f'“{props[column]["name"]}”要给一个新值', f'"{props[column]["name"]}" needs a new value')
        if len(text) > MAX_VALUE or '\n' in text:
            return {}, tr(f'“{props[column]["name"]}”的新值最多 {MAX_VALUE} 个字，不能换行', f'The new value of "{props[column]["name"]}" must be at most {MAX_VALUE} characters, on one line')
        if props[column]['enum']:
            labels = meaning_labels(conn, content['type'], column)
            if text not in labels:
                return {}, tr(f'“{props[column]["name"]}”的值“{text}”不是它的含义里的取值：{tr("、", ", ").join(f"{v}（{l}）" for v, l in sorted(labels.items()))}', f'The value "{text}" of "{props[column]["name"]}" is not one of its meanings: {", ".join(f"{v} ({l})" for v, l in sorted(labels.items()))}')
        elif not _fits(infer_type([text]), props[column]['type']):
            return {}, tr(f'“{props[column]["name"]}”的值“{text}”不能当{TYPE_NAME.get(props[column]["type"], props[column]["type"])}用', f'The value "{text}" of "{props[column]["name"]}" cannot be used as {TYPE_NAME.get(props[column]["type"], props[column]["type"])}')
        source = (content.get('choices') or {}).get(column)
        if source:
            values, other = _allowed_values(conn, source, user, everyone)
            if _canonical(text) not in {_canonical(v) for v in values}:
                return {}, tr(f'“{props[column]["name"]}”的值“{text}”不在“{other["name"] if other else source["type"]}”的“{source["column"]}”里', f'The value "{text}" of "{props[column]["name"]}" is not in "{source["column"]}" of "{other["name"] if other else source["type"]}"')
        out[column] = text
    return out, None


def _reason(payload) -> str:
    reason = payload.get('reason')
    return reason.strip() if isinstance(reason, str) else ''


def insert_record(conn, rec: dict, who: str | None, user: dict | None, log_after: dict) -> int:
    """A pending request and its log line, inside the caller's write (an agent's request keeps its own line in the same write: agent_requests)."""
    if rec.get('undo_of') is not None and _undone_by(conn, rec['undo_of']) is not None:   # again inside the write: two undos sent at once make one request
        raise TypeRefused(tr(f'#{rec["undo_of"]} 已经撤销过，或者有一条撤销在等批准', f'#{rec["undo_of"]} has already been undone, or an undo is waiting for approval'), 409)
    record_id = conn.execute('INSERT INTO action_record(action_id, action_version, type_id, dataset, dataset_version, key_json, before_json, after_json, reason, state, submitted_by,'
                             " submitted_by_user_id, submitted_at, undo_of, op, steps_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?, ?, ?, ?)",
                             (rec['action_id'], rec['action_version'], rec['type_id'], rec['dataset'], rec['dataset_version'], json.dumps(rec['key'], ensure_ascii=False),
                              json.dumps(rec['before'], ensure_ascii=False), json.dumps(rec['after'], ensure_ascii=False), rec['reason'], who, user['id'] if user else None,
                              now_text(), rec.get('undo_of'), rec['op'], json.dumps(rec['steps'], ensure_ascii=False) if rec.get('steps') is not None else None)).lastrowid
    log_line(conn, who or tr('未署名', 'unsigned'), rec['action_id'], 'action_submitted', after={'record': record_id, **log_after})
    return record_id


def _insert(conn, rec: dict, who: str | None, user: dict | None, log_after: dict) -> int:
    """A pending request and its log line, as one write."""
    conn.execute('BEGIN IMMEDIATE')
    try:
        record_id = insert_record(conn, rec, who, user, log_after)
        conn.execute('COMMIT')
    except BaseException:
        conn.execute('ROLLBACK')
        raise
    return record_id


class SubmitRefused(Exception):
    """A check a submit makes did not pass: str() says why in the words the submit uses, `status` is the HTTP status, `check` names the check."""

    def __init__(self, message: str, status: int = 409, check: str = ''):
        super().__init__(message)
        self.status, self.check = status, check


def check_submit(conn, row: dict, payload: dict, who: str | None, user: dict | None, index: dict | None = None) -> dict:
    """Every check a submit makes, in its order and its words, writing nothing: SubmitRefused for the first that fails, else {'record', 'log', 'type', 'found'}: the
    pending record a submit inserts and what its log line says. `row` is the action as _action_row read it for this person. The assistant's drafts
    (action_drafts) and the agents' requests call this too. A create on a key only a row this person may not read holds goes on as one on a key nobody holds
    (to them that row is not there): it waits for review like any request, and the approval finds the key taken and sends it to needs another look. `index`:
    key_index of the type's current dataset for this person, read once for many submits on one version (action_batches); without it, as before."""
    content, element_id = _content(row), row['element_id']
    kind = kind_of(content)

    def refuse(message, status=409, check=''):
        raise SubmitRefused(message, status, check)
    if row['state'] != 'confirmed':
        refuse(tr(f'这个行为{STATE_WORDS.get(row["state"], row["state"])}，要另一位建设者确认之后才能提交', f'This action {STATE_WORDS.get(row["state"], row["state"])}, so another builder must confirm it before it can be submitted'), check='confirmed')
    type_row = element_row(conn, type_id(content['type']))
    t = _content(type_row)
    if type_row['state'] != 'confirmed':
        refuse(tr(f'“{t["name"]}”现在不是已确认的状态，不能提交', f'"{t["name"]}" is not confirmed now, so this cannot be submitted'), check='type_confirmed')
    submitters = content.get('submitters') or []
    if submitters and (user is None or user['id'] not in submitters):
        people = {u['id']: u['display_name'] for u in list_users(conn)}
        refuse(tr(f'只有{tr("、", ", ").join(people.get(i, f"#{i}") for i in submitters)}可以提交这个行为', f'Only {", ".join(people.get(i, f"#{i}") for i in submitters)} can submit this action'), 403, 'submitter')
    dataset = current_dataset(conn, t['dataset'])
    if dataset is None:
        refuse(tr(f'数据集“{t["dataset"]}”已经不在了', f'The dataset "{t["dataset"]}" is gone'), check='dataset')
    key = payload.get('key')
    if not isinstance(key, dict) or set(key) != set(t['key']) or any(not isinstance(v, (str, int, float)) or isinstance(v, bool) or not str(v).strip() for v in key.values()):
        refuse(tr(f'要用主键“{" + ".join(t["key"])}”指定是哪一个对象', f'Name the object with the key "{" + ".join(t["key"])}"'), 400, 'key')
    reason = _reason(payload)
    if len(reason) > MAX_REASON or '\n' in reason:
        refuse(tr(f'理由最多 {MAX_REASON} 个字，不能换行', f'The reason must be at most {MAX_REASON} characters, on one line'), 400, 'reason')
    if kind == 'delete' and not reason:
        refuse(tr('删除要写理由：删掉的对象之后要能说清为什么删', 'A delete needs a reason, so it can later be explained why the object was deleted'), 400, 'reason')
    props = {p['column']: p for p in t['properties']}
    names = {c: p['name'] for c, p in props.items()}
    found = _find(conn, t, dataset, key, reader=user, index=index)   # their rows: a key a row they may not read repeats is the key of their row to them (the approval stops it)
    english = content['type']
    if kind == 'chain':
        return _check_chain_submit(conn, row, content, t, type_row, dataset, found, payload, who, user, reason, refuse)
    if kind == 'create':
        if found is not None and _may_read(conn, type_row, found, user):   # a key held only where they may not read is free to them: the approval stops it (decide)
            refuse(tr(f'已经有 {_object_text(t, {c: found[c] for c in t["key"]})}：新建不会改写已有的对象，要改它请用改的行为', f'{_object_text(t, {c: found[c] for c in t["key"]})} already exists: create does not overwrite an existing object; use a change action to edit it'), check='key_taken')
        keyed = {c: str(key[c]).strip() for c in t['key']}
        for c in t['key']:
            if len(keyed[c]) > MAX_VALUE or '\n' in keyed[c] or not _fits(infer_type([keyed[c]]), props[c]['type']):
                refuse(tr(f'主键“{names[c]}”的值“{keyed[c][:40]}”不能当{TYPE_NAME.get(props[c]["type"], props[c]["type"])}用', f'The value "{keyed[c][:40]}" of the key "{names[c]}" cannot be used as {TYPE_NAME.get(props[c]["type"], props[c]["type"])}'), 400, 'value')
            labels = meaning_labels(conn, english, c) if props[c]['enum'] else None
            if labels is not None and keyed[c] not in labels:
                refuse(tr(f'主键“{names[c]}”的值“{keyed[c][:40]}”不是它的含义里的取值：{tr("、", ", ").join(f"{v}（{l}）" for v, l in sorted(labels.items()))}', f'The value "{keyed[c][:40]}" of the key "{names[c]}" is not one of its meanings: {", ".join(f"{v} ({l})" for v, l in sorted(labels.items()))}'), 400, 'value')
        after, wrong = _check_values(conn, content, t, payload.get('params'), user, everyone=False)
        if wrong:
            refuse(wrong, 400, 'value')
        limit = restriction(conn, type_row['element_id'], user)
        if limit is not None and not keeps({**after, **keyed}, limit):
            refuse(tr('新对象不在你看得到的范围里：行规则会把它挡在你外面，换成你能看到的值', 'The new object would be outside what you can see: a row rule keeps it from you. Use values you can see'), 409, 'row_rule')
        before, shown = {}, _object_text(t, keyed)
        text = tr(f'{who} 提交“{content["name"]}”：新建 {shown}，{_pairs(conn, english, list(after), after)}', f'{who} submitted "{content["name"]}": create {shown}, {_pairs(conn, english, list(after), after)}')
    else:
        if found is None or not _may_read(conn, type_row, found, user):
            refuse(tr('没有这个对象，或者你看不到它', 'There is no such object, or you cannot see it'), 404, 'object')
        keyed = {c: found[c] for c in t['key']}
        shown = _object_text(t, keyed)
        failed = [c for c in conditions_of(content) if not _holds(c, found.get(c['column']), props[c['column']]['type'])]
        if failed:
            c = failed[0]
            label = _label(conn, english, c["column"], found.get(c["column"]))
            refuse(tr(f'条件不满足：{shown} 的“{names[c["column"]]}”现在是“{label}”，这个行为要 {_phrase(conn, english, names, c)}',
                      f'The condition is not met: "{names[c["column"]]}" of {shown} is now "{label}", and this action needs {_phrase(conn, english, names, c)}'), check='condition')
        unmet = order_failed(conn, content, t['key'], found)
        if unmet is not None:
            refuse(_order_text(unmet, shown), check=unmet['op'])
        if kind == 'edit':
            after, wrong = _check_values(conn, content, t, payload.get('params'), user, everyone=False)   # only the values they may read: a refusal tells nothing of the rest
            if wrong:
                refuse(wrong, 400, 'value')
            clash = conflict_with_actions(conn, type_row['element_id'], content['properties'])
            if clash:
                refuse(clash, check='rule_clash')
            before = {c: found.get(c) for c in content['properties']}
            if all(_canonical(before[c]) == _canonical(after[c]) for c in after):
                refuse(tr(f'{shown} 已经是这些值了，没有要改的：{_pairs(conn, english, list(before), before)}', f'{shown} already has these values, so there is nothing to change: {_pairs(conn, english, list(before), before)}'), check='nothing_to_change')
            text = tr(f'{who} 提交“{content["name"]}”：{shown}，{_pairs(conn, english, list(before), before)} → {_pairs(conn, english, list(after), after)}', f'{who} submitted "{content["name"]}": {shown}, {_pairs(conn, english, list(before), before)} → {_pairs(conn, english, list(after), after)}')
        else:
            if payload.get('params') not in (None, {}):
                refuse(tr('删除行为不带参数：删掉的是整个对象', 'A delete action takes no values: it deletes the whole object'), 400, 'value')
            before, after = dict(found), {}   # the whole row, every column: an undo puts this back
            text = tr(f'{who} 提交“{content["name"]}”：删除 {shown}（{_pairs(conn, english, _named_columns(content, t, before), before)}）', f'{who} submitted "{content["name"]}": delete {shown} ({_pairs(conn, english, _named_columns(content, t, before), before)})')
    text += tr(f'（{reason}）', f' ({reason})') if reason else ''
    return {'record': {'action_id': element_id, 'action_version': row['version'], 'type_id': type_row['element_id'], 'dataset': dataset['name'],
                       'dataset_version': dataset['version'], 'key': keyed, 'before': before, 'after': after, 'reason': reason, 'op': kind},
            'log': {'text': text, 'object': shown, 'before': _of_type(t, before), 'after': _of_type(t, after), 'dataset_version': dataset['version'], 'kind': kind},
            'type': t, 'type_row': type_row, 'found': found, 'dataset': dataset}


# --- running a chain ----------------------------------------------------------------------------------------------------------------------------------

class ChainStop(Exception):
    """A step of a chain cannot run: str() says which and why, `status` and `check` as SubmitRefused's, `step` its number (0: the object the chain is on);
    `taken`, for a created key that is taken: (the type's row, the row that holds the key, the object in words); `repeated`, for one more than one row holds
    at the approval: (the type's row, those rows, the object in words)."""

    def __init__(self, message: str, status: int = 409, check: str = 'step', step: int = 0):
        super().__init__(message)
        self.status, self.check, self.step, self.taken, self.repeated = status, check, step, None, None


def _unreadable() -> str:
    """Why a step stops on an object the runner may not read or write: the same words whichever object, and no key, value or count of it."""
    return tr('它会碰到你不能读或不能写的对象，整条链没有写入', 'it would touch objects you may not read or write, so nothing in the chain was written')


def plan_step(conn, content: dict, t: dict, root: dict, i: int, step: dict, params: dict, user: dict | None, version: int | None = None, everyone: bool = False) -> dict:
    """Step `i` of a chain on the data as it is now, run by `user` on the object `root` of type `t`: {'step', 'op', 'type', 'type_id', 'relation', 'dataset',
    'version', 'key_columns', 'count', 'objects': [{'key', 'before', 'after'}], 'changes', 'model_written'} and '_rows', the rows to write by key. ChainStop when
    it cannot run: its relation or type not confirmed, its dataset not at `version` (the one the submit read), a value that does not fit, an object `user` may
    not read or would write out of what they may read, a created key that is taken. `everyone`: a value is checked against every row (the approval). At the
    submit (not `everyone`) a row a rule keeps from `user` is not there for them, as PostgreSQL row-level security reads it: the objects a step reaches are
    the ones they may read, and a key only such a row holds is free; the approval runs the step again over what the approver reads, and _decide_chain stops
    it where that is not what the request showed."""
    def stop(message: str, status: int = 409, check: str = 'step') -> ChainStop:
        return ChainStop(tr(f'第 {i} 步：{message}', f'Step {i}: {message}'), status, check, i)
    op = step['op']
    here, there = [], []
    if op == 'set':
        other_row = element_row(conn, type_id(content['type']))
    else:
        relation = _relation_row(conn, step['relation'])
        ends = _ends(_content(relation), content['type']) if relation is not None else None
        if relation is None or relation['state'] != 'confirmed' or ends is None:
            raise stop(tr(f'它走的关系“{step["relation"]}”现在不是已确认的状态', f'the relation "{step["relation"]}" it follows is not confirmed now'), check='relation_confirmed')
        here, english, there = ends
        other_row = element_row(conn, type_id(english))
    if other_row is None or other_row['state'] != 'confirmed':
        raise stop(tr('它写的对象类型现在不是已确认的状态', 'the object type it writes is not confirmed now'), check='type_confirmed')
    other = _content(other_row)
    english = other['english_name']
    copy = step.get('copy') or {}
    written = [*step['properties'], *copy]
    hidden = hidden_columns(conn, other_row['element_id'], user) if user is not None else set()
    if not _visible(conn, other_row, user) or {*written, *there, *other['key']} & hidden:
        raise stop(_unreadable(), 403, 'step_access')
    dataset = current_dataset(conn, other['dataset'])
    if dataset is None:
        raise stop(tr(f'数据集“{other["dataset"]}”已经不在了', f'the dataset "{other["dataset"]}" is gone'), check='dataset')
    if version is not None and dataset['version'] != version:
        raise stop(tr(f'{dataset["name"]} 现在是第 {dataset["version"]} 版，提交时读的是第 {version} 版', f'{dataset["name"]} is now version {dataset["version"]}; the submission read version {version}'), check='moved')
    if op != 'create':
        clash = conflict_with_actions(conn, other_row['element_id'], written)
        if clash:
            raise stop(clash, check='rule_clash')
    values, wrong = _check_values(conn, {'type': english, 'properties': step['properties']}, other, {c: params.get(f'{i}:{c}') for c in step['properties']}, user, everyone)
    if wrong:
        raise stop(wrong, 400, 'value')
    props = {p['column']: p for p in other['properties']}
    for column, source in copy.items():
        text = '' if root.get(source) is None else str(root[source]).strip()
        if text and not _fits(infer_type([text]), props[column]['type']):
            raise stop(tr(f'抄来的值“{text[:40]}”不能当“{props[column]["name"]}”的{TYPE_NAME.get(props[column]["type"], props[column]["type"])}用', f'the copied value "{text[:40]}" cannot be used as {TYPE_NAME.get(props[column]["type"], props[column]["type"])} for "{props[column]["name"]}"'), 400, 'value')
        values[column] = text
    limit = restriction(conn, other_row['element_id'], user)
    if op == 'create':
        new = {**{c: root.get(h) for h, c in zip(here, there)}, **values}
        key = {c: new.get(c) for c in other['key']}
        if any(v is None or str(v).strip() == '' for v in key.values()):
            raise stop(tr('新对象的主键有空值', 'the new object has an empty key'), 400, 'value')
        if limit is not None and not keeps(new, limit):
            raise stop(_unreadable(), 403, 'step_access')
        try:   # the key resolved as an action submit resolves it (_find): two rows holding it are refused, never one of them picked. At the submit over the
            # runner's rows (a row kept from them is not there, nor a repeat it makes); the approval reads every row and stops it there (O5)
            taken = _find(conn, other, dataset, key, reader=False if everyone else user)
        except TypeRefused as exc:
            no = stop(str(exc), exc.status, 'key_taken')
            if everyone:   # the approval asks whether any of them is kept from the submitter (_decide_chain)
                no.repeated = (other_row, _find(conn, other, dataset, key, every=True), _object_text(other, key))
            raise no from None
        if taken is not None and (everyone or _may_read(conn, other_row, taken, user)):
            no = stop(tr(f'{_object_text(other, key)} 已经有了：新建不会改写已有的对象', f'{_object_text(other, key)} already exists: create does not overwrite an existing object')
                      if _may_read(conn, other_row, taken, user) else tr('要新建的对象的主键已经被占用了', 'the key of the object to create is already taken'), check='key_taken')
            no.taken = (other_row, taken, _object_text(other, key))   # the approval asks whether that row is kept from the submitter (_decide_chain)
            raise no
        objects, writes, changes = [{'key': key, 'before': {}, 'after': {c: new.get(c) for c in written}}], [new], True
    else:
        if op == 'set':
            rows = [root]
        else:   # the objects the relation reaches, matched as the explorer's related objects are (explorer._key: each column trimmed, a number in its plain form)
            from ontology_poc_generator.explorer import _key as relation_key   # the explorer reads this module's neighbours: imported where it is used
            link = relation_key(root, here)
            mark = reader_rows.whole_marker(dataset, 'write') if everyone else reader_rows.reader_marker(dataset, reader_rows.reader_of(conn, user).limit(conn, dataset['name']))   # the approval writes over every row; the submit reads the runner's
            rows = [] if link is None else [r for r in dataset_records(conn, dataset, mark) if relation_key(r, there) == link]
            if not everyone:   # the submit: a row kept from the runner is not there for them (the approval reads them all and stops on one the request did not show)
                rows = [r for r in rows if keeps(r, limit)]
        if any(not keeps(r, limit) or not keeps({**r, **values}, limit) for r in rows):
            raise stop(_unreadable(), 403, 'step_access')
        if len(rows) > MAX_CHAIN_OBJECTS:
            raise stop(tr(f'它找到的对象超过 {MAX_CHAIN_OBJECTS} 个，一条链一步不改这么多', f'it reaches more than {MAX_CHAIN_OBJECTS} objects, more than one step of a chain changes'), check='too_many')
        objects = [{'key': {c: r[c] for c in other['key']}, 'before': {c: r.get(c) for c in written}, 'after': {c: values[c] for c in written}} for r in rows]
        writes = [{**{c: r[c] for c in other['key']}, **values} for r in rows]
        changes = _changed(objects, written)
    marked = set(model_written_columns(conn, current_dataset(conn, t['dataset'])['id'])) if copy else set()
    return {'step': i, 'op': op, 'type': english, 'type_id': other_row['element_id'], **({'relation': step['relation']} if op != 'set' else {}), 'dataset': dataset['name'],
            'version': dataset['version'], 'key_columns': other['key'], 'count': len(objects), 'objects': objects, 'changes': changes,
            'model_written': [c for c, source in copy.items() if source in marked], '_rows': writes}


def _keys(objects: list[dict]) -> list[str]:
    """The keys of the objects a step names, in one order, to compare a step's plan at the approval with the request's."""
    return sorted(json.dumps(o['key'], sort_keys=True, ensure_ascii=False) for o in objects)


def _changed(objects: list[dict], written: list[str]) -> bool:
    """Whether a step's new values differ from any object's current ones, compared as values are everywhere (1 and 1.0 are one value)."""
    return any(_canonical(o['before'][c]) != _canonical(o['after'][c]) for o in objects for c in written)


def _advanced(root: dict, plan: dict) -> dict:
    """The root as the steps after `plan` read it: with the values a set step wrote (the steps are ordered: a later copy takes the new value)."""
    return {**root, **plan['_rows'][0]} if plan['op'] == 'set' else root


def _plan_text(conn, plan: dict) -> str:
    """One planned step in words: 2. 售后工单 2 个，处理状态 改成 已关闭 / 3. 新建 订单承诺 DD20260047 + 4."""
    name = _type_name(conn, plan['type'])
    after = plan['objects'][0]['after'] if plan['objects'] else {}
    pairs = _pairs(conn, plan['type'], list(after), after)
    if plan['op'] == 'create':
        made = _object_text({'name': name, 'key': plan['key_columns']}, plan['objects'][0]['key'])
        return tr(f'{plan["step"]}. 新建 {made}（{pairs}）', f'{plan["step"]}. create {made} ({pairs})')
    if not plan['objects']:
        return tr(f'{plan["step"]}. 没有找到 {name}，这一步不改什么', f'{plan["step"]}. no {name} found, so this step changes nothing')
    return tr(f'{plan["step"]}. {name} {plan["count"]} 个，改成 {pairs}', f'{plan["step"]}. {plan["count"]} {name}: set {pairs}')


def chain_readable(conn, steps: list[dict], user: dict | None, written: bool = True) -> bool:
    """Whether this person may read every object a chain's steps name (as they are now; a created one not there yet, as it would be): a request, and every log
    line about it, quotes them. `written` False: the chain was not approved, so a create step names the row it would add, whatever row its key names now (it
    may be one kept from the reader), as a create not written yet does (record_view)."""
    for step in steps:
        row = element_row(conn, step['type_id'])
        if row is None or not _visible(conn, row, user):
            return False
        limit = restriction(conn, row['element_id'], user)
        if limit is None:
            continue
        t = _content(row)
        dataset = current_dataset(conn, t['dataset'])
        records = dataset_records(conn, dataset, reader_rows.whole_marker(dataset, 'integrity')) if dataset else []   # each object found by its key over every row, then judged by the person's rule
        for o in step['objects']:
            found = rows_with_key(records, t['key'], o['key']) if written or step['op'] != 'create' else []
            if not keeps(found[0] if len(found) == 1 else {**o['before'], **o['after'], **o['key']}, limit):
                return False
    return True


def _check_chain_submit(conn, row: dict, content: dict, t: dict, type_row: dict, dataset: dict, found: dict | None, payload: dict, who: str | None, user: dict | None,
                        reason: str, refuse) -> dict:
    """check_submit for a chain: the object, its conditions, then every step planned as the approval will run it."""
    if found is None or not _may_read(conn, type_row, found, user):
        refuse(tr('没有这个对象，或者你看不到它', 'There is no such object, or you cannot see it'), 404, 'object')
    english = content['type']
    props = {p['column']: p for p in t['properties']}
    names = {c: p['name'] for c, p in props.items()}
    keyed = {c: found[c] for c in t['key']}
    shown = _object_text(t, keyed)
    failed = [c for c in conditions_of(content) if not _holds(c, found.get(c['column']), props[c['column']]['type'])]
    if failed:
        c = failed[0]
        label = _label(conn, english, c['column'], found.get(c['column']))
        refuse(tr(f'条件不满足：{shown} 的“{names[c["column"]]}”现在是“{label}”，这个行为要 {_phrase(conn, english, names, c)}',
                  f'The condition is not met: "{names[c["column"]]}" of {shown} is now "{label}", and this action needs {_phrase(conn, english, names, c)}'), check='condition')
    unmet = order_failed(conn, content, t['key'], found)
    if unmet is not None:
        refuse(_order_text(unmet, shown), check=unmet['op'])
    params = payload.get('params') if payload.get('params') is not None else {}
    if not isinstance(params, dict):
        refuse(tr('要给出每一步要写的值，写成 {"步:属性": 值}', 'Give the values each step writes, as {"step:property": value}'), 400, 'value')
    asked = [f'{i}:{c}' for i, step in enumerate(content['steps'], 1) for c in step['properties']]
    extra = [str(k) for k in params if k not in asked]
    if extra:
        refuse(tr(f'这条链不写“{"、".join(extra)}”', f'This chain does not write {", ".join(extra)}'), 400, 'value')
    try:
        planned, root = [], found
        for i, step in enumerate(content['steps'], 1):
            planned.append(plan_step(conn, content, t, root, i, step, params, user))
            root = _advanced(root, planned[-1])
    except ChainStop as stop:
        refuse(str(stop), stop.status, stop.check)
    if not any(p['changes'] for p in planned):
        refuse(tr(f'{shown} 和它连着的对象已经是这些值了，链没有要改的', f'{shown} and the objects it reaches already have these values, so the chain has nothing to change'), check='nothing_to_change')
    before = {c: found.get(c) for c in content['properties']}
    after = {c: v for p in planned if p['op'] == 'set' for c, v in p['objects'][0]['after'].items()}
    said = tr('；', '; ').join(_plan_text(conn, p) for p in planned)
    text = tr(f'{who} 提交“{content["name"]}”：{shown}，{said}', f'{who} submitted "{content["name"]}": {shown}, {said}') + (tr(f'（{reason}）', f' ({reason})') if reason else '')
    steps = {'params': {k: params[k] for k in asked if k in params}, 'steps': [{k: v for k, v in p.items() if k != '_rows'} for p in planned]}
    return {'record': {'action_id': row['element_id'], 'action_version': row['version'], 'type_id': type_row['element_id'], 'dataset': dataset['name'],
                       'dataset_version': dataset['version'], 'key': keyed, 'before': before, 'after': after, 'reason': reason, 'op': 'chain', 'steps': steps},
            'log': {'text': text, 'object': shown, 'before': _of_type(t, before), 'after': _of_type(t, after), 'dataset_version': dataset['version'], 'kind': 'chain',
                    'steps': [{'step': p['step'], 'op': p['op'], 'type': p['type'], 'count': p['count']} for p in planned]},
            'type': t, 'type_row': type_row, 'found': found, 'dataset': dataset}


def _write_step(conn, content: dict, action: dict, rec: dict, plan: dict, who: str | None) -> dict:
    """Write one planned step as a new version of its dataset by key, inside the approval's write, keep the marks of what a model wrote (D36), and log the step
    with its objects before and after. A step that changes nothing writes no version and still has its line."""
    signer = who or tr('未署名', 'unsigned')
    was = current_dataset(conn, plan['dataset'])
    version, written = was['version'], False
    if plan['changes']:
        upload = plan_upload(conn, plan['dataset'], plan['_rows'], mode='update_by_key', key_columns=plan['key_columns'])
        if plan['op'] == 'create' and upload['changes'].get('added') != 1:
            raise ValueError(tr('新对象没有加进去', 'the new object was not added'))
        upload['changes'] = {**upload['changes'], 'action': {'id': content['name'], 'record': rec['id'], 'kind': 'chain', 'step': plan['step'], 'submitted_by': rec['submitted_by'], 'approved_by': who}}
        done = apply_upload(conn, upload, signer, origin=f'action:{content["name"]}')
        if done['created']:
            version, written = done['dataset']['version'], True
            carry_model_marks(conn, done['dataset'], [was], signer)   # a column that held what a model wrote still does
            conn.executemany("INSERT OR IGNORE INTO column_mark(dataset_id, column_name, mark) VALUES (?, ?, 'ai')", [(done['dataset']['id'], c) for c in plan['model_written']])
    log_line(conn, signer, action['element_id'], 'action_step', after={
        'record': rec['id'], 'step': plan['step'], 'op': plan['op'], 'type': plan['type'], 'step_type': plan['type_id'], 'relation': plan.get('relation'), 'dataset': plan['dataset'],
        'version': version, 'written': written, 'count': plan['count'], 'objects': plan['objects'], 'model_written': plan['model_written'],
        'text': tr(f'#{rec["id"]} 第 {plan["step"]} 步：', f'#{rec["id"]} step {plan["step"]}: ') + _plan_text(conn, plan) + (tr(f'；{plan["dataset"]} 有了第 {version} 版', f'; {plan["dataset"]} now has version {version}') if written else '')})
    return {**plan, 'version': version, 'written': written}


def _decide_chain(conn, rec: dict, action: dict, content: dict, type_row: dict, t: dict, key: dict, who: str | None, user: dict | None, note: str, refuse) -> dict:
    """Approve a chain: every step, then the write-back's queue, the record's state and the notices, as one write (BEGIN IMMEDIATE, all of it or none). The
    first step that cannot run rolls it all back: the request goes to needs_look saying which step and why, unless the step reaches an object this approver
    may not read, which is refused to them (and logged) while the request waits for another builder."""
    planned = json.loads(rec.get('steps_json') or '{}')
    params, was = planned.get('params') or {}, planned.get('steps') or []
    shown = _object_text(t, key)
    at, done = 0, []
    conn.execute('BEGIN IMMEDIATE')   # the caller holds the upload lock; another approval waits here for the whole chain
    try:
        dataset = current_dataset(conn, rec['dataset'])
        if dataset is None or dataset['version'] != rec['dataset_version']:
            raise ChainStop(tr(f'数据在提交后变了：{rec["dataset"]} 现在不是提交时读的第 {rec["dataset_version"]} 版', f'The data changed after the submission: {rec["dataset"]} is no longer version {rec["dataset_version"]}, the one the submission read'), check='moved')
        root = _find(conn, t, dataset, key)
        if root is None:
            raise ChainStop(tr(f'{shown} 已经不在数据里了', f'{shown} is no longer in the data'), check='object')
        unmet = order_failed(conn, content, t['key'], root)   # again inside the write: another approval or an undo may have landed since the submit
        if unmet is not None:
            raise ChainStop(_order_text(unmet, shown), check='order')
        if len(was) != len(content['steps']):
            raise ChainStop(tr('提交时的步骤和现在的定义对不上', 'The steps submitted do not match the definition now'), check='definition_changed')
        for i, step in enumerate(content['steps'], 1):
            at = i
            plan = plan_step(conn, content, t, root, i, step, params, user, was[i - 1]['version'], everyone=True)
            if _keys(plan['objects']) != _keys(was[i - 1].get('objects') or []):   # rows the request did not show (kept from its submitter): never written on its approval
                if _keys(_seen_by_submitter(conn, rec, plan)) == _keys(was[i - 1].get('objects') or []):   # only rows kept from the submitter differ: held (O5)
                    raise ChainStop(tr(f'第 {i} 步碰到提交人看不到的行，提交时没有列出它们', f'Step {i}: it reaches rows the submitter cannot read, which the request did not list'), check='held', step=i)
                raise ChainStop(tr(f'第 {i} 步：它现在碰到的对象和提交时列出的不一样', f'Step {i}: the objects it reaches now are not the ones the request listed'), check='moved', step=i)
            done.append(_write_step(conn, content, action, rec, plan, who))
            root = _advanced(root, done[-1])
        root_now = root
        version = current_dataset(conn, rec['dataset'])['version']
        from ontology_poc_generator.writeback import queue as queue_writeback   # in this write, so a chain rolled back queues nothing; sent after the commit (writeback.Sender)
        queue_writeback(conn, action, rec, root_now, version, who, user)
        what = tr('；', '; ').join(_plan_text(conn, p) for p in done)
        _write_state(conn, rec, 'approved', who, user, note, None, 'action_approved',
                     tr(f'{who} 批准了 #{rec["id"]}（{rec["submitted_by"]} 提交）：{shown}，{what}', f'{who} approved #{rec["id"]} ({rec["submitted_by"]} submitted it): {shown}, {what}'), version)
        from ontology_poc_generator.notices import counts_readable, deliver, email_queued, spec_of   # notices reads this module's records
        deliver(conn, action, rec['id'], root_now, lambda: tr(f'“{content["name"]}”：{shown}，{tr("；", "; ").join(_plan_text(conn, p) for p in done)}（{rec["submitted_by"]} 提交，{who} 批准）',
                                                              f'"{content["name"]}": {shown}, {"; ".join(_plan_text(conn, p) for p in done)} (submitted by {rec["submitted_by"]}, approved by {who})'), user,
                columns=_named_columns(content, t, root_now), readable=lambda person: chain_readable(conn, done, person))   # it quotes every step: only to who may read them all
        mailed = email_queued(conn, rec['id'])   # the sender is woken for these whoever approved
        queued = mailed if counts_readable(conn, t['english_name'], spec_of(conn, action['element_id']), user) else None   # told only to who reads what it was worked out over
        conn.execute('COMMIT')
    except ChainStop as stop:
        conn.execute('ROLLBACK')
        if stop.check == 'step_access':   # this approver may not read what the step reaches: refused to them; another builder may approve it
            refuse(str(stop), 403)
        if stop.check == 'held':
            _held(conn, rec, who, user, str(stop))
        if stop.check == 'key_taken' and stop.taken is not None and _kept_from_submitter(conn, rec, stop.taken[0], stop.taken[1]):
            _held(conn, rec, who, user, tr(f'第 {stop.step} 步要新建的 {stop.taken[2]} 的主键被一行提交人看不到的数据占着', f'Step {stop.step}: the key of {stop.taken[2]} to create is held by a row the submitter cannot read'))
        if stop.check == 'key_taken' and stop.repeated is not None and any(_kept_from_submitter(conn, rec, stop.repeated[0], r) for r in stop.repeated[1]):
            _held(conn, rec, who, user, tr(f'第 {stop.step} 步要新建的 {stop.repeated[2]} 的主键现在不止一行有，其中有提交人看不到的行', f'Step {stop.step}: more than one row holds the key of {stop.repeated[2]} to create, one of them a row the submitter cannot read'))   # O5
        why = tr(f'{stop}；整条链都没有写入', f'{stop}; nothing in the chain was written')
        _set_state(conn, rec, 'needs_look', who, user, note, why, 'action_needs_look', tr(f'{who} 要批准 #{rec["id"]}，但{why}', f'{who} tried to approve #{rec["id"]}, but {why}'))
        return {'state': 'needs_look', 'why': why}
    except (TypeRefused, RightsRefused):   # decided by someone else in between, or a refusal of this person: not a failed write
        conn.execute('ROLLBACK')
        raise
    except ValueError as exc:
        conn.execute('ROLLBACK')
        why = tr(f'第 {at} 步写入失败：{exc}；整条链都没有写入', f'Step {at}: the write failed: {exc}; nothing in the chain was written')
        _set_state(conn, rec, 'needs_look', who, user, note, why, 'action_failed', tr(f'{who} 批准 #{rec["id"]} 失败：{why}', f'{who} approved #{rec["id"]} but it failed: {why}'))
        raise TypeRefused(why, 409) from None
    except BaseException:
        conn.execute('ROLLBACK')
        raise
    from ontology_poc_generator import notice_email
    if mailed:   # sent by the service's sender, after the commit and outside the lock
        notice_email.wake(conn)
    versions = {p['dataset']: p['version'] for p in done if p['written']}
    problems = [recheck_after_write(conn, name, who or tr('未署名', 'unsigned')) for name in versions]   # as after an upload, once the versions stand
    return {'state': 'approved', 'version': version, 'dataset': rec['dataset'], 'versions': versions, 'recheck_error': next((p for p in problems if p), None), 'email_queued': queued}


def _kept_from_submitter(conn, rec: dict, type_row: dict, row: dict) -> bool:
    """Whether the person who submitted `rec` may not read this row now: the local no-sign-in person reads every row, and an account that is gone reads none."""
    if rec['submitted_by_user_id'] is None:
        return False
    submitter = get_user(conn, rec['submitted_by_user_id'])
    return submitter is None or not _may_read(conn, type_row, row, submitter)


def _seen_by_submitter(conn, rec: dict, plan: dict) -> list[dict]:
    """The objects a step planned at the approval reaches that the submitter of `rec` may read now: what their request could have listed."""
    type_row = element_row(conn, plan['type_id'])
    dataset = current_dataset(conn, plan['dataset'])
    records = dataset_records(conn, dataset, reader_rows.whole_marker(dataset, 'integrity'))   # each object found by its key over every row, then judged by the submitter's rule
    seen = []
    for o in plan['objects']:
        found = rows_with_key(records, plan['key_columns'], o['key'])
        if not found or not _kept_from_submitter(conn, rec, type_row, found[0]):
            seen.append(o)
    return seen


def _held(conn, rec: dict, who: str | None, user: dict | None, why: str):
    """O5: the approval found the key of a create held, or a chain reaching rows, that the submitter cannot read. Whatever the request then turned into would tell
    them so (a unique key held by a row they cannot see is the covert channel row-level security leaves), so nothing moves: the approver is told the truth
    (409), one line only admins read is written, and the request waits until the approver rejects it; the submitter reads that rejection, with its note, as
    any other."""
    conn.execute('BEGIN IMMEDIATE')
    try:
        log_line(conn, who or tr('未署名', 'unsigned'), rec['action_id'], 'action_held', after={
            'record': rec['id'], 'admins_only': True, 'submitted_by': rec['submitted_by'], 'why': why,
            'text': tr(f'{who} 要批准 #{rec["id"]}（{rec["submitted_by"]} 提交），但{why}：没有写入，等批准的人驳回', f'{who} tried to approve #{rec["id"]} (submitted by {rec["submitted_by"]}), but {why}: nothing was written, and it waits for the approver to reject it')})
        conn.execute('COMMIT')
    except BaseException:
        conn.execute('ROLLBACK')
        raise
    raise TypeRefused(tr(f'{why}：没有写入，这条提交仍在等待。请驳回它，提交人读到的只有你写的说明', f'{why}: nothing was written and the request still waits. Reject it; your note is all the submitter reads'), 409)


def _checked_over_every_row(conn, rec: dict, content: dict) -> list[str]:
    """The types (element ids) whose every row approving `rec` reads to decide it: a create's (is its key free?), and every type a chain reaches (which objects
    does each step reach, is a created key free?). An edit and a delete stand on the one row they name, which the approver must read."""
    op = _op(rec)
    if op == 'create':
        return [rec['type_id']]
    if op != 'chain':
        return []
    targets = [step_target(conn, content, step) for step in content.get('steps') or []]
    return list(dict.fromkeys([rec['type_id'], *(type_id(target[0]) for target in targets if target)]))


def submit(conn, payload: dict, who: str | None, user: dict | None) -> dict:
    """{action, key: {column: value}, params: {column: value}, reason?}: a pending record for another builder to approve. Refused (and logged) when the action is not
    confirmed, the person may not submit it or cannot read the object, a value does not fit, a condition does not hold, nothing would change, a create's key is taken,
    or a delete has no reason (check_submit makes every check, writing nothing; this writes the refusal or the record)."""
    row = _action_row(conn, payload.get('action'), user)
    attempt = {'op': 'submit', 'key': payload.get('key'), 'params': payload.get('params')}
    try:
        planned = check_submit(conn, row, payload, who, user)
    except SubmitRefused as no:
        _refuse(conn, who, row['element_id'], str(no), attempt, no.status)
    record_id = _insert(conn, planned['record'], who, user, planned['log'])
    return {'record': record_id, 'state': 'pending'}


def _write_state(conn, rec: dict, state: str, who: str | None, user: dict | None, note: str | None, why: str | None, change: str, text: str, new_version: int | None = None) -> None:
    """The record's new state and its log line, inside the caller's transaction."""
    if state in ('approved', 'rejected'):
        withheld('decide_actions')
    if conn.execute('UPDATE action_record SET state = ?, decided_by = ?, decided_by_user_id = ?, decided_at = ?, note = ?, why = ?, new_version = ? WHERE id = ? AND state IN (?, ?)',
                    (state, who, user['id'] if user else None, now_text(), note, why, new_version, rec['id'], 'pending', 'needs_look')).rowcount != 1:
        raise TypeRefused(tr('这条提交在你看过之后被处理了，请刷新', 'This submission was handled after you looked. Refresh'), 409)
    self_decided = rec['submitted_by_user_id'] is not None and user is not None and rec['submitted_by_user_id'] == user['id']
    log_line(conn, who or tr('未署名', 'unsigned'), rec['action_id'], change, after={'record': rec['id'], 'text': text + (tr('（提交人自己批准，没有第二个人）', ' (approved by the person who submitted it, with no second person)') if self_decided and state == 'approved' else ''),
                                                                   'submitted_by': rec['submitted_by'], 'decided_by': who, 'why': why, 'version': new_version, 'self_confirmed': self_decided and state == 'approved'})


def _set_state(conn, rec: dict, state: str, who: str | None, user: dict | None, note: str | None, why: str | None, change: str, text: str, new_version: int | None = None) -> None:
    conn.execute('BEGIN IMMEDIATE')
    try:
        _write_state(conn, rec, state, who, user, note, why, change, text, new_version)
        conn.execute('COMMIT')
    except BaseException:
        conn.execute('ROLLBACK')
        raise


def _moved(conn, t: dict, columns, then: dict, now: dict, word: str) -> list[str]:
    """'“金额”提交时是“1200”，现在是“1”', for each column whose value is not what it was."""
    names = _names(conn, t['english_name'])
    return [tr(f'“{names.get(c, c)}”{word}是“{_label(conn, t["english_name"], c, then.get(c))}”，现在是“{_label(conn, t["english_name"], c, now.get(c))}”', f'"{names.get(c, c)}" was "{_label(conn, t["english_name"], c, then.get(c))}" {word}, now "{_label(conn, t["english_name"], c, now.get(c))}"')
            for c in columns if _canonical(now.get(c)) != _canonical(then.get(c))]


def _datasets_written(rec: dict) -> list[str]:
    """The datasets an approval of this record writes: its type's, and for a chain every step's, as planned at the submit."""
    planned = json.loads(rec.get('steps_json') or '{}') if rec.get('steps_json') else {}
    return list(dict.fromkeys([rec['dataset'], *(s['dataset'] for s in planned.get('steps') or [] if isinstance(s, dict) and isinstance(s.get('dataset'), str))]))


def decide(conn, payload: dict, who: str | None, user: dict | None) -> dict:
    """{id, decision: 'approve' | 'reject', note?}: another builder (the submitter only when two-person confirmation is off) approves or rejects a pending record.
    Approving writes a new version of the dataset with the action on it, unless the data moved since the submit (an edit: the dataset or the object's values; a create:
    the key was taken; a delete: the object is gone or holds other values): then the record goes to needs_look and nothing is written. Refusals are logged.
    Approving a create, a chain or an undo that creates reads every row of the types it is checked over (_checked_over_every_row): a person a row rule limits on
    one of them may not (O6), refused before any row is read. A create key held, or a chain reaching rows, that the submitter cannot read is told to the
    approver only, and the record waits for their rejection (_held, O5)."""
    rec = _record(conn, payload.get('id'), user)
    expire_old(conn)
    rec = _record(conn, payload.get('id'), user)
    _not_a_child(rec)
    decision, note = payload.get('decision'), payload.get('note')
    note = note.strip() if isinstance(note, str) else ''
    if decision not in ('approve', 'reject') or len(note) > MAX_REASON or '\n' in note:
        raise TypeRefused(tr(f'要写 approve 或 reject，说明最多 {MAX_REASON} 个字，不能换行', f'Write approve or reject; a note is at most {MAX_REASON} characters, on one line'))
    action = element_row(conn, rec['action_id'])
    content = _content(action)
    op = _op(rec)
    attempt = {'op': 'approve' if decision == 'approve' else 'reject', 'record': rec['id']}
    refuse = lambda message, status=409: _refuse(conn, who, rec['action_id'], message, attempt, status, record=rec['id'])
    withheld('decide_actions')   # the function's own check, whatever route reached it: a custom role that withdrew decide_actions decides nothing
    if rec['state'] != 'pending' and not (rec['state'] == 'needs_look' and decision == 'reject'):
        ended = TrMap({'approved': ('已批准', 'approved'), 'rejected': ('已驳回', 'rejected'), 'withdrawn': ('已撤回', 'withdrawn'), 'expired': ('已过期', 'expired'), 'needs_look': ('需要再看（数据变了，只能驳回或撤回，再重新提交）', 'needs review (the data changed; it can only be rejected or withdrawn, then submitted again)')})[rec['state']]
        raise TypeRefused(tr(f'这条提交已经是“{ended}”，不能再{"批准" if decision == "approve" else "驳回"}', f'This submission is already "{ended}" and cannot be {"approved" if decision == "approve" else "rejected"} again'), 409)
    if user is not None and user['role'] == 'viewer':
        refuse(tr('查看者不能批准或驳回', 'A viewer cannot approve or reject'), 403)
    if two_person(conn)['active'] and user is not None and rec['submitted_by_user_id'] == user['id']:
        refuse(tr('这条是你自己提交的，要另一位建设者来批准或驳回；想收回可以撤回', 'You submitted this yourself, so another builder must approve or reject it. To take it back, withdraw it'), 403)
    if user is not None and rec['submitted_by_user_id'] == user['id'] and agent_of(conn, rec['id']) is not None:   # whatever the two-person switch says
        refuse(tr('这条是智能体用你的令牌提交的，要另一位建设者来批准或驳回；想收回可以撤回', 'An agent submitted this with your token, so another builder must approve or reject it. To take it back, withdraw it'), 403)
    if decision == 'approve' and any(restriction(conn, element_id, user) is not None for element_id in _checked_over_every_row(conn, rec, content)):   # O6: before any row is read
        refuse(tr('行规则只让你看到这里的一部分行：新建、链和会新建对象的撤销要对照全部的行来批准，要由不受行规则限制的建设者或管理员批准；你可以驳回',
                  'A row rule lets you read only some of the rows here: a create, a chain or an undo that creates is approved against every row, so a builder or an admin no row rule limits must approve it. You may reject it'), 403)
    type_row = element_row(conn, rec['type_id'])
    t = _content(type_row)
    dataset = current_dataset(conn, rec['dataset'])
    key = json.loads(rec['key_json'])
    before, after = json.loads(rec['before_json']), json.loads(rec['after_json'])
    found, repeated = _find(conn, t, dataset, key, every=True) if dataset else [], None
    if len(found) > 1:   # more than one row holds the key now
        unseen = [r for r in found if not _may_read(conn, type_row, r, user) or _kept_from_submitter(conn, rec, type_row, r)]
        if not unseen:   # every one of them read by both: refused as before (_find)
            _find(conn, t, dataset, key)
        repeated, found = found, next((r for r in found if _may_read(conn, type_row, r, user)), None)   # one a row someone here may not read: stopped below, after the checks every approval makes
    else:
        found = found[0] if found else None
    if not _may_read(conn, type_row, _subject(op, found, key, before, after), user):
        refuse(tr('没有这个对象，或者你看不到它', 'There is no such object, or you cannot see it'), 404)
    shown = _object_text(t, key)
    if decision == 'reject':
        _set_state(conn, rec, 'rejected', who, user, note, None, 'action_rejected',
                   tr(f'{who} 驳回了 #{rec["id"]}（{rec["submitted_by"]} 提交）：{shown}', f'{who} rejected #{rec["id"]} (submitted by {rec["submitted_by"]}): {shown}') + (tr(f'，{note}', f', {note}') if note else ''))
        return {'state': 'rejected'}
    for name in _datasets_written(rec):   # the approver writes the rows: they must be allowed to edit every type on what the approval writes (rights.may_write_dataset)
        verdict = rights.may_write_dataset(conn, user, name)
        if not verdict.ok:
            _refuse(conn, who, rec['action_id'], verdict.text, attempt, 403, record=rec['id'], code=verdict.code)
    if action['state'] != 'confirmed':
        refuse(tr(f'这个行为现在{STATE_WORDS.get(action["state"], action["state"])}，不能批准：先让它回到已确认', f'This action {STATE_WORDS.get(action["state"], action["state"])}, so this cannot be approved: get it confirmed again first'))
    if type_row['state'] != 'confirmed':
        refuse(tr(f'“{t["name"]}”现在不是已确认的状态，不能批准', f'"{t["name"]}" is not confirmed now, so this cannot be approved'))
    if op == 'edit':
        clash = conflict_with_actions(conn, rec['type_id'], content['properties'])
        if clash:
            refuse(clash)
    if rec['action_version'] != action['version']:   # the definition was changed (and confirmed again) after the submit: what was asked is not what the action now says
        why = tr('行为定义在提交后变了：现在的定义不是提交时的那一版，没有写入，请按现在的定义重新提交', 'The action definition changed after the submission: the current definition is not the version it was submitted on, so nothing was written. Submit again on the current definition')
        _set_state(conn, rec, 'needs_look', who, user, note, why, 'action_needs_look', tr(f'{who} 要批准 #{rec["id"]}，但{why}', f'{who} tried to approve #{rec["id"]}, but {why}'))
        return {'state': 'needs_look', 'why': why}
    if repeated is not None:   # the key is held by more than one row, one of them a row the approver or the submitter may not read (Leader's ruling: the conflict surfaces here)
        if any(not _may_read(conn, type_row, r, user) for r in repeated):   # O6: an approver a rule limits cannot approve it
            refuse(tr('行规则只让你看到这里的一部分行，这条提交要由不受行规则限制的建设者或管理员批准；你可以驳回',
                      'A row rule lets you read only some of the rows here, so a builder or an admin no row rule limits must approve this. You may reject it'), 403)
        _held(conn, rec, who, user, tr(f'{shown} 的主键现在不止一行有，其中有提交人看不到的行', f'{shown}: more than one row holds its key now, one of them a row the submitter cannot read'))   # O5
    if op == 'chain':
        return _decide_chain(conn, rec, action, content, type_row, t, key, who, user, note, refuse)
    english = t['english_name']
    moved = []
    if dataset is None:
        moved.append(tr(f'数据集“{rec["dataset"]}”已经不在了', f'The dataset "{rec["dataset"]}" is gone'))
    elif op == 'edit':
        if dataset['version'] != rec['dataset_version']:
            moved.append(tr(f'{dataset["name"]} 现在是第 {dataset["version"]} 版，提交时读的是第 {rec["dataset_version"]} 版', f'{dataset["name"]} is now version {dataset["version"]}; the submission read version {rec["dataset_version"]}'))
        if found is None:
            moved.append(tr(f'{shown} 已经不在数据里了', f'{shown} is no longer in the data'))
        else:
            moved += _moved(conn, t, before, before, found, tr('提交时', 'when submitted'))
    elif op == 'create':
        if found is not None:
            if _kept_from_submitter(conn, rec, type_row, found):   # O5: told to the approver only; the request waits for their rejection
                _held(conn, rec, who, user, tr(f'{shown} 的主键被一行提交人看不到的数据占着', f'{shown}: its key is held by a row the submitter cannot read'))
            moved.append(tr(f'{shown} 提交后已经有了：新建不会改写它', f'{shown} exists now, since the submission: create does not overwrite it'))
    elif found is None:
        moved.append(tr(f'{shown} 已经不在数据里了', f'{shown} is no longer in the data'))
    else:
        moved += _moved(conn, t, list(dict.fromkeys([*before, *found])), before, found, tr('提交时', 'when submitted'))
    if moved:
        why = tr('数据在提交后变了：' + tr('；', '; ').join(moved), 'The data changed after the submission: ' + '; '.join(moved))
        _set_state(conn, rec, 'needs_look', who, user, note, why, 'action_needs_look', tr(f'{who} 要批准 #{rec["id"]}，但{why}，没有写入', f'{who} tried to approve #{rec["id"]}, but {why}, so nothing was written'))
        return {'state': 'needs_look', 'why': why}
    if op == 'delete':
        written = {}
    elif op == 'create' and rec.get('undo_of') is not None:
        written = after   # an undo of a delete puts back the row that was removed, every column as it was
    else:
        written, wrong = _check_values(conn, content, t, after)
        if wrong:
            why = tr(f'现在写不进去：{wrong}', f'It cannot be written now: {wrong}')
            _set_state(conn, rec, 'needs_look', who, user, note, why, 'action_failed', tr(f'{who} 批准 #{rec["id"]} 失败：{why}', f'{who} approved #{rec["id"]} but it failed: {why}'))
            raise TypeRefused(why, 409)
    row_now = {**written, **key} if op == 'create' else found if op == 'delete' else {**found, **written}
    what_text = lambda: approved_what(conn, op, content, t, shown, before, after, found, row_now)   # in the language being spoken: the notice below is kept in both
    what = what_text()
    conn.execute('BEGIN IMMEDIATE')   # the new version, the record's approved state and its log line are one write: all of it or none (the caller holds the upload lock)
    try:
        unmet = order_failed(conn, content, t['key'], found) if found is not None and rec.get('undo_of') is None and op in ('edit', 'delete') else None
        if unmet is not None:   # again inside the write: another approval or an undo may have landed since the submit
            raise OrderMoved(_order_text(unmet, shown))
        if op == 'delete':
            wanted = tuple(_canonical(str(key[c])) for c in t['key'])
            rest = [r for r in dataset_records(conn, dataset, reader_rows.whole_marker(dataset, 'write')) if _key_of(r, t['key']) != wanted]   # the version the delete writes: every other row
            plan = plan_upload(conn, dataset['name'], rest, mode='overwrite')
        else:
            plan = plan_upload(conn, dataset['name'], [{**{c: (found or key)[c] for c in t['key']}, **written}], mode='update_by_key', key_columns=t['key'])
            if op == 'create' and plan['changes'].get('added') != 1:
                raise ValueError(tr(f'{shown} 没有加进去', f'{shown} was not added'))
        plan['changes'] = {**plan['changes'], 'action': {'id': content['name'], 'record': rec['id'], **({'kind': op} if op != 'edit' else {}), 'submitted_by': rec['submitted_by'], 'approved_by': who}}
        done = apply_upload(conn, plan, who or tr('未署名', 'unsigned'), origin=f'action:{content["name"]}')
        if not done['created']:
            raise ValueError(tr('写入没有改变任何数据', 'The write changed no data'))
        carry_model_marks(conn, done['dataset'], [dataset], who or tr('未署名', 'unsigned'))   # a column that held what a model wrote still does (D-1), as after a chain step
        version = done['dataset']['version']
        from ontology_poc_generator.writeback import queue as queue_writeback   # in this write, so a write that fails queues nothing; sent after the commit (writeback.Sender)
        queue_writeback(conn, action, rec, row_now, version, who, user)
        _write_state(conn, rec, 'approved', who, user, note, None, 'action_approved',
                     tr(f'{who} 批准了 #{rec["id"]}（{rec["submitted_by"]} 提交）：{what}；{dataset["name"]} 有了第 {version} 版', f'{who} approved #{rec["id"]} (submitted by {rec["submitted_by"]}): {what}; {dataset["name"]} now has version {version}'), version)
        from ontology_poc_generator.notices import counts_readable, deliver, email_queued, spec_of   # notices reads this module's records
        deliver(conn, action, rec['id'], row_now, lambda: tr(f'“{content["name"]}”：{what_text()}（{rec["submitted_by"]} 提交，{who} 批准）', f'"{content["name"]}": {what_text()} (submitted by {rec["submitted_by"]}, approved by {who})'), user,
                columns=_named_columns(content, t, row_now if op != 'delete' else found))
        # how many e-mails went to the sender, told to an approver who may read the notice's conditions (the number says whether they held)
        mailed = email_queued(conn, rec['id'])   # the sender is woken for these whoever approved
        queued = mailed if counts_readable(conn, english, spec_of(conn, action['element_id']), user) else None   # told only to who reads what it was worked out over
        conn.execute('COMMIT')
    except (TypeRefused, RightsRefused):   # decided by someone else in between, or a refusal of this person: not a failed write
        conn.execute('ROLLBACK')
        raise
    except OrderMoved as exc:
        conn.execute('ROLLBACK')
        why = tr(f'{exc}；没有写入', f'{exc}; nothing was written')
        _set_state(conn, rec, 'needs_look', who, user, note, why, 'action_needs_look', tr(f'{who} 要批准 #{rec["id"]}，但{why}', f'{who} tried to approve #{rec["id"]}, but {why}'))
        return {'state': 'needs_look', 'why': why}
    except ValueError as exc:
        conn.execute('ROLLBACK')
        why = tr(f'写入失败：{exc}', f'The write failed: {exc}')
        _set_state(conn, rec, 'needs_look', who, user, note, why, 'action_failed', tr(f'{who} 批准 #{rec["id"]} 失败：{why}', f'{who} approved #{rec["id"]} but it failed: {why}'))
        raise TypeRefused(why, 409) from None
    except BaseException:
        conn.execute('ROLLBACK')
        raise
    from ontology_poc_generator import notice_email
    if mailed:   # sent by the service's sender, never from this request or under its lock: the approval does not wait on a mail server
        notice_email.wake(conn)
    problem = recheck_after_write(conn, dataset['name'], who or tr('未署名', 'unsigned'))   # as after an upload, once the version stands
    return {'state': 'approved', 'version': version, 'dataset': dataset['name'], 'recheck_error': problem, 'email_queued': queued}


def approved_what(conn, op: str, content: dict, t: dict, shown: str, before: dict, after: dict, found: dict | None, row_now: dict) -> str:
    """What an approval wrote, in the words of its line and its notice: a create's new row, a delete's removed one, an edit's values before and after."""
    english = t['english_name']
    if op == 'create':
        return tr(f'新建 {shown}，{_pairs(conn, english, _named_columns(content, t, row_now), row_now)}', f'create {shown}, {_pairs(conn, english, _named_columns(content, t, row_now), row_now)}')
    if op == 'delete':
        return tr(f'删除 {shown}（{_pairs(conn, english, _named_columns(content, t, found), found)}）', f'delete {shown} ({_pairs(conn, english, _named_columns(content, t, found), found)})')
    return tr(f'{shown}，{_pairs(conn, english, list(before), before)} → {_pairs(conn, english, list(after), after)}', f'{shown}, {_pairs(conn, english, list(before), before)} → {_pairs(conn, english, list(after), after)}')


def _not_a_child(rec: dict) -> None:
    """A request made by a batch is decided and withdrawn only with its batch (action_batches)."""
    if rec.get('batch_id') is not None:
        raise TypeRefused(tr(f'这条提交属于批量 #{rec["batch_id"]}：请对整个批量批准、驳回或撤回', f'This submission belongs to batch #{rec["batch_id"]}: decide or withdraw the batch'), 409)


def _undone_by(conn, record_id: int) -> int | None:
    """The request that undoes this one and is waiting, needs another look, or was approved; None when there is none."""
    found = conn.execute("SELECT id FROM action_record WHERE undo_of = ? AND state IN ('pending', 'needs_look', 'approved') ORDER BY id DESC LIMIT 1", (record_id,)).fetchone()
    return found[0] if found else None


def undo(conn, payload: dict, who: str | None, user: dict | None) -> dict:
    """{id, reason?}: a new pending request that takes back what an approved request did, for another builder to approve like any other (decide): an edit's values
    written back, a created object deleted, a deleted row put back. Refused when the request is not approved, when an undo of it already waits or was approved, or
    when the object changed since (an edit's or a create's values are no longer what was written; a deleted key is in use again): then a person submits what they
    want from what is there now. A row a rule keeps from this person is not there for them (check_undo)."""
    rec = _record(conn, payload.get('id'), user)
    try:
        planned = check_undo(conn, rec, payload, who, user)
    except SubmitRefused as no:
        _refuse(conn, who, rec['action_id'], str(no), {'op': 'undo', 'record': rec['id']}, no.status, record=rec['id'])
    record_id = _insert(conn, planned['record'], who, user, planned['log'])
    return {'record': record_id, 'state': 'pending', 'undo_of': rec['id']}


def check_undo(conn, rec: dict, payload: dict, who: str | None, user: dict | None, index: dict | None = None) -> dict:
    """Every check an undo of the approved request `rec` makes, in its order and its words, writing nothing: SubmitRefused (with the check's name) for the first
    that fails, else {'record', 'log'}: the pending request an undo inserts and what its log line says. A person's undo (undo) and an agent's (agent_requests)
    both make it. A row this person may not read is not there for them, as at the submit (check_submit), whatever the request did: the undo of a delete whose
    key only such a row holds goes on as one on a free key (it waits for review, and the approval finds the key taken), and the undo of an edit or a create
    whose row is now such a row answers as one whose row is gone. The approval of the former finds the key held and is held for its submitter (decide, O5)."""

    def refuse(message, status=409, check=''):
        raise SubmitRefused(message, status, check)
    type_row = element_row(conn, rec['type_id'])
    t = _content(type_row)
    op = _op(rec)
    dataset = current_dataset(conn, rec['dataset'])
    key = json.loads(rec['key_json'])
    was, wrote = json.loads(rec['before_json']), json.loads(rec['after_json'])
    found = _find(conn, t, dataset, key, reader=user, index=index) if dataset else None
    if found is not None and not _may_read(conn, type_row, found, user):   # a row they may not read is not there for them, as at the submit (check_submit)
        found = None
    if not _may_read(conn, type_row, _subject(op, found, key, was, wrote), user):   # first: nothing about the request is said to someone who may not read its object
        refuse(tr('没有这个对象，或者你看不到它', 'There is no such object, or you cannot see it'), 404, 'object')
    if op == 'chain':
        refuse(tr('链不能一次撤销：要退回的改动，请按现在的数据另外提交', 'A chain cannot be undone in one request: submit the changes that take it back, on the current data'), check='chain')
    if rec['state'] != 'approved':
        refuse(tr('只有已批准的提交可以撤销：还在等批准的，提交的人可以撤回，别人可以驳回', 'Only an approved submission can be undone. One still waiting for approval can be withdrawn by whoever submitted it, or rejected by someone else'), check='not_approved')
    if _undone_by(conn, rec['id']) is not None:
        refuse(tr(f'#{rec["id"]} 已经撤销过，或者有一条撤销在等批准', f'#{rec["id"]} has already been undone, or an undo is waiting for approval'), check='undone')
    action = element_row(conn, rec['action_id'])
    content = _content(action)
    if action['state'] != 'confirmed':
        refuse(tr(f'这个行为现在{STATE_WORDS.get(action["state"], action["state"])}，要回到已确认才能提交撤销', f'This action {STATE_WORDS.get(action["state"], action["state"])}, so it must be confirmed again before an undo can be submitted'), check='confirmed')
    submitters = content.get('submitters') or []
    if submitters and (user is None or user['id'] not in submitters):   # an undo is a submit like any other
        people = {u['id']: u['display_name'] for u in list_users(conn)}
        refuse(tr(f'只有{tr("、", ", ").join(people.get(i, f"#{i}") for i in submitters)}可以提交这个行为，撤销也一样', f'Only {", ".join(people.get(i, f"#{i}") for i in submitters)} can submit this action, and the same goes for an undo'), 403, 'submitter')
    shown = _object_text(t, key)
    english = t['english_name']
    reason = _reason(payload)
    if len(reason) > MAX_REASON or '\n' in reason:
        refuse(tr(f'理由最多 {MAX_REASON} 个字，不能换行', f'The reason must be at most {MAX_REASON} characters, on one line'), 400, 'reason')
    if op == 'delete':
        if dataset is None:
            refuse(tr(f'数据集“{rec["dataset"]}”已经不在了', f'The dataset "{rec["dataset"]}" is gone'), check='dataset')
        if found is not None:
            refuse(tr(f'{shown} 删除后又有了：不能直接撤销，请按现在的数据另外处理', f'{shown} exists again since it was deleted: it cannot be undone directly; deal with it on the current data'), check='exists_again')
        new_op, before, after = 'create', {}, was
        text = tr(f'{who} 提交撤销 #{rec["id"]}（“{content["name"]}”）：把删掉的 {shown} 放回去', f'{who} submitted an undo of #{rec["id"]} ("{content["name"]}"): put back the deleted {shown}')
    else:
        if found is None:
            refuse(tr(f'{shown} 已经不在数据里了，没法撤销', f'{shown} is no longer in the data, so it cannot be undone'), check='object_gone')
        if op == 'edit' and set(wrote) != set(content['properties']):
            refuse(tr(f'行为的定义变了：#{rec["id"]} 改的是 {tr("、", ", ").join(wrote)}，现在这个行为改的是 {tr("、", ", ").join(content["properties"])}。不能用它撤销，请按现在的值另外提交', f'The action definition changed: #{rec["id"]} changed {", ".join(wrote)}, but this action now changes {", ".join(content["properties"])}. It cannot be used to undo; submit another change on the current values'), check='definition_changed')
        moved = _moved(conn, t, wrote, wrote, found, tr('批准时写成', 'when approved'))
        if moved:
            refuse(tr(f'{shown} 批准后又改过：{tr("；", "; ").join(moved)}。不能直接撤销，请按现在的值另外提交', f'{shown} was changed again after approval: {"; ".join(moved)}. It cannot be undone directly; submit another change on the current values'), check='changed_since')
        if op == 'create':
            new_op, before, after = 'delete', dict(found), {}
            text = tr(f'{who} 提交撤销 #{rec["id"]}（“{content["name"]}”）：删掉新建的 {shown}', f'{who} submitted an undo of #{rec["id"]} ("{content["name"]}"): delete the created {shown}')
        else:
            new_op, before, after = 'edit', {c: found.get(c) for c in wrote}, was
            text = tr(f'{who} 提交撤销 #{rec["id"]}（“{content["name"]}”）：{shown}，{_pairs(conn, english, list(before), before)} → {_pairs(conn, english, list(after), after)}', f'{who} submitted an undo of #{rec["id"]} ("{content["name"]}"): {shown}, {_pairs(conn, english, list(before), before)} → {_pairs(conn, english, list(after), after)}')
    text += tr(f'（{reason}）', f' ({reason})') if reason else ''
    return {'record': {'action_id': rec['action_id'], 'action_version': action['version'], 'type_id': rec['type_id'], 'dataset': dataset['name'],
                       'dataset_version': dataset['version'], 'key': key, 'before': before, 'after': after, 'reason': reason or tr(f'撤销 #{rec["id"]}', f'Undo #{rec["id"]}'),
                       'op': new_op, 'undo_of': rec['id']},
            'log': {'undo_of': rec['id'], 'text': text, 'object': shown, 'before': _of_type(t, before), 'after': _of_type(t, after), 'dataset_version': dataset['version'], 'kind': new_op}}


def withdraw(conn, payload: dict, who: str | None, user: dict | None) -> dict:
    """{id}: the person who submitted a record takes it back (pending or needing another look)."""
    rec = _record(conn, payload.get('id'), user)
    if user is None or rec['submitted_by_user_id'] != user['id']:
        raise TypeRefused(tr('只有提交的人可以撤回', 'Only the person who submitted it can withdraw it'), 403)
    _not_a_child(rec)
    if rec['state'] not in ('pending', 'needs_look'):
        raise TypeRefused(tr('这条提交已经处理过了', 'This submission has already been handled'), 409)
    _set_state(conn, rec, 'withdrawn', who, user, None, None, 'action_withdrawn', tr(f'{who} 撤回了 #{rec["id"]}', f'{who} withdrew #{rec["id"]}'))
    return {'state': 'withdrawn'}



# --- an upload that would write over what an action wrote ------------------------------------------------------------------------------------------------

def existing_rows(conn, dataset: dict, user: dict | None):
    """The rows of the version an upload or a pull writes over, as `user` reads them, one at a time in one read transaction: their row rule in SQL
    (reader_rows.where, its marker included), the columns kept from them not selected. The one read of a dataset's existing rows in an import whose result
    its person is shown (overwritten_by_upload's warning); never the whole version in Python."""
    from ontology_poc_generator import heavy_work, reader_rows
    from ontology_poc_generator.workspace_store import _quote, table_row
    reader = reader_rows.reader_of(conn, user)
    heavy_work.need()   # as the store's readers do
    table = _quote(dataset['table_name'])
    began = not conn.in_transaction
    if began:
        conn.execute('BEGIN')   # the limit and the rows from one snapshot
    try:
        limit = reader.limit(conn, dataset['name'])
        stored = [c[1] for c in conn.execute(f'PRAGMA table_info({table})')]
        kept = [c for c in stored if c not in limit.removed]
        listed = ', '.join(_quote(c) for c in kept) or '1'
        if limit.clauses is None:
            sql, params = f'SELECT {listed} FROM {reader_rows.reader_marker(dataset, limit)}{table} ORDER BY {table_row(conn, table)}', []
        else:
            rule, params = reader_rows.where(conn, dataset, reader, stored, _quote)
            sql = f'SELECT {listed} FROM {table} WHERE {rule} ORDER BY {table_row(conn, table)}'
        for row in conn.execute(sql, params):
            yield dict(zip(kept, row))
    finally:
        if began:
            conn.execute('COMMIT')


def overwritten_by_upload(conn, name: str, current, incoming, user: dict | None = None) -> list[dict]:
    """The rows an action wrote into this dataset that the version `incoming` would change back or drop: [{'key', 'columns', 'action', 'record', 'approved_by'}].
    A warning for the upload's answer, to `user`; it does not block. `current` is the current version (its rows read by existing_rows, as `user` reads them) or its rows; `incoming` the
    rows of the one about to be written, or a function that returns them one at a time. Neither is read unless an approved action wrote this dataset, and
    each is read once."""
    done = _records(conn, "state = 'approved' AND dataset = ?", (name,))
    if not done:
        return []
    keyed = []
    for rec in done:   # newest first: a later action on the same cell is the one to name
        t = _content(element_row(conn, rec['type_id'])) if element_row(conn, rec['type_id']) else None
        if t is None:
            continue
        key = json.loads(rec['key_json'])
        keyed.append((rec, t, key, tuple(t['key']), tuple(_canonical(str(key[c])) for c in t['key'])))
    wanted: dict[tuple, set] = {}
    for _, _, _, columns, k in keyed:
        wanted.setdefault(columns, set()).add(k)

    def first_with_keys(rows) -> dict[tuple, dict]:   # {(key columns, key): the first row with that key}, for the keys wanted, in one pass
        found: dict[tuple, dict] = {}
        for r in rows:
            for columns, keys in wanted.items():
                key = _key_of(r, list(columns))
                if key in keys and (columns, key) not in found:
                    found[(columns, key)] = r
        return found
    was_rows = first_with_keys(existing_rows(conn, current, user) if isinstance(current, dict) else current() if callable(current) else current)
    now_rows = first_with_keys(incoming() if callable(incoming) else incoming)
    out, seen = [], set()
    for rec, t, key, key_columns, wanted_key in keyed:
        was, now = was_rows.get((key_columns, wanted_key)), now_rows.get((key_columns, wanted_key))
        if was is None:
            continue
        kept = hidden_columns(conn, rec['type_id'], user)   # not among the columns read for `was`, so nothing to compare: never named
        columns = [c for c, v in json.loads(rec['after_json']).items() if c not in kept and (rec['id'], c) not in seen and _canonical(was.get(c)) == _canonical(v)
                   and (now is None or _canonical(now.get(c)) != _canonical(was.get(c)))]
        seen.update((rec['id'], c) for c in columns)
        if columns or (now is None and (rec['id'], '') not in seen and (not json.loads(rec['after_json']) or any(c not in kept for c in json.loads(rec['after_json'])))):   # a record of columns kept from them alone is nothing they may be told of
            seen.add((rec['id'], ''))
            out.append({'key': ' + '.join(str(key[c]) for c in t['key']), 'columns': columns, 'removed': now is None, 'action': _content(element_row(conn, rec['action_id']))['name'],
                        'record': rec['id'], 'approved_by': rec['decided_by']})
    return out
