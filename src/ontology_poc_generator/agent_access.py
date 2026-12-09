"""What an outside agent may read, and the skill folder that carries the same definitions.

Three things come out of the confirmed definitions, always as the person the request signs in as (a person's session for the page, a token's owner for an MCP
server): the definitions themselves (`definitions`), what is not confirmed and so must not be relied on (`unconfirmed`), and the value of a confirmed derived
property for the objects that person may read (`read_derived`). Asking a question goes through the existing Q&A (workspace_questions.ask), which refuses rather
than guesses; there is no second answerer here.

Nothing unconfirmed is in `definitions` or in the skill folder: both are read from workspace_questions.scope, the same set the Q&A may use. A code column a builder
marked "don't send values" gives no meanings, because an outside agent is a model. No count of the whole data is in either (a row-limited person would otherwise
read it).

The skill folder comes two ways. The snapshot (skill_files) holds the definitions as they were the day it was exported, and says so. The live one (live_files)
holds no definition at all: only the ids, versions and data versions of the confirmed definitions it rests on (pins.json), and a SKILL.md that tells the agent to
check them before every answer (live_check: POST LIVE_PATH, MCP LIVE_TOOL). The check gives the definitions as they stand now only while every pin holds, and
refuses, naming what changed and who can confirm it, when one went back for another look (a new data version that sent it back, say) or was confirmed again
at another version or on another data version (a new data version that passes the recheck changes nothing); a pin the asker may not see
is counted, never named. So there is no stale copy to answer from.
"""
from __future__ import annotations

from ontology_poc_generator.lang import tr
import contextlib
import csv
from datetime import date
import io
import json
from pathlib import Path
import zipfile

from ontology_poc_generator import other_names, rule_items, rule_levels
from ontology_poc_generator.caliber import confirmed_words, line_of
from ontology_poc_generator.derived_properties import derived_id, derived_visible, describe as describe_derived, evaluate
from ontology_poc_generator.explorer import _load, _object_key, whole_page
from ontology_poc_generator.object_relations import join_text, relation_id
from ontology_poc_generator.object_types import (
    CAUSE_WORDS, OBJECT_PAGE, TypeRefused, _confirmers, _content, element_row, enum_id, presented_row, reason_for, settle_rules, stale_word, type_id)
from ontology_poc_generator.object_views import describe as describe_view, view_id
from ontology_poc_generator.type_access import hidden_values
from ontology_poc_generator.value_rules import columns_of, must_hold, says as rule_says
from ontology_poc_generator.workspace_datasets import _csv_cell
from ontology_poc_generator.workspace_questions import _definition_line, _kind_and_name, _may_see, _state_words, scope
from ontology_poc_generator.workspace_store import _canonical

SKILL_NAME = 'ontopoc-definitions'
REFUSAL_RULES = [
    '只按这里列出的、已经确认的定义回答。定义里没有的东西，不要猜。',
    '问到的对象类型、关系、视图或派生属性不在这里：回答“这个还没有确认的定义”，不要用常识或字面意思补一个；可以说一句让谁去确认（见 list_unconfirmed）。',
    '代码列（例如 状态码）只用这里写出的含义。取值没有写含义，或者含义不在这里：不解释它，不从取值的大小或排列推测含义。',
    '数字一定带上口径：它按哪些确认的定义算出（视图的条件、派生属性的算式）。口径里有任何一条不在这里，就不要报这个数。',
    '定义被标成“需要再看”或还没确认时，它背后的数据可能已经变了：不要用它回答，告诉人它现在不是已确认的状态。',
    '这里没有数据行，也没有全部数据的行数。要数字，先用 ontopoc_query 写本体查询（不调用模型），写不出来再用 ask；要某个对象的派生属性的值，用 read_derived_property。被拒绝就把拒绝的原因原样转告。',
]


# --- the definitions ----------------------------------------------------------------------------------------------------------------------------------

def _stamp(conn, element_id: str) -> dict:
    """Who confirmed it and on which data versions; when it was their own proposal, also 'self_confirmed': True and 'confirmed_line' (the words that say so)."""
    line = line_of(conn, element_id)
    own = {'self_confirmed': True, 'confirmed_line': confirmed_words(line['by'], line['on'], True)} if line.get('self_confirmed') else {}
    return {'confirmed_by': line['by'], 'confirmed_on': line['on'], **own}


def _called(content: dict) -> dict:
    """{'other_names': [...]} of a definition that has some, else {}."""
    return {'other_names': other_names.of(content)} if other_names.of(content) else {}


def _meanings_called(row: dict) -> dict:
    """{'other_names': {label: [...]}} of a code column's meanings that have some, else {}."""
    found = other_names.meaning_names(_content(row)['values'])
    return {'other_names': found} if found else {}


def readable_rules(content: dict) -> list[dict]:
    """The value rules of a type as one person may read them: `content` holds only the properties that person may see (workspace_questions.scope), and a rule
    that reads any other column is not theirs to read. In the order they are kept."""
    seen = {p['column'] for p in content['properties']}
    return [r for r in content.get('rules') or [] if columns_of(r) <= seen]


def definitions(conn, user: dict | None) -> dict:
    """The confirmed definitions this person may see: {'types', 'relations', 'views', 'derived', 'rules'} ('rules': when to refuse; a type's own 'value_rules', when it has
    any, say in sentences what every row of it holds), each with its other names when it has some. Nothing that is not confirmed, no row, no count of the data."""
    sc = scope(conn, user)
    types = []
    for name, t in sc['types'].items():
        content = t['content']
        hidden = hidden_values(conn, type_id(name))
        meanings = {column: {'values': m['labels'], **_meanings_called(m['row']), **_stamp(conn, m['row']['element_id'])} for column, m in sc['meanings'].get(name, {}).items() if column not in hidden}
        names = {p['column']: p['name'] for p in content['properties']}   # the properties this person may see: a rule on any other column is not theirs to read
        readable = readable_rules(content)
        unsent = set(hidden_values(conn, type_id(name)))   # a value of a column whose values the model does not get is not written in a sentence for an agent
        rules = [rule_says(r, names, unsent) for r in readable if must_hold(r)]
        reported = [rule_says(r, names, unsent) for r in readable if not must_hold(r)]   # rules that only report: never under "every row holds them"
        types.append({'id': name, 'name': content['name'], **_called(content), 'description': content['description'], 'dataset': content['dataset'], 'key': content['key'],
                      'properties': [{'column': p['column'], 'name': p['name'], **_called(p), 'type': p['type'], 'code': p['enum'] and p['column'] in meanings} for p in content['properties']],
                      'meanings': meanings, **({'value_rules': rules} if rules else {}), **({'reported_rules': reported} if reported else {}), **_stamp(conn, t['row']['element_id'])})
    relations = [{'id': name, 'name': r['content']['name'], 'from': r['content']['from'], 'to': r['content']['to'], 'cardinality': r['content']['cardinality'],
                  'from_column': r['content']['from_column'], 'to_column': r['content']['to_column'], **({'link': r['content']['link']} if r['content'].get('link') else {}),
                  **_stamp(conn, r['row']['element_id'])} for name, r in sc['relations'].items()]
    views = [{'id': name, 'name': name, **_called(v['content']), 'type': v['content']['type'], 'says': describe_view(v['content'], sc['types'][v['content']['type']]['content']['name']),
              'line': line_of(conn, v['row']['element_id'])['line'], **_stamp(conn, v['row']['element_id'])} for name, v in sc['views'].items()]
    derived = [{'id': d['content']['english_name'], 'name': d['content']['name'], **_called(d['content']), 'type': d['content']['type'], 'kind': d['content']['kind'], 'output_type': d['content']['output_type'],
                'says': describe_derived(conn, d['content']), **({'ai_generated': True} if d['content']['kind'] == 'ai' else {}), **_stamp(conn, element_id)} for element_id, d in sc['derived'].items()]
    # one that names a column the owner keeps from models is listed, but not the sentence that spells out that column's meaning (its meanings are left out above too)
    derived += [{'id': d['content']['english_name'], 'name': d['content']['name'], **_called(d['content']), 'type': d['content']['type'], 'kind': d['content']['kind'], 'output_type': d['content']['output_type'],
                 'says': None, **_stamp(conn, element_id)} for element_id, d in sc['derived_kept_back'].items()]
    return {'types': types, 'relations': relations, 'views': views, 'derived': derived, 'rules': REFUSAL_RULES}


def _not_confirmed(conn, user: dict | None) -> list[dict]:
    """The definitions this person may see that are not confirmed, as refusals name them (_definition_line). A viewer sees none (they see only confirmed things)."""
    out = []
    if user is None or user['role'] != 'viewer':
        for (element_id,) in conn.execute("SELECT element_id FROM element_state WHERE (state != 'confirmed' OR element_id LIKE 'objtype:%') AND (element_id LIKE 'objtype:%' OR element_id LIKE 'enum:%' "
                                          "OR element_id LIKE 'relation:%' OR element_id LIKE 'objview:%' OR element_id LIKE 'derived:%') ORDER BY element_id").fetchall():
            row = presented_row(conn, element_row(conn, element_id))   # a confirmed type whose value rules are not known to hold is not confirmed to an agent
            if row['state'] != 'confirmed' and _may_see(conn, user, element_id):
                out.append(_definition_line(conn, row, user))
    return out


def unconfirmed(conn, user: dict | None) -> dict:
    """What this person may see that is not confirmed (proposed, checked, needs another look, sent back), each with its state, the reason and who could confirm it: what an
    agent must not answer from. A viewer sees none (they see only confirmed things)."""
    return {'unconfirmed': _not_confirmed(conn, user), 'note': tr('这些定义现在不是“已确认”：不要拿它们回答问题，也不要把里面的数字或含义当成已经说定的。', 'These definitions are not confirmed now: do not answer from them, and do not treat the numbers or meanings in them as settled.')}


# --- the standing: the gate read from other tools ----------------------------------------------------------------------------------------------------------

STANDING_PATH = '/api/workspace/agent/standing'
STANDING_TOOL = 'definition_standing'
KINDS = ('type', 'meaning', 'relation', 'view', 'derived', 'rule')   # rule: a requirement rule item (rule_items), the only kind whose entry carries its level
SHEET_COLUMNS = ('id', 'kind', 'name', 'definition', 'confirmed_by', 'confirmed_at', 'data_versions', 'other_names')


def _last_confirmation(conn, element_id: str) -> dict:
    """Who confirmed it last, when, and on which dataset versions ({name: version}); all None for one nobody ever confirmed. When that confirmation was the
    proposer's own (two-person confirmation off, or one person who can confirm), also 'self_confirmed': True and 'confirmed_line', the words that say so."""
    last = conn.execute('SELECT confirmed_by, confirmed_at, dataset_versions_json, self_confirmed FROM confirmation WHERE element_id = ? ORDER BY id DESC LIMIT 1', (element_id,)).fetchone()
    versions = json.loads(last[2]) if last and last[2] else None
    own = {'self_confirmed': True, 'confirmed_line': confirmed_words(last[0], ' '.join(f'{n} v{v}' for n, v in (versions or {}).items()) or None, True)} if last and last[3] else {}
    return {'confirmed_by': last[0] if last else None, 'confirmed_at': last[1] if last else None, 'data_versions': versions, **own}


def _last_confirmation_of_words(conn, row: dict | None) -> dict:
    """_last_confirmation for a definition that is not confirmed now: who confirmed it last only while it says what they confirmed. A waiting definition whose words
    changed since names no confirmer beside words nobody confirmed (all None, as for one nobody ever confirmed)."""
    last = conn.execute('SELECT content_json FROM confirmation WHERE element_id = ? ORDER BY id DESC LIMIT 1', (row['element_id'],)).fetchone() if row else None
    if last is None or last[0] != row['content_json']:
        return {'confirmed_by': None, 'confirmed_at': None, 'data_versions': None}
    return _last_confirmation(conn, row['element_id'])


def _proposed_with_token(conn, element_id: str) -> str | None:
    """The label of the token the definition was last put forward with ('' for one without a label), from the log; None when a person put it forward."""
    last = conn.execute("SELECT via_token FROM log WHERE element_id = ? AND change IN ('proposed', 'checked') ORDER BY rowid DESC LIMIT 1", (element_id,)).fetchone()
    return last[0] if last else None


def _confirmed_rows(conn, sc: dict) -> list[tuple[dict, bool]]:
    """(row, whether what it says may be written out) for every confirmed definition in the scope: the same set `definitions` reads. A meaning of a column marked
    "don't send values", and a derived property that reads one, keep their standing and lose their sentence."""
    out = [(t['row'], True) for t in sc['types'].values()]
    out += [(m['row'], column not in hidden_values(conn, type_id(name))) for name, held in sc['meanings'].items() for column, m in held.items()]
    out += [(r['row'], True) for r in sc['relations'].values()] + [(v['row'], True) for v in sc['views'].values()]
    return out + [(d['row'], True) for d in sc['derived'].values()] + [(d['row'], False) for d in sc['derived_kept_back'].values()]


def _standing(conn, user: dict | None) -> tuple[list[dict], dict]:
    """(every definition this person may see, with its standing; {id: what a confirmed one says, or None}). Confirmed ones are those of the scope (as `definitions`), the
    others those of `unconfirmed`: nothing a visibility helper does not already let this person read, and no count of the data."""
    sc = scope(conn, user)
    entries, says = [], {}
    for row, open_text in _confirmed_rows(conn, sc):
        kind, name = _kind_and_name(conn, row, sc['types'])
        entries.append({'id': row['element_id'], 'kind': kind, 'name': name, **_standing_called(conn, row, kind), 'state': 'confirmed', 'confirmed': True, **_last_confirmation(conn, row['element_id'])})
        says[row['element_id']] = _says(conn, sc, kind, _content(row)) if open_text else None
    for line in _not_confirmed(conn, user):
        entries.append({'id': line['id'], 'kind': line['kind'], 'name': line['name'], **_standing_called(conn, element_row(conn, line['id']), line['kind']), 'state': line['state'], 'confirmed': False, **_last_confirmation_of_words(conn, element_row(conn, line['id'])),
                        **{k: line[k] for k in ('reason_hidden', 'cause_word', 'stale_word', 'who_can_confirm', 'proposed_by')}, 'proposed_with_token': _proposed_with_token(conn, line['id']),
                        'reason': line['reason'] or (None if line['reason_hidden'] else _state_words(line['state']))})   # one that only waits: its state is the cause
    entries += _rule_entries(conn, user)
    return sorted(entries, key=lambda e: (KINDS.index(e['kind']), e['id'])), says


def _rule_entries(conn, user: dict | None) -> list[dict]:
    """The rule items this person may see (rule_items.visible: a viewer only confirmed ones citing a document they may read), as standing entries with their
    level (rule_levels.level: the lowest over what each reads, naming only what this person may see). Not in the sheet: it lists the definitions above."""
    out, cache = [], {}
    for (element_id,) in conn.execute("SELECT element_id FROM element_state WHERE element_id LIKE 'reqrule:%' ORDER BY element_id").fetchall():
        row = element_row(conn, element_id)
        if not rule_items.visible(conn, row, user):
            continue
        entry = {'id': element_id, 'kind': 'rule', 'name': _content(row).get('clause') or element_id, 'state': row['state'], 'confirmed': row['state'] == 'confirmed'}
        if entry['confirmed']:
            entry.update(_last_confirmation(conn, element_id))
        else:
            reason, hidden = reason_for(conn, row, user)
            entry.update({**_last_confirmation_of_words(conn, row), 'reason_hidden': hidden, 'cause_word': CAUSE_WORDS.get(row['cause']) if row['state'] == 'needs_look' else None,
                          'stale_word': stale_word(row['cause'], row['via']) if row['state'] == 'needs_look' else None, 'who_can_confirm': _confirmers(conn, row, user)[1],
                          'proposed_by': row['proposed_by'], 'proposed_with_token': _proposed_with_token(conn, element_id),
                          'reason': reason or (None if hidden else _state_words(row['state']))})
        entry['level'] = rule_levels.level(conn, element_id, user, cache)
        out.append(entry)
    return out


def _standing_called(conn, row: dict, kind: str) -> dict:
    """The other names a standing entry carries: a list, or for the meanings of a code column {label: [...]} (none for meanings whose values are kept from models,
    as their words are not written out either)."""
    if kind == 'meaning':
        content = _content(row)
        return _meanings_called(row) if content['column'] not in hidden_values(conn, type_id(content['type'])) else {}
    return _called(_content(row)) if kind in ('type', 'view', 'derived') else {}


def _called_text(entry: dict) -> str:
    """The other names of a standing entry in one cell of the sheet."""
    found = entry.get('other_names')
    if isinstance(found, dict):
        return tr('；', '; ').join(f'{label}{tr("：", ": ")}{tr("、", ", ").join(names)}' for label, names in found.items())
    return tr('、', ', ').join(found or [])


def _says(conn, sc: dict, kind: str, content: dict) -> str:
    """What a confirmed definition says, in one line for the sheet, as `definitions` words it."""
    if kind == 'type':
        return content['description'] or ''
    if kind == 'meaning':
        return tr('、', ', ').join(f'{e["value"]} = {e["label"]}' for e in content['values'] if e['label'])
    if kind == 'relation':
        ends = tr(' → ', ' → ').join(sc['types'][content[e]]['content']['name'] for e in ('from', 'to'))
        return f'{ends}{tr("（", " (")}{content["cardinality"]}{tr("，", ", ")}{join_text(content)}{tr("）", ")")}'
    if kind == 'view':
        return describe_view(content, sc['types'][content['type']]['content']['name'])
    return describe_derived(conn, content)


def standing(conn, user: dict | None, element_id: str | None = None) -> dict:
    """The gate as other tools read it, live: {'definitions': [...], 'note'}, each {'id', 'kind', 'name', 'state', 'confirmed', 'confirmed_by', 'confirmed_at', 'data_versions'}
    (for one not confirmed, the last confirmation it had, or None), with 'self_confirmed': True and 'confirmed_line' when that confirmation was the proposer's own, and, when it is not confirmed, 'reason' (its state in words when that is all there is; None with 'reason_hidden' for a row-limited person), 'cause_word',
    'stale_word', 'who_can_confirm', 'proposed_by' and 'proposed_with_token' (the label of the token it was put forward with, None for a person). With `element_id`, that one entry; one this person may not see is not found, in the same words as one that does not exist."""
    entries, _ = _standing(conn, user)
    if element_id is None:
        return {'definitions': entries, 'note': tr('这是现在的状态：只有 confirmed 为 true 的定义可以拿来回答；技能包是导出那天的快照，以这里为准。',
                                                     'This is the standing now: only definitions with confirmed true may be answered from; the skill pack is a snapshot of the day it was exported, this is what counts.')}
    found = next((e for e in entries if e['id'] == element_id), None)
    if found is None:
        raise TypeRefused(tr('没有这条定义', 'There is no such definition'), 404)
    return found


def standing_sheet(conn, user: dict | None) -> tuple[str, str, bytes]:
    """(content type, file name, bytes): the confirmed definitions of `standing` as a CSV Excel opens (UTF-8 with a byte-order mark), one row each with what it says."""
    entries, says = _standing(conn, user)
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(SHEET_COLUMNS)
    for e in entries:
        if e['confirmed'] and e['kind'] != 'rule':
            versions = ' '.join(f'{n} v{v}' for n, v in (e['data_versions'] or {}).items())
            writer.writerow(_csv_cell(v) for v in (e['id'], e['kind'], e['name'], says[e['id']] or '', e['confirmed_by'], e['confirmed_at'], versions, _called_text(e)))
    return 'text/csv; charset=utf-8', 'ontopoc-confirmed-definitions.csv', out.getvalue().encode('utf-8-sig')


def read_derived(conn, user: dict | None, type_name, name, key=None, page=1) -> dict:
    """The value of a confirmed derived property for the objects this person may read: one object when `key` ({key column: value}) is given, else one page of them. A
    property that is not confirmed gives no value: the refusal says its state and why (409)."""
    row = element_row(conn, derived_id(type_name, name)) if isinstance(type_name, str) and isinstance(name, str) else None
    if row is None or not derived_visible(conn, row, user):
        raise TypeRefused(tr('没有这个派生属性', 'There is no such derived property'), 404)
    if row['state'] != 'confirmed':
        line = {**line_of(conn, row['element_id'])}
        line['reason'] = reason_for(conn, row, user)[1] or line['reason']   # a reason that quotes whole-data counts: the words in its place, to a person a row rule limits
        raise TypeRefused(tr(f'派生属性「{line["name"]}」现在不是已确认的状态（{line["reason"]}），不给出它的值', f'The derived property "{line["name"]}" is not confirmed now ({line["reason"]}), so its value is not given'), 409)
    sc = scope(conn, user)   # the one list of what may be told to a model: a property that reads a column kept from models is not in it
    if row['element_id'] not in sc['derived']:
        if row['element_id'] in sc['derived_kept_back']:
            raise TypeRefused(tr(f'派生属性「{line_of(conn, row["element_id"])["name"]}」用到的一列，所有者设成了取值不对模型开放，所以不给出它的值', f'A column the derived property "{line_of(conn, row["element_id"])["name"]}" uses was set by its owner to keep values from the model, so its value is not given'), 403)
        raise TypeRefused(tr('没有这个派生属性', 'There is no such derived property'), 404)
    content = json.loads(row['content_json'])
    result = evaluate(conn, content, user)
    if result['problems']:
        raise TypeRefused(tr(f'派生属性「{content["name"]}」现在算不出来：{result["problems"][0]}', f'The derived property "{content["name"]}" cannot be computed now: {result["problems"][0]}'), 409)
    table = _load(conn, user, content['type'])
    objects = [{'key': _object_key(table, r)[0], 'value': result['values'].get(r['pos'])} for r in table['rows']]
    if key is not None:
        if not isinstance(key, dict) or set(key) != set(table['content']['key']):
            raise TypeRefused(tr(f'key 要写成 {{{tr("、", ", ").join(table["content"]["key"])}: 取值}}', f'key must be written as {{{", ".join(table["content"]["key"])}: value}}'))
        wanted = {c: _canonical(str(v)) for c, v in key.items()}
        objects = [o for o in objects if {c: _canonical(None if v is None else str(v)) for c, v in o['key'].items()} == wanted]
        if not objects:
            raise TypeRefused(tr('没有这个对象', 'There is no such object'), 404)
    pages = max(1, -(-len(objects) // OBJECT_PAGE))
    page = min(max(whole_page(page), 1), pages)
    shown = objects if key is not None else objects[(page - 1) * OBJECT_PAGE:page * OBJECT_PAGE]
    return {'type': content['type'], 'name': content['name'], 'says': describe_derived(conn, content), 'output_type': result['output_type'], 'datasets': result['datasets'],
            **_stamp(conn, row['element_id']), 'objects': shown, 'total': len(objects), 'page': page, 'pages': pages, 'rows_limited': table['limit'] is not None,
            'no_value': result.get('no_value')}


# --- the skill folder ------------------------------------------------------------------------------------------------------------------------------------

def _also(names) -> str:
    """'（又称 订单、销售单）' after a name that has other names, else ''."""
    return f'（又称 {"、".join(names)}）' if names else ''


def _confirmed(x: dict) -> str:
    """Who confirmed a definition of the skill folder and on which data, as its files write it: the words with the tag when it was the proposer's own (_stamp)."""
    return x.get('confirmed_line') or f'{x["confirmed_by"]} 确认于 {x["confirmed_on"]}'


def _meaning_lines(t: dict) -> list[str]:
    return [f'- {column}：' + tr('、', ', ').join(f'{v} = {label}{_also(m.get("other_names", {}).get(label))}' for v, label in m['values'].items()) + f'（{_confirmed(m)}）' for column, m in t['meanings'].items()]


def _type_file(t: dict) -> str:
    props = [f'- {p["name"]}（{p["column"]}，{p["type"]}{"，代码列" if p["code"] else ""}）{_also(p.get("other_names"))}' for p in t['properties']]
    return '\n'.join([f'# {t["name"]}（{t["id"]}）', '', *([f'又称：{"、".join(t["other_names"])}', ''] if t.get('other_names') else []), t['description'] or '', '', f'来自数据集 {t["dataset"]}；主键 {tr("、", ", ").join(t["key"])}；{_confirmed(t)}。', '',
                      '## 属性', *props, *(['', '## 代码的含义', *_meaning_lines(t)] if t['meanings'] else []),
                      *(['', tr('## 值规则（每一行都要满足）', '## Value rules (every row holds them)'), *(f'- {r}' for r in t['value_rules'])] if t.get('value_rules') else []),
                      *(['', tr('## 只报告的规则（列出不满足的行，不要求每一行都满足）', '## Rules that are reported, not required (the rows that break them are listed)'), *(f'- {r}' for r in t['reported_rules'])] if t.get('reported_rules') else [])]).strip() + '\n'


def skill_files(conn, user: dict | None, today: date | None = None) -> dict[str, str]:
    """{path inside the folder: text}: SKILL.md, one file for each confirmed type, relations, views, derived properties, the refusal rules and the same definitions as JSON."""
    d = definitions(conn, user)
    day = (today or date.today()).isoformat()
    by_type = {t['id']: t for t in d['types']}
    files = {f'definitions/{t["id"]}.md': _type_file(t) for t in d['types']}
    files['definitions/relations.md'] = '# 关系\n\n' + ('\n'.join(
        f'- {r["name"]}：{by_type[r["from"]]["name"]} → {by_type[r["to"]]["name"]}（{r["cardinality"]}，{join_text(r)}；{_confirmed(r)}）'
        for r in d['relations']) or '还没有已确认的关系。') + '\n'
    files['definitions/views.md'] = '# 视图（取哪些行）\n\n' + ('\n'.join(f'- {v["name"]}{_also(v.get("other_names"))}：{v["line"]}' for v in d['views']) or '还没有已确认的视图。') + '\n'
    files['definitions/derived.md'] = '# 派生属性\n\n' + ('\n'.join(f'- {x["name"]}{_also(x.get("other_names"))}：{x["says"] or "算法没有写出来（用到的列的含义不对模型开放），值用 read_derived_property 读"}（{_confirmed(x)}）' for x in d['derived']) or '还没有已确认的派生属性。') + '\n'
    files['refusal-rules.md'] = '# 什么时候该拒绝回答\n\n' + '\n'.join(f'{i}. {r}' for i, r in enumerate(d['rules'], 1)) + '\n'
    files['definitions/definitions.json'] = json.dumps({k: d[k] for k in ('types', 'relations', 'views', 'derived')}, ensure_ascii=False, indent=2) + '\n'
    index = '\n'.join(f'- [{t["name"]}](definitions/{t["id"]}.md)' for t in d['types']) or '还没有已确认的对象类型。'
    files['SKILL.md'] = '\n'.join([
        '---', f'name: {SKILL_NAME}', 'description: 这个团队已经确认的业务定义（对象、代码含义、关系、视图、派生属性）和拒答规则。回答和这些业务对象有关的问题前先读它；定义里没有的，不要猜。', '---', '',
        '# 已确认的业务定义', '', f'导出于 {day}。里面只有已经由两个人确认过的定义，没有数据行，也没有还在等确认的东西。', '',
        f'这是导出那天的快照：定义之后可能被改动，或者不再是已确认的。某条定义现在是不是已确认、谁确认的、在哪个数据版本上，以 GET {STANDING_PATH}（MCP 工具 {STANDING_TOOL}）为准；'
        '最新的定义内容用 MCP 的 describe_definitions。', '',
        f'要一个在定义变了时会拒答的技能，下载实时技能包（GET {LIVE_PACK_PATH}）：它不带定义的内容，每次用之前先核对。', '',
        '## 怎么用', '', '1. 先看下面的对象类型，找到问题说的是哪一个。写着“又称”的，是同一个定义的另一个名字，问题用哪个都一样。', '2. 代码列的含义、视图的取行条件、派生属性的算式，都以对应文件为准。', '3. 文件里没有的，按 [refusal-rules.md](refusal-rules.md) 拒答。', '',
        '## 对象类型', '', index, '', '## 其他定义', '', '- [关系](definitions/relations.md)', '- [视图](definitions/views.md)', '- [派生属性](definitions/derived.md)', '- [拒答规则](refusal-rules.md)',
        '- 同样的内容，机器可读：definitions/definitions.json', '', '## 拒答规则', '', *(f'{i}. {r}' for i, r in enumerate(d['rules'], 1)), ''])
    return files


def _zipped(name: str, files: dict[str, str]) -> bytes:
    packed = io.BytesIO()
    with zipfile.ZipFile(packed, 'w', zipfile.ZIP_DEFLATED) as z:
        for path, text in files.items():
            z.writestr(f'{name}/{path}', text.encode('utf-8'))
    return packed.getvalue()


def skill_zip(conn, user: dict | None) -> bytes:
    """The skill folder as a zip, every file under ontopoc-definitions/."""
    return _zipped(SKILL_NAME, skill_files(conn, user))


# --- the live skill: pins, checked against the standing before every use -----------------------------------------------------------------------------------

LIVE_SKILL_NAME = 'ontopoc-definitions-live'
LIVE_PACK_PATH = '/api/workspace/agent/skill?mode=live'
LIVE_PATH = '/api/workspace/agent/skill/live'
LIVE_TOOL = 'use_live_skill'
PINS_FILE = 'pins.json'
MAX_PINS = 2000
MAX_ID = 300


class LiveRefused(TypeRefused):
    """The check of a live skill refused (409): str() says what changed and who can confirm it; `answer` is the rest of the reply ({'status': 'refused',
    'changed', 'unseen'})."""

    def __init__(self, message: str, answer: dict):
        super().__init__(message, 409)
        self.answer = answer


@contextlib.contextmanager
def _one_moment(conn):
    """The reads inside as one moment of the file (a deferred read transaction); inside a caller's transaction, that one. Types whose value rules are not
    known to hold are judged before it (settle_rules writes), never inside it."""
    if conn.in_transaction:
        yield
        return
    settle_rules(conn)
    conn.execute('BEGIN')
    try:
        yield
    finally:
        conn.execute('COMMIT')


def pins(conn, user: dict | None) -> list[dict]:
    """The confirmed definitions this person may see (the set `definitions` reads), each {'id', 'kind', 'name', 'version', 'data_versions'}: its version now and
    the dataset versions ({name: version}) it was last confirmed on. No text of what it says."""
    sc = scope(conn, user)
    out = []
    for row, _ in _confirmed_rows(conn, sc):
        kind, name = _kind_and_name(conn, row, sc['types'])
        out.append({'id': row['element_id'], 'kind': kind, 'name': name, 'version': row['version'], 'data_versions': _last_confirmation(conn, row['element_id'])['data_versions'] or {}})
    return sorted(out, key=lambda p: (KINDS.index(p['kind']), p['id']))


def live_files(conn, user: dict | None, today: date | None = None) -> dict[str, str]:
    """{path inside the folder: text}: SKILL.md, which says how to check before every answer, and pins.json. Read as one moment."""
    with _one_moment(conn):
        listed = pins(conn, user)
    day = (today or date.today()).isoformat()
    pack = {'pack': LIVE_SKILL_NAME, 'exported': day, 'check': f'POST {LIVE_PATH}', 'tool': LIVE_TOOL, 'definitions': listed}
    index = '\n'.join(f'- {p["name"]}（{p["id"]}，v{p["version"]}）' for p in listed) or tr('还没有已确认的定义。', 'No confirmed definitions yet.')
    skill = '\n'.join([
        '---', f'name: {LIVE_SKILL_NAME}',
        'description: ' + tr('这个团队已经确认的业务定义（实时）。包里只有定义的编号和版本，不带定义的内容；回答和这些业务对象有关的问题前，先用 use_live_skill 核对，变了就拒答。',
                             "The team's confirmed business definitions, live. The pack holds only the definitions' ids and versions, not what they say; before answering a "
                             'question about these business objects, check them with use_live_skill, and refuse when one moved.'), '---', '',
        tr('# 已确认的业务定义（实时）', "# The team's confirmed definitions (live)"), '',
        tr(f'导出于 {day}。这是实时技能，不是快照：包里没有定义的内容，只有它依据的 {len(listed)} 条已确认定义的编号、版本和确认时的数据版本（{PINS_FILE}）。',
           f'Exported on {day}. This is a live skill: it holds no definition, only the ids, versions and data versions of the {len(listed)} confirmed definitions it '
           f'rests on ({PINS_FILE}).'), '',
        tr('## 怎么用', '## How to use it'), '',
        tr(f'1. 每次回答之前，把 {PINS_FILE} 的全部内容作为 pins 传给 MCP 工具 {LIVE_TOOL}（或 POST {LIVE_PATH}，请求体 {{"pins": …}}）。',
           f'1. Before every answer, pass the whole of {PINS_FILE} as pins to the MCP tool {LIVE_TOOL} (or POST {LIVE_PATH} with the body {{"pins": ...}}).'),
        tr('2. 它回 status: current 时，definitions 就是这些定义现在的内容（和导出时同一个版本），按它和其中的拒答规则（rules）回答；要数字用 ontopoc_query，写不出查询再用 ask。',
           '2. When it answers status: current, definitions holds what these definitions say now (the version exported); answer by it and its refusal rules (rules); '
           'for a number use ontopoc_query, and ask only when no query can be written.'),
        tr('3. 它拒绝时，把它说的原样告诉人：哪条定义变了（退回“需再看”，或者按新版本、在新数据上重新确认了）、谁能确认。不要回答，也不要凭记得的旧内容回答。这些定义重新确认后，重新下载实时技能包。',
           '3. When it refuses, tell the person what it says, as it says it: which definition moved (sent back for another look, confirmed again at a new version or on new data) and who '
           'can confirm it. Do not answer, not from anything remembered either. Once they are confirmed again, download the live pack again.'), '',
        tr('## 它依据的定义', '## The definitions it rests on'), '', index, ''])
    return {'SKILL.md': skill, PINS_FILE: json.dumps(pack, ensure_ascii=False, indent=2) + '\n'}


def live_zip(conn, user: dict | None) -> bytes:
    """The live skill folder as a zip, every file under ontopoc-definitions-live/."""
    return _zipped(LIVE_SKILL_NAME, live_files(conn, user))


def _pins_given(given) -> list[dict]:
    """The pins as an agent sends them back (the pack's pins.json), checked: [{'id', 'version', 'data_versions'}]."""
    wrong = lambda: TypeRefused(tr(f'pins 要写成实时技能包里 {PINS_FILE} 的内容：{{"definitions": [{{"id", "version", "data_versions"}}, …]}}，1 到 {MAX_PINS} 条',
                                   f'pins is the content of {PINS_FILE} in the live skill pack: {{"definitions": [{{"id", "version", "data_versions"}}, ...]}}, 1 to {MAX_PINS} of them'))
    listed = given.get('definitions') if isinstance(given, dict) else None
    if not isinstance(listed, list) or not 1 <= len(listed) <= MAX_PINS:
        raise wrong()
    out = []
    for p in listed:
        versions = p.get('data_versions') if isinstance(p, dict) else None
        whole = lambda v: isinstance(v, int) and not isinstance(v, bool) and v >= 0
        if (not isinstance(p, dict) or not isinstance(p.get('id'), str) or not 0 < len(p['id']) <= MAX_ID or not whole(p.get('version'))
                or not (versions is None or isinstance(versions, dict) and all(isinstance(k, str) and whole(v) for k, v in versions.items()))):
            raise wrong()
        out.append({'id': p['id'], 'version': p['version'], 'data_versions': versions or {}})
    return out


def _versions_text(versions: dict) -> str:
    return ' '.join(f'{n} v{v}' for n, v in versions.items()) or tr('没有数据', 'no data')


def _change_line(c: dict) -> str:
    what = f'{c["name"]}{tr("（", " (")}{c["id"]}{tr("）", ")")}'
    if c['change'] == 'version':
        return tr(f'{what}从 v{c["was"]} 改成了 v{c["now"]}（{c["confirmed_by"]} 确认了新的版本）', f'{what} changed from v{c["was"]} to v{c["now"]} ({c["confirmed_by"]} confirmed the new version)')
    if c['change'] == 'data':
        return tr(f'{what}确认时的数据从 {_versions_text(c["was"])} 变成了 {_versions_text(c["now"])}', f'{what}: the data it was confirmed on changed from {_versions_text(c["was"])} to {_versions_text(c["now"])}')
    who = c['who_can_confirm']
    reason = tr(f'：{c["reason"]}', f': {c["reason"]}') if c['reason'] else ''
    confirmers = (tr(f'，可以确认的人：{"、".join(who)}', f'; who can confirm it: {", ".join(who)}') if who else tr('，现在没有人能确认它', '; nobody can confirm it now'))
    return tr(f'{what}现在{_state_words(c["state"])}{reason}{confirmers}', f'{what} is not confirmed now ({_state_words(c["state"]).lower()}){reason}{confirmers}')


def _refusal_words(changed: list[dict], unseen: int) -> str:
    lines = [_change_line(c) for c in changed]
    if unseen:
        lines.append(tr(f'另有 {unseen} 条你现在看不到：已经不在了、不是已确认的，或者不归你看', f'{unseen} more you cannot see now: gone, not confirmed, or not yours to see'))
    return tr('这个实时技能依据的定义变了，不能用它回答，也不要凭导出时的内容回答：' + '；'.join(lines) + '。这些定义重新确认后，再下载一次实时技能包。',
              'The definitions this live skill rests on have moved, so it cannot be used to answer, nor can what they said when it was exported: ' + '; '.join(lines)
              + '. Once they are confirmed again, download the live skill pack again.')


def _only(d: dict, keep: set[str]) -> dict:
    """`definitions` cut to the pinned ids: the types, meanings, relations, views and derived properties the pack rests on, and the refusal rules."""
    types = [{**t, 'meanings': {c: m for c, m in t['meanings'].items() if enum_id(t['id'], c) in keep}} for t in d['types'] if type_id(t['id']) in keep]
    return {'types': types, 'relations': [r for r in d['relations'] if relation_id(r['id']) in keep], 'views': [v for v in d['views'] if view_id(v['id']) in keep],
            'derived': [x for x in d['derived'] if derived_id(x['type'], x['id']) in keep], 'rules': d['rules']}


def live_check(conn, user: dict | None, given) -> dict:
    """POST LIVE_PATH {pins}: as this person, every pin against the standing now. All hold: {'status': 'current', 'checked', 'definitions'} (the definitions as
    `definitions` gives them, cut to the pins). Otherwise LiveRefused (409), naming each that moved (went back for another look or waits: its state, the
    reason when this person may read it, who can confirm it; a new version; a new data version) and counting those this person cannot see. Read as one moment."""
    pinned = _pins_given(given)
    with _one_moment(conn):
        entries, _ = _standing(conn, user)
        by_id = {e['id']: e for e in entries if e['kind'] != 'rule'}
        changed, unseen = [], 0
        for p in pinned:
            e = by_id.get(p['id'])
            if e is None:
                unseen += 1
                continue
            said = {'id': e['id'], 'kind': e['kind'], 'name': e['name']}
            if not e['confirmed']:
                changed.append({**said, 'change': 'state', 'state': e['state'], 'reason': e['reason'], 'who_can_confirm': e['who_can_confirm']})
                continue
            now = element_row(conn, p['id'])['version']
            if now != p['version']:
                changed.append({**said, 'change': 'version', 'was': p['version'], 'now': now, 'confirmed_by': e['confirmed_by']})
            elif (e['data_versions'] or {}) != p['data_versions']:
                changed.append({**said, 'change': 'data', 'was': p['data_versions'], 'now': e['data_versions'] or {}, 'confirmed_by': e['confirmed_by']})
        if changed or unseen:
            raise LiveRefused(_refusal_words(changed, unseen), {'status': 'refused', 'changed': changed, 'unseen': unseen})
        found = _only(definitions(conn, user), {p['id'] for p in pinned})
    return {'status': 'current', 'checked': len(pinned), 'definitions': found,
            'note': tr('每一条都还是技能包导出时的版本和数据版本：可以按它回答。下一次回答前再核对一次。',
                       'Every definition is still at the version and data version the pack was exported with: answer by it. Check again before the next answer.')}


# --- the page ------------------------------------------------------------------------------------------------------------------------------------------------

def agent_info(conn, user: dict | None) -> dict:
    """What the 智能体 page says: the tools an outside agent can call (name and what it does), how to start the server, and what is in the skill folder."""
    from ontology_poc_generator import mcp_server   # not at the top: the server module is the one that imports the service's routes
    tools = [{'name': t['name'], 'description': mcp_server.described(t), 'arguments': [{'name': k, 'description': v.get('description', ''), 'required': k in t['inputSchema']['required']}
                                                                                for k, v in t['inputSchema']['properties'].items()]}
             for t in mcp_server.TOOLS if t['name'] in mcp_server.READ_TOOLS]
    d = definitions(conn, user)
    command = {'python': 'python3', 'module': 'ontology_poc_generator.mcp_server'}
    if user is None or user['role'] == 'admin':
        command = {**command, 'local_src': str(Path(__file__).resolve().parents[1])}   # where the code sits on this machine: the admin's to know, not every builder's
    return {'tools': tools, 'more_with_all': len(mcp_server.TOOLS) - len(tools), 'command': command,
            'skill': {'types': len(d['types']), 'relations': len(d['relations']), 'views': len(d['views']), 'derived': len(d['derived']), 'file': f'{SKILL_NAME}.zip',
                      'live_file': f'{LIVE_SKILL_NAME}.zip'}}
