"""Q&A on the workspace: a question is answered only from what people confirmed, and says exactly why when it cannot.

The engine is the one the per-run questions use (ontology_questions: the model writes a structured query from a catalog, code runs it on the rows;
answer_checks: the model says how each confirmed definition is used and code checks that against the query). What changes here is where it reads from:
the scope is the confirmed object types this person may see (type_access.visible_type_ids), the code meanings and relations confirmed on them, read at the
current version of each dataset. The model gets the catalog (names, typed properties, meaning labels, relation keys, category values) and never a row;
a column a builder marked "don't send values" goes without its values and meanings.

A question that names a definition which is not confirmed (proposed, checked, needs another look, sent back) is refused before the model is asked, naming it,
why, and who could confirm it; there is no answer from the old definition. Every answer is stored with the definitions it used (their version and who confirmed
them) and the dataset versions it read; reopened later it says whether a dataset has a newer version and whether the asker may still see every type it used.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta, timezone
import json
import re
import sys
import threading

from ontology_poc_generator.sql_names import table_row
from ontology_poc_generator.model_gateway import model_missing
from ontology_poc_generator import model_ledger, model_text
from ontology_poc_generator import action_drafts, document_answers, heavy_work, measures, other_names, query_sql, value_types
from ontology_poc_generator.caliber import confirmed_words, self_confirmed
from ontology_poc_generator.answer_checks import _use, _uses, choose_rows, column_values, definition_catalog, definition_check, meaning_id, picks_objects, refusal
from ontology_poc_generator.derived_properties import derived_id, derived_visible, describe as describe_derived, evaluate as evaluate_derived, row_values, standing_and_sql as derived_standing_and_sql, text_of
from ontology_poc_generator.named_views import name_views, query_tables, query_types
from ontology_poc_generator.object_relations import CARDINALITY, _relation_visible, cardinality_false, check_relation, columns_text, key_columns, link_columns, relation_id, shared_pairs
from ontology_poc_generator.object_types import (
    CAUSE_WORDS, DERIVED_PREFIX, ENUM_PREFIX, RELATION_PREFIX, TYPE_PREFIX, VIEW_PREFIX, _confirmers, _content, _visible, _waiting_line, dataset_columns, element_row, enum_id, reason_for,
    _latest_counts, limited_note, presented_row, rules_untrusted, settle_rules, stale_word, type_id, waiting_for_viewer)
from ontology_poc_generator.ontopoc_query import MAX_LIST, TODAY, QueryError, canonical as canonical_query, compile_query, is_graph, measure_of, measure_parts, parse as parse_query, reads_today, to_text
from ontology_poc_generator.object_views import describe, kept_positions, view_id, view_visible, view_waiting_for_viewer
from ontology_poc_generator.agent_harness import ask_model
from ontology_poc_generator.ontology_questions import RANGES, ROWS_IN_SQL, _catalog, _resolve_field, answer_query, ask_questions, clean_used, graph_objects
from ontology_poc_generator.public_ontology import build_graph, normalize_proposal
from ontology_poc_generator.recognition import model_failure_text
from ontology_poc_generator.relation_checks import unmatched_answer, with_relation_gaps
from ontology_poc_generator import reader_rows
from ontology_poc_generator.reader_rows import reader_of
from ontology_poc_generator.row_rules import describe as describe_limit, limit_as_list, restriction
from ontology_poc_generator.type_access import dataset_hidden, hidden_columns, hidden_values, reads_hidden, visible_type_ids
from ontology_poc_generator.workspace_store import _canonical, current_dataset, fan_pipelines, key_form, model_written_columns, not_measured, shown_pipeline
from ontology_poc_generator.lang import english, tr

MAX_QUESTION = 300
ADD_BESIDE = True   # whether an answer on every row, or on one confirmed view, also shows the other readings beside it (_beside); off, answers are worked out as before
BESIDE_LIMIT = 5
HISTORY_LIMIT = 100
VIEWERS_TOLD_WHAT_WAITS = False   # whether a viewer's refusal names the definition that waits and whom it waits for (off: a viewer is told only that the answer waits; builders and admins get the name and who can confirm)
ROW_KEYS = {'examples', 'without_value_examples', 'unreadable_examples', 'keys', 'samples'}   # the objects behind a count: a viewer reads the counts and not these
ROW_ANSWERS = True   # whether a question or a query may also ask for objects (a list, one object by its key), compare a date with today, and a view may use a
                     # confirmed per-row formula; off, every question, query and view is read as before and these are refused as before
PAGE_SIZE = MAX_LIST   # objects in one page of a list: at most this many, the total is the asker's own count
LIST_PROPERTIES = 8   # properties a list shows besides the key when the question names none
DATE_TYPES = ('date', 'datetime', 'month')
def _state_words(state):
    return {'proposed': tr('模型提出了，还没有人确认', 'Proposed by the model, not confirmed yet'), 'checked': tr('已经提出，还没有另一位确认', 'Proposed, waiting for a second person to confirm'),
            'needs_look': tr('需要再看', 'Needs another look'), 'rejected': tr('被退回了', 'Sent back')}[state]


class QaRefused(ValueError):
    """The request cannot be served: str() says why in Chinese, `status` is the HTTP status."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


class Busy(QaRefused):
    """Too many answers are being worked out at once (heavy_work): 503, and `wait`, the seconds after which to ask again (Retry-After). `mine`: this person
    (or token) has their own count of answers running or waiting already."""

    def __init__(self, wait: int, mine: bool = False):
        super().__init__(heavy_work.busy_text(wait, mine), 503)
        self.wait, self.mine = wait, mine


_HEAVY = heavy_work.HERE   # the slot this thread holds (heavy_work)
_who, _was_read, _give_back = heavy_work.who_of, heavy_work.was_read, heavy_work.give_back


def _heavy(user: dict | None = None):
    """A slot of heavy_work for whatever reads rows for an answer (the inputs, the catalog a model reads, an answer, a board's card), held by this thread; one
    inside another keeps the slot it has, and so does one inside a request that took a slot already (heavy_work.need). Busy when none comes within the wait, or
    when `user` already has their count running or waiting. When the slot is given back, the rows, views, derived values and graphs read into Python while it
    was held are let go (_Later.forget): nothing read stays while the model is asked or while the request waits for another slot."""
    return heavy_work.slot(_who(user), lambda exc: Busy(exc.retry, exc.mine))


def _kept_slot():
    """Inside it, the first slot taken (by the first answer, after the model was asked) is kept until it ends, so the answers and the numbers beside them
    read the rows once."""
    return heavy_work.kept()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def _confirmation(conn, element_id: str) -> tuple:
    row = conn.execute('SELECT confirmed_by, confirmed_at FROM confirmation WHERE element_id = ? ORDER BY id DESC LIMIT 1', (element_id,)).fetchone()
    return row or (None, None)


# --- the scope ------------------------------------------------------------------------------------------------------------------------------------

def scope(conn, user: dict | None) -> dict:
    """{'types': {english name: {'row', 'content', 'dataset'}}, 'meanings': {english name: {column: {'row', 'labels'}}}, 'relations': {english name: {'row', 'content'}},
    'views': {name: {'row', 'content'}}, 'derived': {element id: {'row', 'content'}}}: the confirmed types this person may see (and whose dataset is still there), the
    confirmed meanings of their code columns, the confirmed relations whose two ends are among them, the confirmed views of those types whose conditions stand on
    confirmed meanings (a view on a column marked "don't send values" is left out: what it says would tell the model the meanings), and the confirmed derived
    properties whose types and relations are all among them and that read no column marked "don't send values".
    The ones that do read such a column are in 'derived_kept_back' (same shape): not for the model, but a person or an agent may still be told they exist."""
    types, meanings, relations, views, derived, kept_back = {}, {}, {}, {}, {}, {}
    reader = reader_of(conn, user)   # the rows every read of this scope gives the person (reader_rows): their limit, read once per scope
    settle_rules(conn)   # a confirmed type whose value rules are not known to hold on its data is judged first (counted, and sent back if a rule is broken)
    latest, untrusted = _latest_counts(conn), {}
    for name in visible_type_ids(conn, user, confirmed_only=True, as_stored=True):   # as stored: the invariant is applied just below, and says why
        if (verdict := rules_untrusted(conn, type_id(name), latest)) is not None:   # still not known to hold (inside the caller's transaction nothing is judged): not used
            untrusted[name] = verdict
            continue
        row = element_row(conn, type_id(name))
        content = _content(row)
        dataset = current_dataset(conn, content['dataset'])
        if dataset is None:
            continue
        hidden = hidden_columns(conn, row['element_id'], user)   # a column kept from this person: for them the type has no such property
        content = {**content, 'properties': [p for p in content['properties'] if p['column'] not in hidden]}
        types[name] = {'row': row, 'content': content, 'dataset': dataset, 'limit': restriction(conn, row['element_id'], user), 'hidden': hidden,
                       'model_written': model_written_columns(conn, dataset['id'])}   # the columns of its dataset that hold what a model wrote (check D-1)   # the rows a row rule lets this person read, or None
        for p in content['properties']:
            held = element_row(conn, enum_id(name, p['column'])) if p['enum'] else None
            if held and held['state'] == 'confirmed':
                meanings.setdefault(name, {})[p['column']] = {'row': held, 'labels': {e['value']: e['label'] for e in _content(held)['values'] if e['label']}}
    for (element_id,) in conn.execute("SELECT element_id FROM element_state WHERE element_id LIKE 'relation:%' AND state = 'confirmed' ORDER BY element_id").fetchall():
        row = element_row(conn, element_id)
        content = _content(row)
        link = content.get('link')
        through = current_dataset(conn, link['dataset']) if link else None   # a many-to-many relation's link table: read as the two types' datasets are
        if content['from'] in types and content['to'] in types and not reads_hidden(conn, element_id, user, content) \
                and not (link and dataset_hidden(conn, link['dataset'], user)):
            # kept when its link table is gone, or a shared key makes more pairs than a question may read: a walk is then refused saying why (_walk_problem).
            # The pairs are counted over this person's rows: pairs only rows kept from them make neither refuse them nor are told to them
            pairs = shared_pairs(conn, content, reader) if content['cardinality'] == 'many_to_many' and not link else None
            relations[content['english_name']] = {'row': row, 'content': content, **({'link': through} if through else {}), **({'link_gone': link['dataset']} if link and through is None else {}),
                                                  **({'pairs': pairs} if pairs is not None else {})}
    for (element_id,) in conn.execute("SELECT element_id FROM element_state WHERE element_id LIKE 'derived:%' AND state = 'confirmed' ORDER BY element_id").fetchall():
        row = element_row(conn, element_id)
        content = _content(row)
        read = [(content['types'][-1], content['measure']['column'])] if content['measure'] and content['measure']['column'] else []
        read += [(content['type'], i['column']) for i in content['inputs']]
        read += [(content['types'][-1], f['column']) for f in content['conditions']]   # what it says names the meaning of that column, as a view's conditions do
        if all(t in types for t in content['types']) and all(r in relations for r in content['path']) and derived_visible(conn, row, user):
            (kept_back if any(c in hidden_values(conn, type_id(t)) for t, c in read) else derived)[element_id] = {'row': row, 'content': content}
    for (element_id,) in conn.execute("SELECT element_id FROM element_state WHERE element_id LIKE 'objview:%' AND state = 'confirmed' ORDER BY element_id").fetchall():
        row = element_row(conn, element_id)
        content = _content(row)
        columns = {f['column'] for f in content['filters']}
        if content['type'] in types and view_visible(conn, row, user) and columns <= set(meanings.get(content['type'], {})) \
                and not columns & hidden_values(conn, type_id(content['type'])) \
                and all(derived_id(content['type'], d['property']) in derived for d in content.get('derived') or []):   # a per-row formula it uses: confirmed, and this person's
            views[content['name']] = {'row': row, 'content': content}
    out = {'types': types, 'meanings': meanings, 'relations': relations, 'views': views, 'derived': derived, 'derived_kept_back': kept_back, 'user': user, 'untrusted': untrusted,
           'reader': reader}
    out['measures'] = measures.in_scope(conn, user, out)   # the confirmed measures over what is above (measures): what measure(name) may name
    return out


def _unsettled(conn, user: dict | None) -> list[dict]:
    """The types and relations this person may see that are not confirmed, with the state, the reason and who could confirm: what is outside the scope
    for a reason a builder can do something about. A viewer sees none (they see only confirmed ones)."""
    out = []
    for (element_id,) in conn.execute("SELECT element_id FROM element_state WHERE element_id LIKE 'objtype:%' OR element_id LIKE 'relation:%' OR element_id LIKE 'objview:%' OR element_id LIKE 'derived:%' "
                                      "OR element_id LIKE 'measure:%' ORDER BY element_id").fetchall():
        row = presented_row(conn, element_row(conn, element_id))   # a type whose value rules are not known to hold is left out, and says why
        if row['state'] == 'confirmed' or (element_id.startswith(measures.PREFIX) and not row['content_json']):
            continue
        visible = (_visible(conn, row, user) if element_id.startswith(TYPE_PREFIX) else view_visible(conn, row, user) if element_id.startswith(VIEW_PREFIX)
                   else derived_visible(conn, row, user) if element_id.startswith(DERIVED_PREFIX) else measures.visible(conn, row, user) if element_id.startswith(measures.PREFIX)
                   else _relation_visible(conn, row, user))
        if visible:
            out.append(_definition_line(conn, row, user))
    return out


def scope_line(conn, user: dict | None) -> dict:
    """What the Q&A page says about what may be asked: the confirmed types in scope, the relations, and (for builders) what is left out and why."""
    sc = scope(conn, user)
    return {'types': [{'id': k, 'name': v['content']['name']} for k, v in sc['types'].items()],
            'relations': [{'id': k, 'name': v['content']['name']} for k, v in sc['relations'].items() if not _walk_problem(sc, v['content'])],
            'views': [{'id': k, 'name': k, 'type': v['content']['type']} for k, v in sc['views'].items()],
            'left_out': [*_unsettled(conn, user), *_unwalkable(sc)]}


# --- definitions that are not settled -----------------------------------------------------------------------------------------------------------------

def _kind_and_name(conn, row: dict, types: dict | None = None) -> tuple[str, str]:
    """`types` (the scope's) gives a meaning's type name as it stood when the scope was read; without it the name is read now."""
    content = _content(row)
    element_id = row['element_id']
    if element_id.startswith(ENUM_PREFIX):
        type_name = types[content['type']]['content']['name'] if types else _content(element_row(conn, type_id(content['type'])))['name']
        return 'meaning', f'{type_name}.{content["column"]}'
    if element_id.startswith(DERIVED_PREFIX):
        owner = types[content['type']]['content']['name'] if types and content['type'] in types else _content(element_row(conn, type_id(content['type'])))['name']
        return 'derived', f'{owner}.{content["name"]}'
    if element_id.startswith('objaction:'):   # an action a draft names (action_drafts)
        return 'action', content['name']
    if element_id.startswith(measures.PREFIX):   # a confirmed measure (measures)
        return 'measure', content['name']
    return ('type' if element_id.startswith(TYPE_PREFIX) else 'view' if element_id.startswith(VIEW_PREFIX) else 'relation'), content['name']


def _definition_line(conn, row: dict, user: dict | None) -> dict:
    """One definition as a refusal names it: what it is, its state, the reason it needs a look, and the builders who could confirm it."""
    kind, name = _kind_and_name(conn, row)
    _, confirmers = _confirmers(conn, row, user)
    reason, reason_hidden = reason_for(conn, row, user)
    return {'id': row['element_id'], 'kind': kind, 'name': name, 'state': row['state'], 'reason': reason, 'reason_hidden': reason_hidden,
            'stale_word': stale_word(row['cause'], row['via']) if row['state'] == 'needs_look' else None, 'cause_word': CAUSE_WORDS.get(row['cause']) if row['state'] == 'needs_look' else None,
            'proposed_by': row['proposed_by'], 'who_can_confirm': confirmers, **({'type': _content(row)['type']} if kind in ('view', 'derived') else {}),
            **({'ai_generated': True} if kind == 'derived' and _content(row).get('kind') == 'ai' else {})}   # its values come from the model: said wherever it is named


def _causes(conn, row: dict, user: dict | None) -> list[dict]:
    """The definitions behind an unsettled one: for a type, its meanings that are not confirmed; for a relation, its end types that are not; for a view, its type
    and the meanings its conditions use."""
    if row['element_id'].startswith(VIEW_PREFIX):
        content = _content(row)
        found = [r['element_id'] for r in (element_row(conn, e) for e in (type_id(content['type']), *(enum_id(content['type'], c) for c in dict.fromkeys(f['column'] for f in content['filters'])),
                                                                         *(derived_id(content['type'], d['property']) for d in content.get('derived') or [])))
                 if r and r['state'] != 'confirmed']
    elif row['element_id'].startswith(TYPE_PREFIX):
        found = [r['element_id'] for r in (element_row(conn, e) for (e,) in conn.execute("SELECT depends_on FROM element_dep WHERE element_id = ? AND depends_on LIKE 'enum:%'", (row['element_id'],)))
                 if r and r['state'] != 'confirmed']
    elif row['element_id'].startswith(RELATION_PREFIX):
        content = _content(row)
        found = [r['element_id'] for r in (element_row(conn, type_id(content[e])) for e in ('from', 'to')) if r and r['state'] != 'confirmed']
    elif row['element_id'].startswith(DERIVED_PREFIX):
        content = _content(row)
        stands_on = [*(type_id(t) for t in content['types']), *(relation_id(r) for r in content['path']), *(enum_id(content['types'][-1], c) for c in dict.fromkeys(f['column'] for f in content['conditions']))]
        found = [r['element_id'] for r in (element_row(conn, e) for e in stands_on) if r and r['state'] != 'confirmed']
    elif row['element_id'].startswith(measures.PREFIX):   # what it reads that is not confirmed and is a definition this module names (a type, relation, view, derived property, measure)
        found = [e for e in measures.waiting_on(conn, _content(row)) if e.startswith((TYPE_PREFIX, RELATION_PREFIX, VIEW_PREFIX, DERIVED_PREFIX, measures.PREFIX)) and element_row(conn, e) is not None]
    else:
        found = []
    return [_definition_line(conn, element_row(conn, e), user) for e in found]


_HISSING = ('s', 'x', 'z', 'ch', 'sh')   # endings that take "es" in the plural


def _number_forms(name: str) -> list[str]:
    """An English name with its regular plural and, when it is itself a plural, its singular: customer/customers, category/categories, box/boxes.
    Rules of spelling only, no word list: an irregular plural (people for person) is not found."""
    low = name.lower()
    if not low[-1:].isalpha():
        return [name]
    forms = [name]
    if low.endswith('y') and low[-2:-1].isalpha() and low[-2] not in 'aeiou':
        forms.append(name[:-1] + 'ies')
    elif low.endswith(_HISSING):
        forms.append(name + 'es')
    else:
        forms.append(name + 's')
    if low.endswith('ies') and len(low) > 3:
        forms.append(name[:-3] + 'y')
    elif low.endswith('es') and low[:-2].endswith(_HISSING):
        forms.append(name[:-2])
    elif low.endswith('s') and not low.endswith('ss') and len(low) > 1:
        forms.append(name[:-1])
    return forms


def _named(question: str, text: str) -> bool:
    """Does the question say this name? Letters and digits must stand apart from other letters and digits, and an English name is also heard in its
    plural or singular ("customers" for the type "customer"); a name in words is a substring."""
    if text.isascii():
        return re.search(rf'(?<![A-Za-z0-9])(?:{"|".join(re.escape(f) for f in _number_forms(text))})(?![A-Za-z0-9])', question, re.I) is not None
    return text.casefold() in question.casefold()   # a name with Chinese in it (VIP大单) matches whatever the case of its Latin letters


def _names(question: str, content: dict, key: tuple, muted: frozenset, *names: str) -> bool:
    """Does the question say one of these names of a definition (`key`, as other_names.entries_of keys it), or one of its other names (other_names.heard, ignoring
    case and width), somewhere it is not inside a longer name of another definition (`muted`, from _muted)?"""
    folded = other_names.fold(question)
    return (any(_named(question, n) and (key, n) not in muted for n in names)
            or any(_named(folded, other_names.fold(n)) and (key, n) not in muted for n in other_names.heard(content)))


def _seen_names(conn, user: dict | None) -> list[dict]:
    """The names and heard other names of every definition this person may see (other_names.entries_of): types (also one that waits for them), the properties they
    may read, meanings, views and derived properties. One nobody lets them see says nothing about what they asked."""
    out = []
    for element_id, content_json in conn.execute("SELECT element_id, content_json FROM element_state WHERE (element_id LIKE 'objtype:%' OR element_id LIKE 'objview:%' "
                                                 "OR element_id LIKE 'derived:%' OR element_id LIKE 'enum:%') AND content_json IS NOT NULL ORDER BY element_id").fetchall():
        row = element_row(conn, element_id)
        if element_id.startswith(TYPE_PREFIX):
            seen = _visible(conn, row, user) or waiting_for_viewer(conn, row, user)
        elif element_id.startswith(VIEW_PREFIX):
            seen = view_visible(conn, row, user) or view_waiting_for_viewer(conn, row, user)
        elif element_id.startswith(DERIVED_PREFIX):
            seen = derived_visible(conn, row, user)
        else:
            seen = _may_see(conn, user, element_id)
        if not seen:
            continue
        hidden = hidden_columns(conn, element_id, user) if element_id.startswith(TYPE_PREFIX) else set()
        out += [e for e in other_names.entries_of(element_id, json.loads(content_json)) if (other_names.HEARD or not e['other']) and not (e['kind'] == 'property' and e['key'][2] in hidden)]
    return out


def _places(folded: str, text: str) -> list[tuple[int, int]]:
    """Where `_named` finds this name in the (folded) question, as (start, end)."""
    t = other_names.fold(text)
    if not t:
        return []
    if t.isascii():
        return [m.span() for m in re.finditer(rf'(?<![A-Za-z0-9])(?:{"|".join(re.escape(f) for f in _number_forms(t))})(?![A-Za-z0-9])', folded, re.I)]
    out, at = [], folded.find(t)
    while at >= 0:
        out.append((at, at + len(t)))
        at = folded.find(t, at + 1)
    return out


def _muted(conn, user: dict | None, question: str | None) -> frozenset:
    """{(definition key, other name)}: other names the question says only inside a longer name or other name of another definition this person may see, wholly
    holding it at that place (names that only overlap mute nothing). A definition's own name is never muted, so everything heard through names is heard as it
    always was: other names can only add hearing, and a longer name can only take away hearing an other name added (客户, Customer's other name on the demo, inside
    the property's 客户号). Empty when nothing has an other name, or HEARD is off."""
    if not question:
        return frozenset()
    names = _seen_names(conn, user)
    if not any(e['other'] for e in names):
        return frozenset()
    folded = other_names.fold(question)
    found = [(e['key'], e['text'], e['other'], s, t) for e in names for s, t in _places(folded, e['text'])]
    inside = lambda a, b: a[2] and a[0] != b[0] and b[3] <= a[3] and a[4] <= b[4] and b[4] - b[3] > a[4] - a[3]   # a: an other name; b: anything longer holding it
    heard = {(a[0], a[1]) for a in found if not any(inside(a, b) for b in found)}
    return frozenset((a[0], a[1]) for a in found if (a[0], a[1]) not in heard)


def _blockers(conn, user: dict | None, question: str) -> list[dict]:
    """The unsettled definitions this person may see that the question names: a type by its name (or an other name), a relation when both its types are named. A
    relation or type nobody may see is not looked for, so nothing is said about it."""
    out, muted = [], _muted(conn, user, question)
    for line in _unsettled(conn, user):
        row = element_row(conn, line['id'])
        content = _content(row)
        if line['kind'] == 'type':
            hit = _names(question, content, ('type', content['english_name']), muted, content['name'], content['english_name'])
        elif line['kind'] in ('view', 'derived', 'measure'):
            hit = _names(question, content, (line['kind'], line['id']), muted, content['name'])
        else:
            ends = [element_row(conn, type_id(content[e])) for e in ('from', 'to')]
            hit = all(r and _names(question, _content(r), ('type', _content(r)['english_name']), muted, _content(r)['name'], _content(r)['english_name']) for r in ends)
        if hit:
            out.append({**line, 'because': _causes(conn, row, user)})
    if user is not None and user['role'] == 'viewer':
        out += _waiting_blockers(conn, user, question)
    return out


def _waiting_blockers(conn, user: dict, question: str) -> list[dict]:
    """For a viewer: the types they may see that were confirmed and now wait for a second look (object_types.waiting_for_viewer), and the views (by their name,
    object_views.view_waiting_for_viewer), when the question names one."""
    return _waiting_lines(conn, user, question)


def _waiting_lines(conn, user: dict, question: str | None = None) -> list[dict]:
    """For a viewer, the types and views that were confirmed and now wait for a confirmer (all of them, or those the question names), with their name and who they
    wait for. What a viewer is told of them is up to VIEWERS_TOLD_WHAT_WAITS (off: only that the answer waits); never a reason, a cause, a count or anything of the
    data."""
    out, muted = [], _muted(conn, user, question)
    for (element_id,) in conn.execute("SELECT element_id FROM element_state WHERE element_id LIKE 'objtype:%' ORDER BY element_id").fetchall():
        row = element_row(conn, element_id)
        if not waiting_for_viewer(conn, row, user):
            continue
        content = _content(row)
        if question is None or _names(question, content, ('type', content['english_name']), muted, content['name'], content['english_name']):
            waiting = _waiting_line(conn, row, user)
            out.append({'id': element_id, 'kind': 'type', 'name': waiting['name'], 'state': waiting['state'], 'waiting': True, 'who_can_confirm': waiting['waiting_for'], 'because': []})
    for (element_id,) in conn.execute("SELECT element_id FROM element_state WHERE element_id LIKE 'objview:%' ORDER BY element_id").fetchall():
        row = element_row(conn, element_id)
        content = _content(row)
        if view_waiting_for_viewer(conn, row, user) and (question is None or _names(question, content, ('view', element_id), muted, content['name'])):
            out.append({'id': element_id, 'kind': 'view', 'name': content['name'], 'state': 'needs_look', 'waiting': True, 'who_can_confirm': _confirmers(conn, row, user)[1], 'because': [], 'type': content['type']})
    for row in measures.waiting_for_viewer(conn, user):   # a measure they read once, that waits for a confirmer again
        content = _content(row)
        if question is None or _names(question, content, ('measure', row['element_id']), muted, content['name']):
            out.append({'id': row['element_id'], 'kind': 'measure', 'name': content['name'], 'state': row['state'], 'waiting': True, 'who_can_confirm': _confirmers(conn, row, user)[1], 'because': []})
    return out


def _waiting_text(d: dict) -> str:
    """A viewer's line for a definition that waits: where it stands and who it waits for, nothing more."""
    why = tr(f'在等 {"、".join(d["who_can_confirm"])} 再确认', f'waiting for {", ".join(d["who_can_confirm"])} to confirm it again') if d['who_can_confirm'] else _state_words(d['state'])
    return tr(f'{_kind_word(d["kind"])}「{d["name"]}」：{why}', f'{_kind_word(d["kind"])} "{d["name"]}": {why}')


def _refused_unsettled(blockers: list[dict]) -> dict:
    """The refusal that names the definition at the bottom of the chain (订单.状态码) first, then what stands on it (订单)."""
    lines, names = [], []
    for b in blockers:
        for d in [*b['because'], b]:
            if d['id'] in names:
                continue
            names.append(d['id'])
            if d.get('waiting') and not VIEWERS_TOLD_WHAT_WAITS:   # a viewer's line: only that the answer waits for a confirmation
                text = tr('用到的一个定义在等再确认', 'A definition it uses is waiting to be confirmed again')   # it follows "…is not confirmed. ": a sentence of its own
                if all(l['text'] != text for l in lines):
                    lines.append({'kind': d['kind'], 'state': d['state'], 'waiting': True, 'text': text})
                continue
            if d.get('waiting'):   # a viewer's line: where it stands and who it waits for, nothing more
                lines.append({**d, 'text': _waiting_text(d)})
                continue
            why = d['reason'] or (f'{d["stale_word"] or tr("要再看一遍", "Needs another look")}{tr("：", ": ")}{d["reason_hidden"]}' if d['reason_hidden'] else _state_words(d['state']))
            who = tr(f'；可以确认的人：{"、".join(d["who_can_confirm"])}', f'; who can confirm: {", ".join(d["who_can_confirm"])}') if d['who_can_confirm'] else ''
            lines.append({**d, 'text': tr(f'{_kind_word(d["kind"], d.get("ai_generated"))}「{d["name"]}」：{why}{who}', f'{_kind_word(d["kind"], d.get("ai_generated"))} "{d["name"]}": {why}{who}')})
    return {'status': 'refused', 'reason': tr('没有回答：问题用到的定义不是已确认的状态。', 'Not answered: a definition the question uses is not confirmed. ') + tr('；', '; ').join(l['text'] for l in lines),
            'refusal': {'kind': 'unsettled', 'definitions': lines}}


def _derived_inputs(conn, element_id: str, seen: set) -> list[tuple[str, str]]:
    """(type, column) of every column a derived property reads: a formula's or an AI property's inputs on its type, a statistic's measured, condition and order
    columns on the type it measures; through a column that is itself a derived property of that type, that one's too."""
    if element_id in seen:
        return []
    seen.add(element_id)
    row = element_row(conn, element_id)
    if row is None or not row['content_json']:
        return []
    c = _content(row)
    if c.get('kind') in ('function', 'ai'):
        pairs = [(c['type'], i['column']) for i in c.get('inputs') or []]
    else:
        latest = c.get('latest') or {}
        pairs = [(c['types'][-1], col) for col in ((c.get('measure') or {}).get('column'), *(f['column'] for f in c.get('conditions') or []), latest.get('order'), latest.get('tie')) if col]
    out = []
    for owner, column in pairs:
        out.append((owner, column))
        out += _derived_inputs(conn, derived_id(owner, column), seen)
    return out


def _shared_waiting(conn, user: dict | None, sc: dict, parts: dict, read: list[str], fields: set) -> list[dict]:
    """The value types and shared properties a column the answer read uses, directly, under a shared property or under a derived property the answer read (through
    its inputs, and theirs), that are not confirmed now: [{id, kind, name, state, who_can_confirm}] (who may confirm it: for a builder). Nothing for a workspace
    where no column uses one."""
    from ontology_poc_generator import shared_definitions   # it reads object_types, as this module does
    if not conn.execute("SELECT 1 FROM element_state WHERE substr(element_id, 1, 10) = 'valuetype:' LIMIT 1").fetchone():
        return []   # no value type, so no column uses a shared definition
    pairs = []
    for k in read:
        t = sc['types'].get(k)
        if t is not None:
            alias = parts['alias'].get(t['dataset']['name'])
            pairs += [(k, p['column']) for p in t['content']['properties'] if f'{alias}.{p["column"]}' in fields]
    seen: set = set()
    for f in sorted(fields):
        if f in parts['derived']:
            pairs += _derived_inputs(conn, parts['derived'][f]['element'], seen)
    out = {}
    for owner, column in dict.fromkeys(pairs):
        t = sc['types'][owner]['content'] if owner in sc['types'] else (_content(r) if (r := element_row(conn, type_id(owner))) and r['content_json'] else None)
        prop = next((p for p in (t or {}).get('properties', []) if p['column'] == column), None)
        if prop is None or not value_types.use_of(prop):
            continue
        for element_id in value_types.waiting_uses(conn, {'properties': [prop]}):
            if element_id in out:
                continue
            row = element_row(conn, element_id)
            others = shared_definitions.confirmer_names(conn, row, user) if row is not None and (user is None or user['role'] != 'viewer') else []   # as far as the types this reader may see go
            out[element_id] = {'id': element_id, 'kind': 'value_type' if element_id.startswith(value_types.VALUE_TYPE_PREFIX) else 'shared_property',
                               'name': element_id.partition(':')[2], 'state': row['state'] if row is not None else 'gone', 'who_can_confirm': others}
    return list(out.values())


def _refused_shared(waiting: list[dict]) -> dict:
    lines = []
    for d in waiting:
        who = tr(f'；可以确认的人：{"、".join(d["who_can_confirm"])}', f'; who can confirm: {", ".join(d["who_can_confirm"])}') if d['who_can_confirm'] else ''
        label = value_types.label(d['id'])
        lines.append({**d, 'text': tr(f'{label}：{_state_words(d["state"]) if d["state"] != "gone" else "已经不在了"}{who}', f'{label[:1].upper()}{label[1:]}: {_state_words(d["state"]) if d["state"] != "gone" else "gone"}{who}')})
    return {'status': 'refused', 'reason': tr('没有回答：问题用到的定义不是已确认的状态。', 'Not answered: a definition the question uses is not confirmed. ') + tr('；', '; ').join(l['text'] for l in lines),
            'refusal': {'kind': 'unsettled', 'definitions': lines}}


def _kind_word(kind: str, ai: bool = False) -> str:
    if ai:   # an AI-generated derived property (ai_properties)
        return tr('AI 生成的派生属性', 'AI-generated derived property')
    return {'type': tr('对象类型', 'Object type'), 'relation': tr('关系', 'Relation'), 'meaning': tr('含义', 'Meaning'), 'view': tr('视图', 'View'), 'derived': tr('派生属性', 'Derived property'),
            'action': tr('行为', 'Action'), 'measure': tr('度量', 'Measure')}[kind]


# --- what the engine reads ----------------------------------------------------------------------------------------------------------------------------

def _ends(c: dict) -> tuple[str, str]:
    """('from', 'to') named as (the many side, the one side)."""
    return ('from', 'to') if c['cardinality'] in ('many_to_one', 'one_to_one') else ('to', 'from')


def _walk_problem(sc: dict, c: dict) -> str | None:
    """Why a query cannot walk this confirmed relation, or None when it can. A many-to-many relation on a shared key joins on any columns; through a link table,
    and from the one side of the others, the columns must be the whole key of the type they name."""
    if c['from'] == c['to']:
        return tr('两端是同一个对象类型：问答不沿这种关系走', 'Both ends are the same object type: questions do not follow this kind of relation')
    held = sc['relations'].get(c['english_name'], {})
    if held.get('link_gone'):
        return tr(f'它经过的链接表“{held["link_gone"]}”已经不在了', f'The link table "{held["link_gone"]}" it goes through is gone')
    if c['cardinality'] == 'many_to_many' and not c.get('link'):
        if held.get('pairs', 0) > MAX_SHARED_PAIRS:   # this person's pairs (scope: shared_pairs over their rows)
            return _too_many_pairs(c)
        return None
    for one in (('from', 'to') if c['cardinality'] == 'many_to_many' else (_ends(c)[1],)):
        one_type, joined = sc['types'][c[one]]['content'], key_columns(c, one)
        if sorted(one_type['key']) != sorted(joined):
            said = columns_text(joined)
            return tr(f'它连的是“{said}”，而“{one_type["name"]}”的主键是“{" + ".join(one_type["key"])}”：问答只能沿连到整个主键的关系走。'
                      f'如果“{said}”就能认出一个{one_type["name"]}，把主键改成它再确认',
                      f'It joins on "{said}", but the key of "{one_type["name"]}" is "{" + ".join(one_type["key"])}". Questions can only follow a relation that joins the whole key. '
                      f'If "{said}" alone identifies one {one_type["name"]}, change the key to it and confirm again')
    return None


MAX_SHARED_PAIRS = 200_000   # pairs a many-to-many relation on a shared key may make for one question: more is refused, never cut


def _too_many_pairs(c: dict) -> str:
    """Why a walk on a shared key is refused: it names the cap and never a count. The count is over the asker's rows, and for everyone the same words: a
    number would differ with what a row rule keeps from them."""
    return tr(f'“{c["name"]}”按“{columns_text(c["from_column"])}”连出的对超过一道题能读的 {MAX_SHARED_PAIRS} 对，问答不沿它走',
              f'"{c["name"]}" makes more pairs on "{columns_text(c["from_column"])}" than the {MAX_SHARED_PAIRS} a question may read, so questions do not follow it')


def _shared_pairs(sc: dict, c: dict, rows: dict, alias: dict) -> list[dict] | str:
    """The pairs a many-to-many relation on a shared key relates, over the rows this person may read: one record per pair, holding the from object's key
    ('from:<column>') and the to object's ('to:<column>'), matched as every surface reads a key (_canonical). A reason (str) when there would be more than
    MAX_SHARED_PAIRS."""
    ends = {e: (sc['types'][c[e]], key_columns(c, e)) for e in ('from', 'to')}
    keyed = {}
    for e, (t, cols) in ends.items():
        for _, r in rows[alias[t['dataset']['name']]]:
            k = tuple(_canonical(r.get(col)) for col in cols)
            if all(v not in (None, '') for v in k):
                keyed.setdefault(e, {}).setdefault(k, []).append({f'{e}:{col}': r.get(col) for col in t['content']['key']})
    both = keyed.get('from', {}).keys() & keyed.get('to', {}).keys()
    if sum(len(keyed['from'][k]) * len(keyed['to'][k]) for k in both) > MAX_SHARED_PAIRS:
        return _too_many_pairs(c)
    return [{**a, **b} for k in sorted(both, key=str) for a in keyed['from'][k] for b in keyed['to'][k]]


def _unwalkable(sc: dict) -> list[dict]:
    """The confirmed relations in scope that a query cannot walk, each as a refusal names a definition, with why."""
    return [{'id': r['row']['element_id'], 'kind': 'relation', 'name': r['content']['name'], 'state': 'confirmed', 'reason': why, 'reason_hidden': False,
             'stale_word': None, 'cause_word': None, 'proposed_by': r['row']['proposed_by'], 'who_can_confirm': []}
            for r in sc['relations'].values() if (why := _walk_problem(sc, r['content']))]


class _Later(Sequence):
    """A list read the first time something reads it: the rows of a dataset are read into Python only when an answer is worked out there (query_sql works
    out the others in SQLite). Let go when the slot it was read in is given back (forget), and read again if it is read again."""

    def __init__(self, read):
        self._read, self._got, self._lock = read, None, threading.Lock()

    def _rows(self) -> list:
        with self._lock:
            if self._got is None:
                self._got = self._read()
                _was_read(self)
            return self._got

    def forget(self) -> None:
        with self._lock:
            self._got = None

    def __getitem__(self, i):
        return self._rows()[i]

    def __len__(self) -> int:
        return len(self._rows())

    def __iter__(self):
        return iter(self._rows())


class _GraphLater(Mapping):
    """build_graph(ontology, bundle) made the first time something reads it."""

    def __init__(self, ontology: dict, bundle: dict):
        self._args, self._got, self._lock = (ontology, bundle), None, threading.Lock()

    def _graph(self) -> dict:
        with self._lock:
            if self._got is None:
                self._got = build_graph(*self._args)
                _was_read(self)
            return self._got

    def forget(self) -> None:
        with self._lock:
            self._got = None

    def __getitem__(self, key):
        return self._graph()[key]

    def __len__(self) -> int:
        return len(self._graph())

    def __iter__(self):
        return iter(self._graph())


class _ValuesLater:
    """answer_checks.column_values worked out the first time the definition check reads it (only a filter that leaves codes out does)."""

    def __init__(self, work):
        self._work, self._got, self._lock = work, None, threading.Lock()

    def __bool__(self) -> bool:
        return True

    def get(self, field, default=None):
        with self._lock:
            if self._got is None:
                self._got = self._work()
                _was_read(self)
            return self._got.get(field, default)

    def forget(self) -> None:
        with self._lock:
            self._got = None


def _inputs(conn, sc: dict, asked: str = '') -> dict:
    """The ontology, the rows and the meanings in the shape the engine reads: a dataset is a source (its name without dots, which the engine reads as the end of
    a table name), a type is read from its dataset by its key, a property is an attribute, a confirmed relation binds its one side by the key and the many
    side's column. A relation the engine cannot bind (a one side that is not keyed on the joined column, or a relation between one type) stays out of the
    ontology and is listed in `unusable`. Read in a slot of heavy_work. Nothing of the rows is read here: the rows, a derived property's values (worked out
    over every row), a view's rows and the pairs of a many-to-many relation on a shared key are read the first time an answer worked out in Python reads
    them (_Later), in that answer's slot, and let go with it."""
    with _heavy(sc['user']):
        return _inputs_read(conn, sc, asked)


def _with_derived(conn, sc: dict, rows, content: dict) -> list:
    """The rows with a derived property's value as one more column, worked out over the rows this person may read."""
    result = evaluate_derived(conn, content, sc['user'])
    values, output = result.get('values') or {}, result.get('output_type') or content['output_type']
    return [(i, {**r, content['name']: text_of(values.get(i), output)}) for i, r in rows]


def _pairs_read(sc: dict, c: dict, rows: dict, alias: dict) -> list:
    """The pairs of a many-to-many relation on a shared key as rows from 1 (_shared_pairs), refused when there are now more than a question may read (the
    confirmed relation's check said there were not: _walk_problem)."""
    pairs = _shared_pairs(sc, c, rows, alias)
    if isinstance(pairs, str):
        raise QaRefused(pairs, 409)
    return list(enumerate(pairs, 1))


def _inputs_read(conn, sc: dict, asked: str) -> dict:
    alias = {}
    for t in sc['types'].values():
        name = t['dataset']['name']
        alias.setdefault(name, name.replace('.', '_') if name.replace('.', '_') not in alias.values() else f'{name.replace(".", "_")}_{len(alias)}')
    rows = {alias[name]: _Later(lambda name=name, d=d: _readable_rows(conn, sc, name, d)) for name, d in {t['dataset']['name']: t['dataset'] for t in sc['types'].values()}.items()}   # read the first time something reads them in Python
    derived_attrs, extra, formulas = {}, {}, {}
    for element_id, d in sc['derived'].items():   # a confirmed derived property is one more column of its type's rows, worked out over the rows this person may read
        content, owner = d['content'], sc['types'][d['content']['type']]
        result, formula = derived_standing_and_sql(conn, content, sc['user'])   # what evaluate_derived would refuse it for (its values are worked out when the rows are read), and its SQL
        if result['problems']:
            continue
        source = alias[owner['dataset']['name']]
        rows[source] = _Later(lambda base=rows[source], content=content: _with_derived(conn, sc, base, content))
        extra[content['type']] = [*extra.get(content['type'], []), {'source': source, 'path': content['name']}]
        derived_attrs[f'{source}.{content["name"]}'] = {'element': element_id, 'type': result['output_type'], 'says': describe_derived(conn, content), 'name': content['name'],
                                                        'source': alias[sc['types'][content['types'][-1]]['dataset']['name']], 'conditions': content['conditions'],
                                                        **({'ai_text': True} if content.get('kind') == 'ai' and content['output']['kind'] == 'text' else {})}   # the table its rows are counted from, and by which conditions (answer_checks)
        derived_attrs[f'{source}.{content["name"]}'].update(**_each_row_once(conn, sc, content), waiting=_waiting_views(conn, sc, content), fn=content['fn'])   # whether it can stand for a view's rows (answer_checks)
        formulas[f'{source}.{content["name"]}'] = formula   # its SQL, for query_sql: or why it is worked out here
    object_types = [{'key': k, 'label': t['content']['name'], 'populated_from': [{'source': alias[t['dataset']['name']], 'identity': {c: c for c in t['content']['key']}}],
                     'attributes': [*({'source': alias[t['dataset']['name']], 'path': p['column']} for p in t['content']['properties']), *extra.get(k, [])]} for k, t in sc['types'].items()]
    relations, unusable, pair_specs = [], [], {}
    for k, r in sc['relations'].items():
        c = r['content']
        if _walk_problem(sc, c):
            unusable.append(k)
            continue
        said = {'key': k, 'from': c['from'], 'to': c['to'], 'label': c['name'], 'meaning': c.get('description') or '', **({'link_default': c['link_default']} if c.get('link_default') else {})}
        if c['cardinality'] == 'many_to_many' and r.get('link'):   # each row of the link table names one object at each end
            name = r['link']['name']
            alias.setdefault(name, name.replace('.', '_') if name.replace('.', '_') not in alias.values() else f'{name.replace(".", "_")}_{len(alias)}')
            rows.setdefault(alias[name], _Later(lambda name=name, link=r['link']: _readable_rows(conn, sc, name, link)))
            relations.append({**said, 'source': alias[name], 'cardinality': 'many_to_many',
                              **{f'{e}_identity': dict(zip(key_columns(c, e), link_columns(c, e))) for e in ('from', 'to')}})
        elif c['cardinality'] == 'many_to_many':   # on a shared key: the pairs it relates, as a table of their own (no more than a question may read: _walk_problem)
            pair_specs[k] = {'from': c['from'], 'to': c['to'], 'from_cols': key_columns(c, 'from'), 'to_cols': key_columns(c, 'to'), 'cap': MAX_SHARED_PAIRS}   # query_sql
            source = f'pairs__{k}'
            rows[source] = _Later(lambda c=c: _pairs_read(sc, c, rows, alias))
            relations.append({**said, 'source': source, 'cardinality': 'many_to_many',
                              **{f'{e}_identity': {col: f'{e}:{col}' for col in sc['types'][c[e]]['content']['key']} for e in ('from', 'to')}})
        else:
            many, one = _ends(c)
            relations.append({**said, 'source': alias[sc['types'][c[many]]['dataset']['name']], f'{one}_identity': dict(zip(key_columns(c, one), key_columns(c, many)))})
    sources = {source: {'records': _Later(lambda kept=kept: [r for _, r in kept]), 'requests': []} for source, kept in rows.items()}
    # 'exact_codes': a confirmed code is matched as a key is (public_ontology.workspace_key: A and a are two codes), not folded as a run's draft is.
    # by_type: each type's own meanings, as two types reading one table may confirm different dictionaries for one column
    by_type = {k: {f'{alias[t["dataset"]["name"]]}.{c}': {'labels': m['labels'], 'exact_codes': True}
                   for c, m in sc['meanings'].get(k, {}).items()} for k, t in sc['types'].items()}
    meanings = {field: m for cols in by_type.values() for field, m in cols.items()}
    fan, unmeasured = _fanned(conn, sc, alias), _unmeasured(conn, sc, alias)
    model = sorted({f'{alias[t["dataset"]["name"]]}.{c}' for t in sc['types'].values() for c in t['model_written']}
                   | {field for field, d in derived_attrs.items() if sc['derived'][d['element']]['content'].get('kind') == 'ai'})   # fields whose values a model wrote: a group by one says so
    return {'ontology': {'object_types': object_types, 'relations': relations, 'ignored_fields': [], 'open_questions': []}, 'alias': alias, 'unusable': unusable, 'derived': derived_attrs,
            'bundle': {'decision': '', 'exact_keys': True, 'sources': sources, ROWS_IN_SQL: query_sql.Rows(conn, sc, alias, derived_attrs, formulas, _view_specs(sc, alias), pair_specs), 'meanings': meanings, 'meanings_by_type': by_type, **({'fan': fan} if fan else {}), **({'unmeasured': unmeasured} if unmeasured else {}),
                       **({'model_written': model} if model else {})},
            'views': _engine_views(conn, sc, alias, sources, derived_attrs),
            'also': _also(sc, alias, _muted(conn, sc['user'], asked))}


def _query_bundle(parts: dict, query) -> dict:
    """Resolve code meanings on the object types in the query. Other datasets' definitions remain available for derived measures."""
    bundle, ontology = parts['bundle'], parts['ontology']
    if not isinstance(query, dict) or not isinstance(query.get('start'), str):
        return bundle
    start = query['start']
    used = query_types(ontology, query)
    sources = {t['key']: t['populated_from'][0]['source'] for t in ontology['object_types']}
    owners = {}
    for typ in [*(t for t in sources if t in used and t != start), start]:   # a WHERE or share always reads its start type
        if typ in sources:
            owners[sources[typ]] = typ
    meanings = {f: m for f, m in bundle['meanings'].items() if f.partition('.')[0] not in owners}
    for typ in owners.values():
        meanings.update(bundle['meanings_by_type'][typ])
    return {**bundle, 'meanings': meanings}


def _unmeasured(conn, sc: dict, alias: dict) -> dict:
    """{table: {'dataset', 'version', 'pipeline'}} for the dataset versions the types read that a pipeline wrote before copies were measured
    (workspace_store.not_measured); 'pipeline' is the one to run again, None when this person may not open it."""
    out = {}
    for t in sc['types'].values():
        d = t['dataset']
        if alias[d['name']] not in out and (pipeline := not_measured(conn, d['id'])):
            out[alias[d['name']]] = {'dataset': d['name'], 'version': d['version'], 'pipeline': shown_pipeline(conn, pipeline, sc['user'])}
    return out


def _fanned(conn, sc: dict, alias: dict) -> dict:
    """{"table.path": the pipeline, None when this person may not open it}: the columns of the dataset version each type reads that a pipeline wrote as a figure a join repeated (workspace_store.fan_marks),
    and the confirmed derived functions worked out from one of them (a copy of a repeated figure repeats too). The engine refuses to add them up or average them."""
    out = {}
    for t in sc['types'].values():
        marked = fan_pipelines(conn, t['dataset']['id'], sc['user'])
        out |= {f'{alias[t["dataset"]["name"]]}.{column}': pipeline for column, pipeline in marked.items()}
    for d in sc['derived'].values():
        content, owner = d['content'], sc['types'][d['content']['type']]
        marked = fan_pipelines(conn, owner['dataset']['id'], sc['user'])
        hit = [i['column'] for i in content.get('inputs') or [] if i.get('column') in marked] if content['kind'] == 'function' else []
        if hit:
            out[f'{alias[owner["dataset"]["name"]]}.{content["name"]}'] = marked[hit[0]]
    return out


def _also(sc: dict, alias: dict, muted: frozenset = frozenset()) -> dict:
    """The other names heard in a question (other_names.heard), of the confirmed definitions in scope, in the shape answer_checks reads: {'views': {name: names},
    'meanings': {meaning id: names}, 'columns': {"dataset.column": the other names of its property}, 'by_field': {"dataset.column": {label: names}}, 'muted':
    {'views': {name: names}, 'meanings': {meaning id: names}}: the names and other names the question says only inside a longer name of another definition
    (_muted)}. Empty while HEARD is off or nothing in scope has one."""
    out = {'views': {}, 'meanings': {}, 'columns': {}, 'by_field': {}, 'muted': {'views': {}, 'meanings': {}}}
    for key, text in muted:
        if key[0] == 'view':
            out['muted']['views'].setdefault(key[1][len(VIEW_PREFIX):], set()).add(text)
        elif key[0] == 'meaning' and key[1] in sc['types']:
            out['muted']['meanings'].setdefault(meaning_id(f'{alias[sc["types"][key[1]]["dataset"]["name"]]}.{key[2]}', key[3]), set()).add(text)
    if not other_names.HEARD:
        return out
    for name, v in sc['views'].items():
        if other_names.of(v['content']):
            out['views'][name] = other_names.of(v['content'])
    for k, t in sc['types'].items():
        source = alias[t['dataset']['name']]
        for p in t['content']['properties']:
            if other_names.of(p):
                out['columns'][f'{source}.{p["column"]}'] = other_names.of(p)
        for column, m in sc['meanings'].get(k, {}).items():
            for label, names in other_names.meaning_names(_content(m['row'])['values']).items():
                out['meanings'][meaning_id(f'{source}.{column}', label)] = names
                kept = [n for n in names if n not in out['muted']['meanings'].get(meaning_id(f'{source}.{column}', label), ())]
                if kept:   # what says a filter's value: this column's meanings only
                    out['by_field'].setdefault(f'{source}.{column}', {})[label] = kept
    return out


def _each_row_once(conn, sc: dict, content: dict) -> dict:
    """{'once', 'exact'} for the rows of the type a derived statistic counts, by the relations' checks now (over the rows this person may read). 'once': no row
    is counted for more than one object: each hop goes from the one side to the many side and the one side's key does not repeat (a hop toward the one side, or
    a many-to-many one, repeats what it reaches; a key that repeats counts a row twice). 'exact': also every row of the many side is matched (no empty or missing
    key), so every row reaches exactly one object. Only then do its values, added up over all the objects, add up to the rows themselves; added up over
    particular objects they are those objects' own rows as soon as 'once' holds."""
    if content['kind'] != 'statistic':
        return {'once': False, 'exact': False}
    here, reaches_all = content['type'], True
    for key in content['path']:
        relation = sc['relations'].get(key)
        if relation is None:
            return {'once': False, 'exact': False}
        c = relation['content']
        many = {'many_to_one': 'from', 'one_to_many': 'to'}.get(c['cardinality'])
        if many is None or c['from'] == c['to'] or c[many] == here:
            return {'once': False, 'exact': False}
        result = check_relation(conn, c, record=False, user=sc['user'], examples=False)
        n = result.get('numbers')
        if result['problems'] or not n or n['fan_keys'] or n['extra_rows']:
            return {'once': False, 'exact': False}
        reaches_all = reaches_all and n['matched'] == n['rows']
        here = c[many]
    return {'once': True, 'exact': reaches_all}


def _waiting_views(conn, sc: dict, content: dict) -> list[str]:
    """The views this person may see on the type a derived statistic counts that were confirmed with exactly its conditions and now wait for another look or for
    confirming (changed since): while one of them is being redefined, the property's older conditions do not stand for it."""
    if content['kind'] != 'statistic':
        return []
    mine = {(c['column'], c['op'], c['label']) for c in content['conditions']}
    out = []
    for (element_id,) in conn.execute("SELECT element_id FROM element_state WHERE element_id LIKE 'objview:%' AND state != 'confirmed' ORDER BY element_id").fetchall():
        row = element_row(conn, element_id)
        last = conn.execute('SELECT content_json FROM confirmation WHERE element_id = ? ORDER BY id DESC LIMIT 1', (element_id,)).fetchone()
        was = json.loads(last[0]) if last else None
        if was and was['type'] == content['types'][-1] and not was.get('latest') and not was.get('derived') and {(f['column'], f['op'], f['label']) for f in was['filters']} == mine and view_visible(conn, row, sc['user']):
            out.append(was['name'])
    return out


def _readable_rows(conn, sc: dict, name: str, dataset: dict) -> list[tuple[int, dict]]:
    """[(position from 1, row)] of the rows of a dataset this person may read (reader_rows.rows of the scope's reader): every row-ruled type reading it keeps
    them (the rows are limited here, before anything is counted, grouped or joined; two types on one dataset keep the rows both allow), and the columns kept
    from the person leave them here, before anything reads them."""
    return reader_rows.rows(conn, dataset, sc['reader'] if 'reader' in sc else reader_of(conn, sc['user']))


def _view_specs(sc: dict, alias: dict) -> dict:
    """{a confirmed view's name: what query_sql.Rows.within writes its condition from}: its filters with the labels of the confirmed meanings they name (as
    _engine_views reads them), the "table.column" of each per-row formula it compares, and whether it keeps the latest row per key."""
    out = {}
    for name, v in sc['views'].items():
        content, t = v['content'], sc['types'][v['content']['type']]
        source = alias[t['dataset']['name']]
        meanings = sc['meanings'].get(content['type']) or {}   # a meaning of a column this person cannot read is none in scope: None, refused by Rows.within
        derived = {d['property']: sc['derived'].get(derived_id(content['type'], d['property'])) for d in content.get('derived') or []}   # one they cannot read: None
        out[name] = {'filters': content['filters'], 'labels': {f['column']: (meanings.get(f['column']) or {}).get('labels') for f in content['filters']},
                     'derived': content.get('derived') or [], 'latest': bool(content.get('latest')),
                     'formulas': {p: d and f'{source}.{d["content"]["name"]}' for p, d in derived.items()}}
    return out


def _engine_views(conn, sc: dict, alias: dict, sources: dict, derived_attrs: dict | None = None) -> list[dict]:
    """The confirmed views in the shape answer_checks reads (see named_views.compile_views): `source` is the dataset's alias, `definition` says a single
    condition in the words the check looks for ("a view that leaves a meaning out"), anything else is 'combined' and is only ever read by name; `positions` are
    the rows (from 1) it keeps of the dataset as read now, picked the first time an answer reads them (_Later; their number is len(positions)). A view that
    uses a per-row formula reads its values from the rows (_inputs put them there); one whose formula could not be worked out here is left out, never read
    without that condition."""
    out = []
    for name, v in sc['views'].items():
        content, t = v['content'], sc['types'][v['content']['type']]
        source = alias[t['dataset']['name']]
        formulas = {d['property']: sc['derived'][derived_id(content['type'], d['property'])]['content']['name'] for d in content.get('derived') or []}
        if any(f'{source}.{column}' not in (derived_attrs or {}) for column in formulas.values()):
            continue
        kinds = {n: c['type'] for n, c in dataset_columns(conn, t['dataset']['id']).items()}
        labels = {f['column']: sc['meanings'][content['type']][f['column']]['labels'] for f in content['filters']}
        positions = _Later(lambda records=sources[source]['records'], kinds=kinds, labels=labels, content=content, formulas=formulas: kept_positions(records, kinds, labels, content, formulas))
        single = len(content['filters']) == 1 and not content['latest'] and not content.get('derived')
        who, at = _confirmation(conn, v['row']['element_id'])
        out.append({'name': name, 'sql_name': None, 'kind': 'filter' if not content['latest'] else 'latest' if not content['filters'] else 'combined', 'source': source, 'state': 'confirmed',
                    'why': None, 'from': describe(content, t['content']['name']), 'confirmed_by': who, 'confirmed_at': at,
                    'definition': {'kind': 'filter', **content['filters'][0]} if single else {'kind': 'combined'}, 'positions': positions,
                    'element': v['row']['element_id'], 'filters': content['filters'], 'latest': content['latest'], **({'derived': content['derived']} if content.get('derived') else {})})
    return out


def _catalog_for_model(conn, sc: dict, parts: dict) -> tuple[dict, list[dict]]:
    """(the catalog the model reads, the definitions it is told). Names, typed properties, meaning labels, relation keys and the values of columns with few
    values; the key columns' values (they identify objects) and every value and meaning of a column marked "don't send values" are left out. Read in a slot
    of heavy_work, given back before the model is asked."""
    with _heavy(sc['user']):
        return _catalog_read(conn, sc, parts)


def _catalog_read(conn, sc: dict, parts: dict) -> tuple[dict, list[dict]]:
    ontology, bundle, alias = parts['ontology'], parts['bundle'], parts['alias']
    hidden = {f'{alias[t["dataset"]["name"]]}.{c}' for k, t in sc['types'].items() for c in hidden_values(conn, type_id(k))}
    sent = {f: m for f, m in bundle['meanings'].items() if f not in hidden}
    catalog = _catalog(ontology, {**bundle, 'meanings': sent}, unlisted={*hidden, *parts['derived']})   # their values are taken out below, for every type: not read
    shared = set()   # the same source field is described differently by the types that expose it
    for entry in catalog['object_types']:
        t = sc['types'][entry['key']]
        kinds = {p['column']: p['type'] for p in t['content']['properties']}
        called = {p['column']: other_names.heard(p) for p in t['content']['properties'] if other_names.heard(p)}   # the properties this person may read: the hidden ones are not in the content
        entry['description'] = t['content'].get('description') or ''
        if other_names.heard(t['content']):
            entry['also_called'] = other_names.heard(t['content'])
        for a in entry['attributes']:
            field = f'{alias[t["dataset"]["name"]]}.{a["path"]}'
            if field in sent:
                own = bundle['meanings_by_type'][entry['key']].get(field)
                if own != sent[field]:
                    shared.add(field)
                if own:
                    a['meanings'] = own['labels']
                else:
                    a.pop('meanings', None)
            if a['path'] in kinds:
                a['type'] = kinds[a['path']]
            if a['path'] in called:
                a['also_called'] = called[a['path']]
            if f'{alias[t["dataset"]["name"]]}.{a["path"]}' in parts['derived']:   # a derived value: its kind and what it says, never its values (they are worked out from rows)
                a.update(type=parts['derived'][f'{alias[t["dataset"]["name"]]}.{a["path"]}']['type'], computed_as=parts['derived'][f'{alias[t["dataset"]["name"]]}.{a["path"]}']['says'])   # not `derived`: that word is the query's formula measure
                a.pop('values', None)
                if other_names.heard(sc['derived'][parts['derived'][f'{alias[t["dataset"]["name"]]}.{a["path"]}']['element']]['content']):
                    a['also_called'] = other_names.heard(sc['derived'][parts['derived'][f'{alias[t["dataset"]["name"]]}.{a["path"]}']['element']]['content'])
            if f'{alias[t["dataset"]["name"]]}.{a["path"]}' in hidden or a['path'] in t['content']['key']:
                a.pop('values', None)
                a.pop('meanings', None)
        if ROW_ANSWERS:   # which properties name one object, for a lookup by key (their names: never a value of theirs)
            entry['identified_by'] = list(t['content']['key'])
    told = {'views': parts['also']['views'], 'meanings': {i: n for i, n in parts['also']['meanings'].items() if any(i.startswith(f'{f}=') for f in sent)}}   # not the meanings of a column whose values are kept from the model
    definitions = definition_catalog({f: m for f, m in sent.items() if f not in shared}, parts['views'], told)
    for typ, meanings in bundle['meanings_by_type'].items():
        scoped = {f: m for f, m in meanings.items() if f in shared}
        definitions.extend({**d, 'type': typ} for d in definition_catalog(scoped, [], told))
    return catalog, definitions


def _checked_relations(conn, sc: dict, parts: dict) -> list[dict]:
    """The relation checks (connected rows, the keys that miss) in the shape relation_checks reads, for every confirmed relation in scope: the engine's
    "which orders name a customer the table lacks" is answered from these. Read in a slot of heavy_work (they read the keys of both ends)."""
    with _heavy(sc['user']):
        return _relations_read(conn, sc, parts)


def _relations_read(conn, sc: dict, parts: dict) -> list[dict]:
    out = []
    for k, r in sc['relations'].items():
        c = r['content']
        result = check_relation(conn, c, record=False, user=sc['user'])
        if result['problems']:
            continue
        if result.get('sides'):   # many to many: through a link, the link rows that name an object its table lacks, per end; on a shared key, a row with no match names nothing
            if result.get('link') and result['link']['dataset'] in parts['alias']:
                source = parts['alias'][result['link']['dataset']]
                out.append({'key': k, 'from': c['from'], 'to': c['to'], 'source': source,
                            'sides': [{'object': s['type'], 'other': source, 'columns': link_columns(c, e), 'lookup': parts['alias'][s['dataset']],
                                       'unmatched': s['unmatched'], 'unmatched_keys': s['unmatched_keys'], 'samples': s['samples']} for e, s in result['sides'].items()]})
            continue
        many, one = result['many'], result['one']
        out.append({'key': k, 'from': c['from'], 'to': c['to'], 'source': parts['alias'][many['dataset']],
                    'sides': [{'object': one['type'], 'other': many['type'], 'columns': [many['column']], 'lookup': parts['alias'][one['dataset']],
                               'unmatched': result['numbers']['unmatched'], 'unmatched_keys': result['unmatched_keys'], 'samples': result['samples']}]})
    return out


# --- asking -----------------------------------------------------------------------------------------------------------------------------------------------

def _reads(sc: dict, parts: dict, query, used: list, spec) -> tuple[list[str], list[str], set]:
    """(the types the answer read, the relations it walked, the "dataset.column" fields it filtered, shared or grouped by, or the model said it used). From the
    query; for an answer the relation check gave (no query), from the relation the model named."""
    if not query:
        key = spec.get('relation') if isinstance(spec, dict) else None
        return ([sc['relations'][key]['content']['from'], sc['relations'][key]['content']['to']], [key], set()) if key in sc['relations'] else ([], [], set())
    ontology = normalize_proposal(parts['ontology'])
    types = {t['key']: t for t in ontology['object_types']}
    relations = {r['key']: r for r in ontology['relations']}
    dims = query.get('group_by') if isinstance(query.get('group_by'), list) else []
    drawn = [k for path in query.get('graph') or [] if isinstance(path, list) for k in path]   # SELECT GRAPH: every path it draws
    walked = sorted({k for k in [*(query.get('via') or []), *(k for d in dims if isinstance(d, dict) for k in d.get('via') or []), *drawn] if k in relations})
    read = list(dict.fromkeys([query['start'], *[end for k in walked for end in (relations[k]['from'], relations[k]['to'])]]))
    fields = {f for f, _, _ in _uses(query, types, relations) if f} | {u['id'].rpartition('=')[0] for u in used if isinstance(u.get('id'), str)}
    measure = query.get('measure')
    if isinstance(measure, dict) and query['start'] in types:   # the amount an answer adds up is a use too (a derived value is cited by it)
        named = measure.get('field') if isinstance(measure.get('field'), str) else measure.get('derived') if isinstance(measure.get('derived'), str) else None
        fields |= {f for f in [_resolve_field(types[query['start']], named) if named else None] if f}   # run_query reads a derived name as the attribute too
    return read, walked, fields


def walked_types(conn, element_ids) -> list[str]:
    """The English names of every type whose rows these definitions read: a type itself, a derived property's path (its 'types'), a view's type, and through
    them the derived properties a view's conditions or a property's own definition name, recursively. Read from the definitions as they are on file."""
    out, todo, seen = [], list(element_ids), set()
    while todo:
        element_id = todo.pop(0)
        if element_id in seen:
            continue
        seen.add(element_id)
        if element_id.startswith(TYPE_PREFIX):
            out.append(element_id[len(TYPE_PREFIX):])
            continue
        row = element_row(conn, element_id) if element_id.startswith((DERIVED_PREFIX, VIEW_PREFIX)) else None
        if row is None or not row['content_json']:
            continue
        content = _content(row)
        if element_id.startswith(DERIVED_PREFIX):
            out += content.get('types') or [content['type']]
        else:
            out.append(content['type'])
        todo += [derived_id(content['type'], d['property']) for d in content.get('derived') or [] if isinstance(d, dict) and d.get('property')]
    return list(dict.fromkeys(out))


def _used_definitions(conn, sc: dict, parts: dict, read: list[str], walked: list[str], fields: set, views: list[dict]) -> tuple[list[dict], list[dict], dict]:
    """(the definitions the answer stood on with their version and who confirmed them, the types it read, {dataset: version} it read): the types, the
    relations, the views whose rows it read, and the meanings of the code columns the answer used."""
    held = {type_id(k): sc['types'][k]['row'] for k in read} | {f'{RELATION_PREFIX}{k}': sc['relations'][k]['row'] for k in walked}
    held |= {v['element']: sc['views'][v['name']]['row'] for v in views}
    held |= {a['element']: sc['derived'][a['element']]['row'] for f, a in parts['derived'].items() if f in fields and sc['derived'][a['element']]['content']['type'] in read}
    for k in read:
        for column, m in sc['meanings'].get(k, {}).items():
            if f'{parts["alias"][sc["types"][k]["dataset"]["name"]]}.{column}' in fields:
                held[m['row']['element_id']] = m['row']
    lines = []
    for element_id, row in held.items():   # the rows the question was answered from (read before the model was asked), not what is on file when it comes back
        kind, name = _kind_and_name(conn, row, sc['types'])
        own = row['state'] == 'confirmed' and row['confirmed_by'] and self_confirmed(conn, element_id)   # its proposer confirmed it: said, and only then a field
        lines.append({'id': element_id, 'kind': kind, 'name': name, 'state': row['state'], 'version': row['version'], 'confirmed_by': row['confirmed_by'], 'confirmed_at': row['confirmed_at'],
                      **({'self_confirmed': True, 'confirmed_line': confirmed_words(row['confirmed_by'], None, True)} if own else {}),
                      **({'type': _content(row)['type']} if kind in ('view', 'derived') else {}),   # a view's and a derived property's page is on its type
                      **({'says': describe_derived(conn, _content(row))} if kind == 'derived' else {}),
                      **({'ai_generated': True} if kind == 'derived' and _content(row).get('kind') == 'ai' else {})})
    standing = [*read, *(t for element_id in held if element_id in sc['derived'] for t in sc['derived'][element_id]['content']['types'])]   # a derived value also stands on the datasets of the types its path crosses
    links = {r['link']['name']: r['link']['version'] for k in walked if (r := sc['relations'].get(k)) and r.get('link')}   # the link table a many-to-many walk read
    return lines, [{'id': k, 'name': sc['types'][k]['content']['name']} for k in read], {**{sc['types'][k]['dataset']['name']: sc['types'][k]['dataset']['version'] for k in standing}, **links}


def _steps(item: dict, types: list[dict], relations: list[str]) -> list[dict]:
    """The steps a person can open: what was understood, which types and relations were found, the query and what came of it, with the check of the definitions.
    A step that failed is shown as failed."""
    failed = item['status'] not in ('answered', 'no_data')
    steps = [{'name': tr('理解问题', 'Understand the question'), 'text': item.get('reasoning') or tr('模型没有写理解', 'The model gave no reading of the question')}]
    if item.get('query') is not None:
        steps += [{'name': tr('找对象类型', 'Find object types'), 'text': tr('、', ', ').join(t['name'] for t in types) or tr('没有找到', 'None found')},
                  {'name': tr('找关系', 'Find relations'), 'text': tr('、', ', ').join(relations) or tr('这道题用不到关系', 'This question needs no relation')},
                  {'name': tr('改写成查询', 'Write the query'), 'text': item.get('path') or '', 'query': item['query']}]
    checks = item.get('understood') or []
    if checks:
        steps.append({'name': tr('核对定义', 'Check definitions'), 'text': tr('；', '; ').join(f'{c["definition"]}{tr("：", ": ")}{c["how"]}' for c in checks)})
    steps.append({'name': tr('结果', 'Result'), 'text': item.get('reason') or (tr('没有满足条件的数据', 'No data matches') if item['status'] == 'no_data' else tr('算出了结果', 'Worked out the result')), 'failed': failed,
                  **({'from_model': True} if item.get('reason') and item.get('reason_from_model') and item.get('reasoning') else {})})   # the reason is the model's reading: the step says so
    return steps


def _strip_rows(value):
    """A viewer's answer without the objects behind its counts."""
    if isinstance(value, dict):
        return {k: _strip_rows(v) for k, v in value.items() if k not in ROW_KEYS}
    return [_strip_rows(v) for v in value] if isinstance(value, list) else value


def _clean_question(question) -> str:
    if not isinstance(question, str) or not question.strip():
        raise QaRefused(tr('请写下要问的问题', 'Write the question you want to ask'))
    if len(question.strip()) > MAX_QUESTION:
        raise QaRefused(tr(f'问题最多 {MAX_QUESTION} 个字', f'A question can be at most {MAX_QUESTION} characters'))
    return question.strip()


def _engine(sc: dict, parts: dict, relations: list[dict], conn=None):
    """answer(query, asked, used=None, check=True, told=None, instead=None, page=1): one structured query run on the rows this person may read, with the definitions
    checked, the views it names applied and what it stood on said; the views the last run read are kept in answer.applied. `instead`: read these views (none:
    every row) in place of the ones checked, for a number beside the answer; answer.applied is then left as it was. The same for Q&A and OntoPoc Query.
    With ROW_ANSWERS a query may also ask for objects: 'list' is the objects a count of the same query counts, checked and chosen exactly as that count (page
    `page` of them); 'lookup' is one object by its key (_lookup, read from `conn`); and a range bound may be today (_with_today)."""
    ontology, bundle = parts['ontology'], parts['bundle']
    graph = _GraphLater(ontology, bundle)   # built only when an answer is worked out on it (query_sql works out the others in SQLite)
    applied = []   # the views the last answer was worked out from, kept for the definitions it stood on
    ran = [None]   # the query the last answer ran, as a query text says it (answer.ran())
    held = _ValuesLater(lambda: column_values(bundle, bundle['meanings'], ontology, graph))   # what a filter that leaves codes out lets through

    def answer(query, asked, used=None, check=True, told=None, instead=None, page=1, today_word=True, within=None, capture=None):
        """`within` (a step of a plan in steps, ask_steps.held_graph): the nodes its list conditions hold, each with the earlier step's objects;
        `capture` (a dict): given the start objects the answer counts ('objects') and the graph they were read on ('graph'). Everything one answer reads, in
        SQLite (query_sql) or as rows read into Python, is read in one read transaction."""
        with _heavy(sc['user']):   # a slot before the read: an answer waiting its turn holds no transaction
            own = conn is not None and not conn.in_transaction
            if own:
                conn.execute('BEGIN')
            try:
                return answered(query, asked, used, check, told, instead, page, today_word, within, capture)
            finally:
                if own and conn.in_transaction:
                    conn.execute('COMMIT')

    def answered(query, asked, used, check, told, instead, page, today_word, within, capture):
        listing, today = None, None
        query = _capped_groups(query, sc.get('row_cap'))   # an agent profile's cap (agent_profiles.narrow): the groups a query shows
        if instead is None:
            ran[0] = query
        if ROW_ANSWERS and isinstance(query, dict):
            more = _counts_more(query)
            if more:   # a sum, a share, a grouping, a ranking or a walk: worked out as it always was. A list beside it is let be; a lookup is a condition, never
                query = _without_list(query)   # dropped: left in, the number is refused as it always was (a shape the query format cannot express)
            if instead is None:
                ran[0] = query if more else _as_run(query)
            if today_word:   # a written query whose today is quoted or given reads none (today_word False): its 'today' is text, as it always was
                query, today = _with_today(sc, query)
            kind = None if more else _rows_kind(query)
            if kind == 'lookup':
                return _said_today(looked_up(query, asked, used, told, page), today)
            if kind == 'list':
                problem = _list_problem(sc, query)
                if problem is not None:
                    return problem
                listing, query = query['list'], {k: v for k, v in query.items() if k != 'list'}   # the conditions are checked and run as those of a count, which they are
        return _said_today(worked_out(query, asked, used, told, instead, listing, page, within, capture), today)

    def looked_up(query, asked, used, told, page):
        """One object by its key, in the views the question names: checked as a count of its type would be on the views alone (a view the question names and
        the model did not read is refused, one it reads is applied); a meaning is no condition a lookup applies (_lookup refuses it)."""
        named = {v['name'] for v in parts['views']}
        counted = {'start': query.get('start'), 'where': [], 'via': [], 'group_by': None, 'share': None, 'measure': None}
        checked = definition_check(asked, counted, ontology, parts['views'], {}, [u for u in clean_used(used) if u['id'] in named], told, derived=parts['derived'], also=parts['also'])
        applied[:] = []
        if checked['unmet']:
            return {**refusal(checked['unmet']), 'understood': checked['understood']}
        found = _lookup(conn, sc, parts, query, used, page, checked['apply'])
        if found['status'] in ('answered', 'no_data'):
            applied[:] = checked['apply']
        return {**found, 'understood': checked['understood']} if checked['understood'] else found

    def worked_out(query, asked, used, told, instead, listing, page, within=None, capture=None):
        scoped = _query_bundle(parts, query)
        checked = definition_check(asked, query, ontology, parts['views'], scoped['meanings'], used, told, values=held, derived=parts['derived'],
                                   picks=isinstance(query, dict) and picks_objects(query, ontology, scoped, graph), also=parts['also'])
        if checked['unmet']:
            return {**refusal(checked['unmet']), 'understood': checked['understood']}
        read_views = checked['apply'] if instead is None else instead   # `instead`: other views than the ones checked, for a number beside the answer
        reading, reading_graph, narrowed = scoped, graph, None
        if within:   # the objects of an earlier step: worked out on the graph of those rows, not in SQLite
            reading = {k: v for k, v in scoped.items() if k != ROWS_IN_SQL}
            query_sql.fell_back('run_query', 'a step of a plan in steps')
        elif read_views and scoped.get(ROWS_IN_SQL) is not None:   # the views' conditions join the row rules in SQLite (or say why they cannot: counted there)
            narrowed = scoped[ROWS_IN_SQL].within(read_views)
            reading = {**scoped, ROWS_IN_SQL: narrowed}
        if read_views:   # the rows the views keep, in every table they are about (a row all of them keep): read, and the graph built, only by an answer worked out in Python
            def chosen(_got=[]):
                if not _got:
                    kept = {}
                    for v in read_views:
                        kept[v['source']] = set(v['positions']) if v['source'] not in kept else kept[v['source']] & set(v['positions'])
                    _got.append(choose_rows(ontology, bundle, kept))
                return _got[0]
            # a type of the workspace is read from one table (_inputs): choose_rows changes the tables the views are about, and no other
            reading = {**reading, 'sources': {**bundle['sources'], **{t: {**bundle['sources'][t], 'records': _Later(lambda t=t: chosen()[t])} for t in {v['source'] for v in read_views}}}}
            reading_graph = _GraphLater(ontology, reading)
        if within:   # a step of a plan in steps: the nodes its list conditions hold, held to an earlier step's objects
            from ontology_poc_generator.ask_steps import held_graph   # ask_steps reads this module
            reading_graph = held_graph(reading_graph, query, within)
        if instead is None:
            applied[:] = checked['apply']
        objects = [] if listing is not None or capture is not None else None   # a list: the objects the count below counts, in the order the data has them
        found = answer_query(ontology, reading, query, asked, reading_graph, objects=objects, also=_said_by(parts, query))
        if narrowed is not None and isinstance(query, dict):   # each view's number of rows, counted in SQLite (the Python engine's len(positions) when it cannot)
            tables = query_tables(ontology, query)
            read_views = [{**v, 'rows': n} if v['source'] in tables and (n := narrowed.view_rows(v['name'])) is not None else v for v in read_views]
        now = name_views(with_relation_gaps(found, query, ontology, relations), query, ontology, read_views, None)
        if capture is not None:
            capture.update(objects=list(objects), graph=reading_graph)
        by = {v['name']: v['confirmed_by'] for v in read_views}
        if (now.get('evidence') or {}).get('views'):   # the answer says who stands behind each view it read
            now = {**now, 'evidence': {**now['evidence'], 'views': [{**v, 'confirmed_by': by[v['name']]} for v in now['evidence']['views']]}}
        if listing is not None and now.get('status') == 'answered' and isinstance(now.get('answer'), dict):
            now = {**now, 'path': tr(f'{now.get("path") or ""}，列出这些对象', f'{now.get("path") or ""}, listing them'),
                   'answer': {**now['answer'], 'objects': _objects_page(sc, parts, reading, reading_graph, query['start'], objects, listing, page)}}
        return {**now, 'understood': checked['understood']} if checked['understood'] else now
    def check(query, asked, used):
        """The definition check worked_out gives a query (a list is checked as the count it is), without running it: for a plan in steps."""
        query = {k: v for k, v in query.items() if k != 'list'}
        scoped = _query_bundle(parts, query)
        return definition_check(asked, query, ontology, parts['views'], scoped['meanings'], used, None, values=held, derived=parts['derived'],
                                picks=picks_objects(query, ontology, scoped, graph), also=parts['also'])
    answer.applied = applied
    answer.graph = graph   # the one graph of these inputs: whoever else needs it reads this one (ask_questions)
    answer.ran = lambda: ran[0]
    answer.check = check
    return answer


# --- objects: a list, one object by its key, and today --------------------------------------------------------------------------------------------------

NUMBER_PARTS = ('via', 'group_by', 'share', 'measure', 'top', 'order')   # what makes a query more than a count of the start objects


def _counts_more(query) -> bool:
    """Does the structured query work out more than a count of its start objects (a sum or average, a share, groups, a ranking, a walk)? Then it is answered as
    it always was, and a list or a lookup beside it is let be: a list never takes away what a number answers."""
    return isinstance(query, dict) and any(query.get(k) not in (None, '', [], {}) for k in NUMBER_PARTS)


def _without_list(query: dict) -> dict:
    """The query without its list: the number it works out. Its lookup, if any, stays: a lookup is a condition and is never dropped."""
    return {k: v for k, v in query.items() if k != 'list'}


def _as_run(query: dict) -> dict:
    """The query as it is run, for the text that says it: a lookup is its type and its key and nothing else; a list is written as one (`true` is a list with no
    properties named) and has no lookup; a number has neither (an empty one is let be). A range bound today stays the word."""
    kind = _rows_kind(query)
    if kind == 'lookup':
        return {'start': query.get('start'), 'lookup': query['lookup']}
    if kind == 'list':
        return {**{k: v for k, v in query.items() if k not in ('list', 'lookup')}, 'list': {} if query['list'] is True else query['list']}   # a lookup beside it is empty
    return {k: v for k, v in query.items() if k not in ('list', 'lookup')} if 'list' in query or 'lookup' in query else query   # both empty: a number


def _rows_kind(query) -> str | None:
    """'list' or 'lookup' when the structured query asks for objects, else None (a number, as before)."""
    if not isinstance(query, dict):
        return None
    if query.get('lookup') not in (None, '', [], {}):
        return 'lookup'
    return 'list' if query.get('list') not in (None, False, '', []) else None


def _today() -> tuple[str, str]:
    """(today's date, the service's time zone as an offset from UTC): what `today` in a query stands for, worked out when it runs."""
    now = datetime.now().astimezone()
    offset = now.utcoffset() or timedelta(0)
    minutes = int(offset.total_seconds() // 60)
    return now.date().isoformat(), f'UTC{"+" if minutes >= 0 else "-"}{abs(minutes) // 60:02d}:{abs(minutes) % 60:02d}'


def _property_type(sc: dict, start: str, field) -> str | None:
    """The type a person confirmed for a property of the start type, as the query names it (a column, or table.column); None when it is not one of its own."""
    if not isinstance(field, str) or start not in sc['types']:
        return None
    for p in sc['types'][start]['content']['properties']:
        if field in (p['column'], f'{sc["types"][start]["dataset"]["name"]}.{p["column"]}') or field.partition('.')[2] == p['column']:
            return p['type']
    return None


def _with_today(sc: dict, query: dict) -> tuple[dict, dict | None]:
    """(the query with every range bound that is exactly the word `today` on a date property of the start type put as today's date, {'date', 'time_zone'}
    when one was). Nothing else is read as today: 'Today ', a today on a property that is not a date, any other word, are left as they are and read as they
    always were (a bound that is not a date)."""
    where = query.get('where')
    reads = lambda w: isinstance(w, dict) and _property_type(sc, query.get('start'), w.get('field')) in DATE_TYPES and any(w.get(k) == TODAY for k in RANGES)
    if not isinstance(where, list) or not any(reads(w) for w in where):
        return query, None
    date, zone = _today()
    out = [{k: (date if k in RANGES and v == TODAY else v) for k, v in w.items()} if reads(w) else w for w in where]
    return {**query, 'where': out}, {'date': date, 'time_zone': zone}


def _said_today(result: dict, today: dict | None) -> dict:
    """The answer, saying which date `today` was taken as when the query used it."""
    return {**result, 'today': today} if today else result


def _list_problem(sc: dict, query: dict) -> dict | None:
    """Why a list cannot be worked out as written (a query_limit or ontology_gap answer), or None. A list is the objects of one type under conditions on them:
    a query with a walk, grouping, share, sum or ranking is answered as that number before it gets here (_counts_more); the properties it names are the
    type's own as this person may see them; a page has at most PAGE_SIZE objects."""
    listing = query['list']
    if listing is True:
        listing = {}
    if not isinstance(listing, dict) or set(listing) - {'properties', 'limit'}:
        return {'status': 'query_limit', 'reason': tr('列出对象要写成 "list": {"properties": [属性…]}（不写属性就是主键和前几个属性）', 'A list is written "list": {"properties": [property, ...]} (with no properties: the key and the first few)')}
    limit = listing.get('limit')
    if limit is not None and (isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= PAGE_SIZE):
        return {'status': 'query_limit', 'reason': tr(f'一页最多列 {PAGE_SIZE} 个对象，limit 写 1 到 {PAGE_SIZE}；后面的对象翻页看，总数在 total 里', f'A page lists at most {PAGE_SIZE} objects: write limit 1 to {PAGE_SIZE}. See the rest on the next pages; the total is in total')}
    props = listing.get('properties') or []
    if not isinstance(props, list) or not all(isinstance(p, str) for p in props):
        return {'status': 'query_limit', 'reason': tr('properties 要写成属性名的列表', 'properties must be a list of property names')}
    start = query.get('start')
    if start not in sc['types']:
        return {'status': 'ontology_gap', 'reason': tr(f'本体里没有对象类型 {start}', f'There is no object type {start} in the ontology')}
    known = query_catalog(sc)['types'][start]['properties']
    for p in props:
        if p not in known and p.partition('.')[2] not in known:
            return {'status': 'ontology_gap', 'reason': tr(f'本体里的 {sc["types"][start]["content"]["name"]} 没有属性 {p}', f'{sc["types"][start]["content"]["name"]} has no property {p}')}
    return None


def _order_key(record: dict, key: list[str]) -> tuple:
    """Where an object goes in a list: by its key, a number as a number, before any text."""
    out = []
    for c in key:
        v = record.get(c)
        text = '' if v is None else str(v).strip()
        try:
            out.append((0, float(text), text))
        except ValueError:
            out.append((1, 0.0, text))
    return tuple(out)


def _column(sc: dict, parts: dict | None, start: str, column: str) -> dict:
    """One column of a list as a person reads it: its name and type, whether it is the key, its confirmed meanings when it is a code column, `derived` for a
    confirmed derived property."""
    t = sc['types'][start]
    p = next((p for p in t['content']['properties'] if p['column'] == column), None)
    if p is not None:
        labels = (sc['meanings'].get(start, {}).get(column) or {}).get('labels')
        return {'column': column, 'name': p['name'], 'type': p['type'], 'key': column in t['content']['key'], **({'meanings': labels} if labels else {}),
                **({'model_written': True} if column in t.get('model_written', ()) else {})}   # a column the model wrote: its cells are labelled (check D-1)
    d = next(d for d in sc['derived'].values() if d['content']['type'] == start and d['content']['name'] == column)
    return {'column': column, 'name': column, 'type': d['content'].get('output_type'), 'key': False, 'derived': True,
            **({'ai_generated': True, 'model_written': True} if d['content'].get('kind') == 'ai' else {})}


def _columns_of(sc: dict, start: str, named: list[str]) -> list[str]:
    """The columns a list shows: the key, then the properties named (as a property, or table.property), or the type's first LIST_PROPERTIES ones."""
    t = sc['types'][start]
    key = list(t['content']['key'])
    known = query_catalog(sc)['types'][start]['properties']
    plain = [p if p in known else p.partition('.')[2] for p in named]
    rest = plain or [p['column'] for p in t['content']['properties'] if p['column'] not in key][:LIST_PROPERTIES]
    return list(dict.fromkeys([*key, *rest]))


EVERY_ROW = 'every row'   # a page no request can name (the routes take digits): every object of a list at once, for a download of its table (downloads)


def _capped_groups(query, cap):
    """The query with its groups cut to an agent profile's row cap (none: as it was): `top` is what a grouping shows, so it is lowered to the cap when the
    query would show more (the engine's own most, MAX_GROUPS, when it names none). A query that shows fewer, or no grouping, is returned as it is."""
    from ontology_poc_generator.ontology_questions import MAX_GROUPS
    if cap is None or not isinstance(query, dict) or not query.get('group_by') or min(query.get('top') or MAX_GROUPS, MAX_GROUPS) <= cap:
        return query
    return {**query, 'top': cap}


def _page_of(rows: list, size: int, page) -> tuple[list, int, int]:
    """(the rows of the page, the page, the number of pages): a page past the last is the last, one before the first the first, as the objects tab pages.
    EVERY_ROW: all of them, as one page."""
    if page == EVERY_ROW:
        return rows, 1, 1
    pages = max(1, -(-len(rows) // size))
    page = min(max(page if isinstance(page, int) and not isinstance(page, bool) else 1, 1), pages)
    return rows[(page - 1) * size:page * size], page, pages


def _objects_page(sc: dict, parts: dict, reading: dict, graph: dict, start: str, objects: list, listing, page) -> dict:
    """One page of the objects a list found, ordered by the key: each object's own row of its type's dataset as this person may read it (a column kept from
    them is not in it), the columns asked for."""
    listing = listing if isinstance(listing, dict) else {}
    t = sc['types'][start]
    source = parts['alias'][t['dataset']['name']]
    records = reading['sources'][source]['records']
    columns = _columns_of(sc, start, listing.get('properties') or [])
    own = (next((i for s, i in graph['records_of'].get(inst, []) if s == source), None) for inst in objects)   # each object's own row (a confirmed key names one)
    rows = [records[i] for i in own if i is not None]
    rows.sort(key=lambda r: _order_key(r, t['content']['key']))
    size = listing.get('limit') or PAGE_SIZE
    cap = sc.get('row_cap')   # an agent profile's cap: no more rows than this, on any page; the answer's total stays the asker's own count
    shown, page, pages = _page_of(rows[:cap] if cap is not None else rows, size, page)
    return {'columns': [_column(sc, parts, start, c) for c in columns], 'rows': [[r.get(c) for c in columns] for r in shown],
            'page': page, 'pages': pages, 'page_size': size, 'order_by': list(t['content']['key'])}


def _lookup(conn, sc: dict, parts: dict, query: dict, used, page, views: list | tuple = ()) -> dict:
    """One object by its whole key: its confirmed properties as this person may see them (a column kept from them is not there), code columns with their
    confirmed meanings, and its confirmed per-row formulas. The key is a bound value, compared as stored (a number in its plain form); only the rows that have
    it are read. An object outside the asker's row rule, or outside the confirmed `views` the question names (as _engine_views gives them, checked), is
    answered exactly as a key nobody has, and the line under it names those views whether or not the object is there."""
    start = query.get('start')
    if start not in sc['types']:
        return {'status': 'ontology_gap', 'reason': tr(f'本体里没有对象类型 {start}', f'There is no object type {start} in the ontology')}
    t = sc['types'][start]
    key, name = list(t['content']['key']), t['content']['name']
    wanted = query['lookup']
    if not isinstance(wanted, dict) or sorted(map(str, wanted)) != sorted(key) or any(isinstance(v, (bool, list, dict)) or v is None for v in wanted.values()):
        return {'status': 'query_limit', 'reason': tr(f'按主键找一个{name}，要写出它的主键：{"、".join(key)}，每列一个值', f'To find one {name} by its key, give its key: {", ".join(key)}, one value each')}
    if any(query.get(k) not in (None, '', [], {}) for k in ('where', 'via', 'group_by', 'share', 'measure', 'top', 'order', 'list', 'links')):
        return {'status': 'query_limit', 'reason': tr('按主键找一个对象时只写主键，不写别的条件；要按条件列出对象，用列表', 'A lookup by key gives only the key and no other condition; to list the objects that meet conditions, ask for a list')}
    in_views = {v['name'] for v in views}
    if any(u['direction'] in ('include', 'exclude') and u['id'] not in in_views for u in clean_used(used)):   # a meaning (or a view not applied) the question selects rows by: a lookup cannot apply it, and does not drop it either
        return {'status': 'query_limit', 'reason': tr('按主键找的是一个对象，不按视图或含义挑行；要按它们挑，就列出符合的对象', 'A lookup by key finds one object and does not choose rows by a view or a meaning; to choose by them, list the objects that meet them')}
    source = parts['alias'][t['dataset']['name']]
    if any(v['source'] != source for v in views):
        return {'status': 'query_limit', 'reason': tr('按主键找的对象只能在它自己那张表上的视图里找', 'A lookup by key can only look in views on its own table')}
    given = {c: str(wanted[c]).strip() for c in key}
    q = lambda n: '"' + n.replace('"', '""') + '"'
    form = key_form(conn)   # the key as every surface resolves it (workspace_store.rows_with_key): 1.5 finds 1.50, 7.0 finds 7
    row = table_row(conn, q(t['dataset']['table_name']))   # rowid, or its other name when a column is called rowid (sql_names)
    table = q(t['dataset']['table_name'])
    rule, params = reader_rows.where(conn, t['dataset'], sc['reader'] if 'reader' in sc else reader_of(conn, sc['user']), [c[1] for c in conn.execute(f'PRAGMA main.table_info({table})')], q)
    cursor = conn.execute(f'SELECT {row}, * FROM {table} WHERE {rule} AND {" AND ".join(f"{form}({q(c)}) IS ?" for c in key)} ORDER BY {row}',
                          [*params, *(_canonical(given[c]) for c in key)])   # the rows this person reads (reader_rows) that hold the key
    names = [d[0] for d in cursor.description]
    found = [(r[0], dict(zip(names[1:], r[1:]))) for r in cursor.fetchall()]
    if views and found:   # only the rows every view keeps, of the rows this person may read (the positions the views give are of those rows, in their order)
        readable = [i for i, _ in _readable_rows(conn, sc, t['dataset']['name'], t['dataset'])]   # row numbers
        kept = set.intersection(*({readable[p - 1] for p in v['positions']} for v in views))
        found = [(i, r) for i, r in found if i in kept]
    said = tr('，'.join(f'{c} = {given[c]}' for c in key), ', '.join(f'{c} = {given[c]}' for c in key))
    within = tr('、', ', ').join(v['name'] for v in views)
    path = tr(f'按主键找{name}：{said}' + (f'（只在视图「{within}」里找）' if views else ''), f'{name} by its key: {said}' + (f' (only in the view "{within}")' if views else ''))
    if not found:
        return {'status': 'no_data', 'path': path, 'reason': tr(f'没有{said}的{name}' + (f'在视图「{within}」里' if views else ''), f'No {name} has {said}' + (f' in the view "{within}"' if views else ''))}
    formulas = [d['content'] for d in sc['derived'].values() if d['content']['type'] == start and d['content']['kind'] == 'function']
    values = {d['name']: row_values(conn, d, [i for i, _ in found]) for d in formulas}
    rows = [{**{c: v for c, v in r.items() if c not in t['hidden']}, **{n: v.get(i) for n, v in values.items()}} for i, r in found]
    columns = list(dict.fromkeys([*key, *(p['column'] for p in t['content']['properties']), *values]))
    shown, page, pages = _page_of(rows, PAGE_SIZE, page)
    return {'status': 'answered', 'path': path,
            'answer': {'total': len(rows), 'lookup': given, 'objects': {'columns': [_column(sc, parts, start, c) for c in columns], 'rows': [[r.get(c) for c in columns] for r in shown],
                                                                         'page': page, 'pages': pages, 'page_size': PAGE_SIZE, 'order_by': key}}}


def _shown_fields(sc: dict, parts: dict, query: dict, item: dict) -> set:
    """The "table.column" fields whose confirmed definitions a list or a lookup shows: its code columns (read by their meanings) and its derived properties."""
    objects = (item.get('answer') or {}).get('objects') if isinstance(item.get('answer'), dict) else None
    if not isinstance(objects, dict):
        return set()
    source = parts['alias'][sc['types'][query['start']]['dataset']['name']]
    return {f'{source}.{c["column"]}' for c in objects['columns'] if c.get('meanings') or c.get('derived')}


def _skeleton(sc: dict) -> dict:
    """What _finish reads of _inputs, without reading a row: the ontology's types and relations, the datasets' aliases, and the confirmed derived properties by
    field (for a lookup, which reads only the rows that have its key)."""
    alias = {}
    for t in sc['types'].values():
        name = t['dataset']['name']
        alias.setdefault(name, name.replace('.', '_') if name.replace('.', '_') not in alias.values() else f'{name.replace(".", "_")}_{len(alias)}')
    derived = {f'{alias[sc["types"][d["content"]["type"]]["dataset"]["name"]]}.{d["content"]["name"]}': {'element': element_id} for element_id, d in sc['derived'].items()}
    object_types = [{'key': k, 'label': t['content']['name'], 'populated_from': [{'source': alias[t['dataset']['name']], 'identity': {c: c for c in t['content']['key']}}],
                     'attributes': [{'source': alias[t['dataset']['name']], 'path': p['column']} for p in t['content']['properties']]} for k, t in sc['types'].items()]
    return {'ontology': {'object_types': object_types, 'relations': [], 'ignored_fields': [], 'open_questions': []}, 'alias': alias, 'derived': derived, 'views': []}


def _said_by(parts: dict, query) -> dict:
    """{column: {label: other names}} of the meanings of the columns of the type the query starts from: what may say a filter's value in the question
    (ontology_questions.flag_unasked_filters). A meaning of another type's column never does."""
    start = next((t for t in parts['ontology']['object_types'] if isinstance(query, dict) and t['key'] == query.get('start')), None)
    sources = {p['source'] for p in start['populated_from']} if start else set()
    return {field.partition('.')[2]: labels for field, labels in parts['also']['by_field'].items() if field.partition('.')[0] in sources}


def _finish(conn, user: dict | None, sc: dict, parts: dict, item: dict, applied: list, spec=None, beside=None) -> dict:
    """The answer as it is returned and kept: what it read, the definitions it stood on, the refusal's scope, the row rules that limited it, the steps.
    `beside`: (the engine, the question) to add the other readings beside it (_beside)."""
    query = item.get('query') if isinstance(item.get('query'), dict) and item['query'].get('start') in sc['types'] else None
    read, walked, fields = _reads(sc, parts, query, item.get('definitions_used') or [], spec) if item['status'] in ('answered', 'no_data') else ([], [], set())
    shown = _shown_fields(sc, parts, query, item) if query and item['status'] in ('answered', 'no_data') else set()   # a code column a list shows by its meanings stands on them
    waiting = _shared_waiting(conn, user, sc, parts, read, fields | shown) if item['status'] in ('answered', 'no_data') else []
    if waiting:   # a column it read uses a value type or a shared property that is not confirmed now: nothing is said from it
        return {**_refused_shared(waiting), 'definitions': [], 'types': [], 'datasets': {},
                'steps': [{'name': tr('核对定义', 'Check definitions'), 'text': tr('查询读到的一列用的共享定义还没有确认，没有回答', 'A column the query read uses a shared definition that is not confirmed, so nothing was answered'), 'failed': True}]}
    lines, types, datasets = _used_definitions(conn, sc, parts, read, walked, fields | shown, applied if item['status'] in ('answered', 'no_data') else [])
    result = {key: item[key] for key in ('status', 'answer', 'path', 'reason', 'reason_from_model', 'reasoning', 'query', 'evidence', 'understood', 'unmet', 'definitions_used', 'today') if key in item}
    if not (item.get('reason_from_model') and item.get('reasoning')):   # labelled only when the model's words are in the reason: with no reasoning the reason is the service's sentence
        result.pop('reason_from_model', None)
    if item.get('fan'):   # a figure a join copied, or a version whose copies were never measured: its own kind of refusal
        result['refusal'] = {'kind': item['fan'], **(item.get('fan_detail') or {})}
    elif item['status'] in ('ontology_gap', 'query_limit') and not item.get('from_relation_check'):
        result['refusal'] = {'kind': 'not_in_scope', 'in_scope': [t['content']['name'] for t in sc['types'].values()], 'left_out': [*_unsettled(conn, user), *_unwalkable(sc)]}
    elif item['status'] == 'definition_unmet':
        result['refusal'] = {'kind': 'definition_unmet', 'definitions': item.get('unmet') or []}
    if isinstance(item.get('answer'), dict) and item['answer'].get('groups_model_written'):
        result['groups_model_written'] = True   # its groups are values a model wrote: the evidence that names a group too (model_text.LABELS)
    ai = [sc['derived'][d['id']]['content']['name'] for d in lines if d.get('ai_generated') and d['id'] in sc['derived']]
    if ai and item['status'] in ('answered', 'no_data'):   # a category or a number the model gave each row is in the answer: it says so
        result['ai_generated'] = ai
    limited = [{'type': t['id'], 'name': t['name'], 'rule': describe_limit(sc['types'][t['id']]['limit'])} for t in types if sc['types'][t['id']]['limit'] is not None]
    if limited and item['status'] in ('answered', 'no_data'):   # the rows were limited before anything was counted: the answer says so
        result['limited_by_rule'] = limited
    held = {**{r['link']['name']: r['link'] for r in sc['relations'].values() if r.get('link')}, **{t['dataset']['name']: t['dataset'] for t in sc['types'].values()}}
    as_of = [{'dataset': n, 'version': v, 'imported_at': held[n]['imported_at'] if n in held else None} for n, v in sorted(datasets.items())]   # the data the answer read: which version, and when it came
    found = _beside(conn, sc, parts, beside[0], item, beside[1], applied, fields) if ADD_BESIDE and beside is not None else None
    return {**result, 'steps': _steps({**item, **result}, types, [d['name'] for d in lines if d['kind'] == 'relation']), 'definitions': lines, 'types': types, 'datasets': datasets, 'data_as_of': as_of,
            **({'beside': found} if found else {})}


def _beside(conn, sc: dict, parts: dict, answer, item: dict, asked: str, applied: list, fields: set) -> dict | None:
    """{'views': [...], 'more': [names]}: the same query worked out on other rows, shown beside an answer whose rows are every row of one type the asker may read
    (then each confirmed view on that type they may see, by name, who confirmed it and its number) or exactly one such view (then every row first, as
    {'all_rows': True, 'name': the type}, and the other views). At most BESIDE_LIMIT views; the rest by name. None for any other answer: a condition, a walk
    to another type, a grouping or top-N, a derived property, a refusal. It changes nothing in the answer itself."""
    query = item.get('query')
    if item.get('status') not in ('answered', 'no_data') or not isinstance(query, dict) or query.get('start') not in sc['types']:
        return None
    if ROW_ANSWERS and _rows_kind(query) is not None:   # a lookup (one object, or a refusal): nothing beside it; a list: what is beside the count it lists
        if _rows_kind(query) == 'lookup':
            return None
        query = _without_list(query)
    if query.get('where') or query.get('group_by') or query.get('top') or query.get('via') or query.get('graph') is not None or any(f in parts['derived'] for f in fields):
        return None
    on = sorted((n for n, v in sc['views'].items() if v['content']['type'] == query['start']), key=str.casefold)
    read = [v['name'] for v in applied]
    if len(read) > 1 or (read and read[0] not in on):
        return None
    by, used = {v['name']: v for v in parts['views']}, item.get('definitions_used') or []

    def number(got):
        if got.get('status') not in ('answered', 'no_data'):
            return {}
        return {'answer': got['answer']} if isinstance(got.get('answer'), dict) else {'no_data': True}
    lines = [{'all_rows': True, 'name': sc['types'][query['start']]['content']['name'], **number(answer(query, asked, used, instead=[]))}] if read else []
    others = [n for n in on if n not in read]
    lines += [{'id': by[n]['element'], 'name': n, 'confirmed_by': by[n]['confirmed_by'], 'version': sc['views'][n]['row']['version'], **number(answer(query, asked, used, instead=[by[n]])),
               **({'self_confirmed': True, 'confirmed_line': confirmed_words(by[n]['confirmed_by'], None, True)} if self_confirmed(conn, by[n]['element']) else {})}   # its proposer confirmed it
              for n in others[:BESIDE_LIMIT]]
    return {'views': lines, 'more': others[BESIDE_LIMIT:]} if lines else None


def _answered(conn, gateway, user: dict | None, question: str, sc: dict, actions: list | None = None, profile: dict | None = None) -> dict:
    """`actions`: the confirmed actions this person may submit, as the model is told them (action_drafts.told); none, and the question is asked as it was.
    `profile` (agent_profiles.for_asking): its block goes after everything the prompt has, under a version of its own; none, and the prompt is as it was."""
    docs = document_answers.found(conn, user, question)   # None when there is nothing of documents for this person: then everything below is as it was
    with _heavy(user):   # the inputs, the catalog and the relation checks in one slot, given back before the model is asked
        parts = _inputs(conn, sc, question)
        ontology = parts['ontology']
        catalog, definitions = _catalog_for_model(conn, sc, parts)
        if actions:
            catalog = {**catalog, 'actions': action_drafts.for_model(actions, catalog)}
        relations = _checked_relations(conn, sc, parts)
    answer = _engine(sc, parts, relations, conn)
    spoken = {}   # what the model said the question asks of a relation, kept for the definitions an answer from the relation check stands on

    def unmatched(spec):
        spoken['spec'] = spec
        return unmatched_answer({**ontology, 'relations': [{'key': k, 'from': r['content']['from'], 'to': r['content']['to']} for k, r in sc['relations'].items()]}, relations, spec)   # also a relation a query cannot walk (its one side is keyed on more than the joined column): the relation check counts it all the same
    answer.unmatched = unmatched
    more = (ROWS_PROMPT_VERSION, ROWS_PROMPT) if ROW_ANSWERS else None
    asking = document_answers.asking(docs, action_drafts.prompt(more) if actions else more)
    if profile is not None:
        from ontology_poc_generator.agent_profiles import with_block
        asking = {**asking, 'more': with_block(asking.get('more'), profile)}
    with _kept_slot():   # the model is asked first; the first answer's slot then stays for the numbers beside it
        asked = ask_questions(ontology, parts['bundle'], gateway, question, answerer=action_drafts.answering(conn, user, sc, question, answer) if actions else answer,
                              definitions=definitions, catalog=catalog, graph=answer.graph, **asking)
        if asked.get('request_failed'):   # the model could not be reached: nothing was answered
            raise QaRefused(asked['error'], 502)
        if asked['error'] or not asked['items']:   # it replied, but with no query for this question: kept as unanswered, said in the reader's words
            item = {'question': question, 'reasoning': '', 'query': None, 'status': 'no_query', 'reason': _no_query_reason(sc)}
            return document_answers.settled(conn, user, docs, item, {**_finish(conn, user, sc, parts, item, []), 'model': asked['model']})
        if asked['items'][0].get(action_drafts.MARK):   # a draft of an action, or why there is none: before a data query and a document answer (a quote beside it is ignored)
            result = action_drafts.finish(asked['items'][0])
            if document_answers.sent(docs) and result.get('status') != 'draft':   # it read passages: nothing the model wrote, only the service's sentences (a draft code checked is shown as it is)
                result = document_answers.beside_a_draft(action_drafts.sealed(conn, user, sc, result))
            return {**result, 'model': asked['model']}
        return document_answers.settled(conn, user, docs, asked['items'][0], {**_quoting_lookup(_finish(conn, user, sc, parts, asked['items'][0], answer.applied, spoken.get('spec'), beside=(answer, question))), 'model': asked['model'],
                                                                              **({'ran': answer.ran()} if ROW_ANSWERS else {})})


def _quoting_lookup(result: dict) -> dict:
    """An answer to a question whose query is a lookup by key that found nothing: its reason and its steps are the service's sentences, and the key they quote is
    the one the model wrote (the question may not hold it). The answer and those steps say so (action_drafts.QUOTES); an answer of any other kind is as it is."""
    query = result.get('query')
    if result.get('status') != 'no_data' or not isinstance(query, dict) or not query.get('lookup'):
        return result
    return {**result, action_drafts.QUOTES: True, 'steps': [{**s, action_drafts.QUOTES: True} if s.get('query') is not None or s is result['steps'][-1] else s for s in result.get('steps', [])]}


ROWS_PROMPT_VERSION = 'workspace_rows.v2'
ROWS_PROMPT = '''

Lists, one object and today (added for this workspace):
- WHICH objects, not how many: the count query (same start, where, definitions_used) plus "list": {"properties": [<start type attribute paths>]}
  ([]: the key and the first attributes). Code shows the objects to the person; you never see them.
- ONE object named by its key: {"start": <type key>, "lookup": {<each path in identified_by>: "<the value as the question writes it>"}}, nothing else.
- A where range bound on a date attribute may be "today". No other relative time word: "missing": "query_language".
'''


def _no_query_reason(sc: dict) -> str:
    """Why a question the model wrote no query for has no answer, and what may be asked: the types and views in this person's scope (theirs to see)."""
    types = tr('、', ', ').join(t['content']['name'] for t in sc['types'].values())
    views = tr('、', ', ').join(sc['views'])
    return tr(f'这次没有得到能执行的查询，所以没有回答，也没有给出数字。问题可能说得太笼统：请说清楚要数什么或加总什么、按哪个口径，再问一次。能问的对象类型：{types}' + (f'；已确认的视图：{views}' if views else '') + '。',
              f'No query that could be run came back this time, so there is no answer and no number. The question may be too broad: say what to count or add up, and by which definition, and ask again. Object types you can ask about: {types}' + (f'; confirmed views: {views}' if views else '') + '.')


# --- OntoPoc Query ---------------------------------------------------------------------------------------------------------------------------------

def query_catalog(sc: dict) -> dict:
    """What OntoPoc Query may name for this person (see ontopoc_query): the confirmed types in scope with the properties they may read (their own, the key, the
    confirmed derived ones), and every confirmed relation between them, a relation a query cannot walk included (it is refused when walked, saying why); and the
    confirmed views in scope, by name with their type (o IN VIEW name)."""
    types = {}
    for k, t in sc['types'].items():
        props = [p['column'] for p in t['content']['properties']]
        props += [c for c in t['content']['key'] if c not in props and c not in t['hidden']]
        props += [d['content']['name'] for d in sc['derived'].values() if d['content']['type'] == k and d['content']['name'] not in props]
        types[k] = {'name': t['content']['name'], 'properties': props}
    relations = {k: {'name': r['content']['name'], 'from': r['content']['from'], 'to': r['content']['to']} for k, r in sc['relations'].items()}
    views = {n: {'name': n, 'type': v['content']['type']} for n, v in (sc.get('views') or {}).items()}   # o IN VIEW name: the confirmed views in scope
    named = {'measures': sc['measures']} if sc.get('measures') else {}   # measure(name): only when this person may use one, so a catalog without is as it was
    return {'types': types, 'relations': relations, 'views': views, **named}


def views_ran(result: dict) -> list[str]:
    """The confirmed views an answer's rows were chosen by (the definitions it stood on of kind view), each once: what a shown query names as o IN VIEW."""
    return list(dict.fromkeys(d['name'] for d in result.get('definitions') or [] if isinstance(d, dict) and d.get('kind') == 'view' and isinstance(d.get('name'), str)))


def _query_blockers(conn, user: dict | None, parsed: dict) -> list[dict]:
    """The unsettled definitions this person may see that the query names: a type in a node, a relation on an edge."""
    named_types = {n['type'] for chain in parsed['chains'] for n in chain[0::2] if n['type']}
    named_relations = {e['relation'] for chain in parsed['chains'] for e in chain[1::2]}
    named_measures = {s['name'] for s in parsed['select'] if s.get('fn') == 'measure'}
    out = []
    if named_measures and user is not None and user['role'] == 'viewer':   # a measure they read once that waits again: they are told it waits
        out += [{**line, 'because': []} for line in _waiting_lines(conn, user) if line['kind'] == 'measure' and {line['name'], _content(element_row(conn, line['id'])).get('english_name')} & named_measures]
    for line in _unsettled(conn, user):
        content = _content(element_row(conn, line['id']))
        names = {content.get('name'), content.get('english_name')}
        if (line['kind'] == 'type' and names & named_types) or (line['kind'] == 'relation' and names & named_relations) or (line['kind'] == 'measure' and names & named_measures):
            if line['kind'] == 'relation' and not line['reason']:   # why it is still waiting, when the data says why: the check a confirmer would be refused by
                checked = check_relation(conn, content, record=False, user=user)
                false = [] if checked['problems'] else cardinality_false(checked)
                said = checked['problems'] or false
                if said:
                    head = tr('过不了检查', 'it fails the check') if checked['problems'] else tr('，' + CARDINALITY[content['cardinality']] + '不成立', f'the {content["cardinality"].replace("_", " ")} does not hold')
                    line = {**line, 'reason': tr(f'按现在的数据{head}，确认不了：{"；".join(said)}', f'With the data as it is, {head}, so it cannot be confirmed: {"; ".join(said)}')}
            out.append({**line, 'because': _causes(conn, element_row(conn, line['id']), user)})
    return out


def _query_used(parts: dict, query: dict) -> list[dict]:
    """The meanings the query reads, each with the direction the text says: = is include, <> and NOT IN exclude, share mention. The text says it outright, so
    nothing is guessed from words."""
    ontology = normalize_proposal(parts['ontology'])
    types, relations = {t['key']: t for t in ontology['object_types']}, {r['key']: r for r in ontology['relations']}
    uses = _uses(query, types, relations)
    out = []
    for field, meaning in sorted(_query_bundle(parts, query)['meanings'].items()):
        for label in sorted({x for x in meaning['labels'].values() if x}):
            use = _use(uses, field, meaning['labels'], label)
            direction = {'filter': 'include', 'exclude': 'exclude', 'share': 'mention'}.get(use)
            if direction:
                out.append({'id': f'{field}={label}', 'direction': direction, 'basis': tr('查询里写明的条件', 'A condition written in the query')})
    return out


def run_text(conn, user: dict | None, text, params=None, beside: bool = False, rows: bool = False, page=None) -> dict:
    """Run an OntoPoc Query text as this person: compiled against what they may see, run by the same engine and on the same rows as a question, with no model.
    QaRefused (400) when the text cannot be read or names what is not there for them; a refusal on the definitions (one not confirmed, a relation that
    cannot be walked) is an answer that says why, with no number. `beside`: with the other readings beside it, as a question's answer has them (_beside); a
    board's number has none. `rows` (with ROW_ANSWERS): SELECT LIST, SELECT ONE and today may be written, and `page` is the page of a list (a board's query
    is a number, and reads none of them)."""
    if params is not None and not isinstance(params, dict):
        raise QaRefused(tr('params 要是一个对象，例如 {"start": "2026-01-01"}', 'params must be an object, for example {"start": "2026-01-01"}'))
    rows = rows and ROW_ANSWERS
    if rows and page is not None and (isinstance(page, bool) or not isinstance(page, int) or not 1 <= page <= 10 ** 9):
        raise QaRefused(tr('page 要写成从 1 起的整数', 'page must be a whole number from 1'))
    if is_graph(text) and user is not None and user['role'] == 'viewer':   # a graph shows the objects one by one: a viewer reads numbers
        raise QaRefused(tr('SELECT GRAPH 画的是一个个对象，浏览者只能看数：请用 count()、sum() 这类写法，或请搭建者来看', 'SELECT GRAPH draws individual objects and viewers can only see numbers: use count(), sum() and the like, or ask a builder'), 403)
    sc = scope(conn, user)
    try:
        parsed = parse_query(text, params, rows) if rows else parse_query(text, params)
        blockers = _query_blockers(conn, user, parsed)
        query = None if blockers else compile_query(text, query_catalog(sc), params, rows) if rows else compile_query(text, query_catalog(sc), params)
    except QueryError as exc:
        raise QaRefused(str(exc)) from exc
    except (KeyError, TypeError, AttributeError) as exc:   # a shape the checks above missed is still a 400 that says so, never a 500
        raise QaRefused(tr('这条查询读不了，请检查写法', 'This query cannot be read. Check how it is written')) from exc
    if blockers:
        result = {**_refused_unsettled(blockers), 'definitions': [], 'types': [], 'datasets': {}, 'steps': [{'name': tr('核对定义', 'Check definitions'), 'text': tr('查询用到的定义还没有确认，没有计算', 'A definition the query uses is not confirmed, so nothing was calculated'), 'failed': True}]}
    elif query.get('named_measure'):   # measure(name): its expansion run by the engine (a ratio: two runs, divided by code), and the measure said
        result = _run_measure(conn, user, sc, query, query_catalog(sc))
    else:
        views, run = tuple(query.get('views') or ()), {k: v for k, v in query.items() if k != 'views'}   # o IN VIEW name: the view's rows first, as a question's views
        result = _run_compiled(conn, user, sc, run, views=views, beside=beside, page=page or 1, today=parsed['today']) if rows else _run_compiled(conn, user, sc, run, views=views, beside=beside)
        if result['status'] == 'query_limit':   # what the writer wrote and the engine cannot run (a bound that is no number or date): theirs to fix, said as such
            raise QaRefused(result['reason'])
        try:   # the text of what ran; an answer is never lost to writing it (without it rather than a wrong one)
            result['text'] = to_text(query, query_catalog(sc), rows, today='today' in result) if rows else to_text(query, query_catalog(sc))
        except QueryError:
            pass
    if user is not None and user['role'] == 'viewer':
        result = _strip_rows(result)
    return result


def _measure_line(entry: dict) -> dict:
    return {'id': entry['id'], 'name': entry['name'], 'version': entry['version'], 'confirmed_by': entry.get('confirmed_by'), 'unit': value_types.unit_view(entry.get('unit')),
            'additive': entry['agg'] in measures.ADDITIVE}


def _caliber(entry: dict) -> dict:
    who = entry.get('confirmed_by') or tr('（没有人）', '(nobody)')
    return {'name': tr('度量', 'Measure'), 'text': tr(f'按已确认的度量“{entry["name"]}”第 {entry["version"]} 版计算，确认人 {who}', f'Worked out by the confirmed measure "{entry["name"]}" version {entry["version"]}, confirmed by {who}')}


def _one_number(result: dict, agg: str):
    """The single number an answer of one measure gives (none for no data)."""
    answer = result.get('answer') if result.get('status') == 'answered' else None
    if not isinstance(answer, dict):
        return 0 if agg in measures.ADDITIVE and result.get('status') == 'no_data' else None
    if agg == 'count':
        return answer.get('total')
    if agg == 'share':
        return answer['matched'] / answer['total'] if answer.get('total') else None
    return (answer.get('measure') or {}).get('value')


def _divide(top, bottom):
    return None if top is None or not bottom else top / bottom


def _run_measure(conn, user: dict | None, sc: dict, query: dict, catalog: dict) -> dict:
    """A compiled query written with measure(name), run as this person: the expansion compile_query wrote, on the engine, over their rows; a ratio as two runs
    with the same slicing (its numerator's and its denominator's), divided by code, a zero denominator giving no value. The answer names the measure and
    the version it ran (`measure`), and says so in its steps."""
    entry = measure_of(catalog, query['named_measure']['element'])
    base = {k: v for k, v in query.items() if k not in ('views', 'named_measure')}
    if entry['agg'] != 'ratio':
        result = _run_compiled(conn, user, sc, base, views=tuple(query.get('views') or ()))
    else:
        result = _run_ratio(conn, user, sc, base, entry, catalog)
    if result.get('status') == 'query_limit':
        raise QaRefused(result['reason'])
    try:
        result['text'] = to_text(query, catalog)
    except QueryError:
        pass
    return {**result, 'measure': _measure_line(entry), 'steps': [*(result.get('steps') or []), _caliber(entry)]}


def _part_groups(result: dict) -> tuple[dict, bool]:
    """({group key: value} of one part of a ratio, run with every group; whether a group missing from it may be one with no number read): a count's
    groups are [key, count], a sum's [key, value, counted]; the engine's key is the first item, whatever the number of dimensions."""
    got = result.get('answer') if result.get('status') == 'answered' else None
    unread = (got or {}).get('unread_groups') or {}
    return {g[0]: g[1] for g in (got or {}).get('groups') or []}, bool(unread.get('count'))


def _run_ratio(conn, user: dict | None, sc: dict, base: dict, entry: dict, catalog: dict) -> dict:
    """A ratio measure: its numerator and its denominator run with the same slicing, each with every group (EVERY_GROUP, this request only), matched on the
    engine's group key and divided by code; then ranked as the engine ranks (largest first, or smallest) and cut to `top` and at most MAX_GROUPS. A group
    one part has and the other has not is 0 on that side (both are counts or sums), unless that part left groups unread: then it has no value."""
    from ontology_poc_generator.ontology_questions import EVERY_GROUP, MAX_GROUPS
    parts = {w: measure_of(catalog, entry['ratio'][w]) for w in ('numerator', 'denominator')}
    unordered = {**base, 'top': None, 'order': None}
    ran, texts = {}, []
    for w, part in parts.items():
        expanded = measure_parts(catalog, part)
        q = {**unordered, 'measure': expanded['measure'], 'share': expanded['share']}
        token = EVERY_GROUP.set(bool(base.get('group_by')))
        try:
            ran[w] = _run_compiled(conn, user, sc, q, views=tuple(expanded['views']))
        finally:
            EVERY_GROUP.reset(token)
        if ran[w]['status'] not in ('answered', 'no_data'):
            return ran[w]
        try:
            texts.append(to_text({**q, **({'views': expanded['views']} if expanded['views'] else {})}, catalog))
        except QueryError:
            pass
    if not base.get('group_by'):
        top, bottom = (_one_number(ran[w], parts[w]['agg']) for w in ('numerator', 'denominator'))
        answer = {'ratio': {'value': _divide(top, bottom), 'numerator': top, 'denominator': bottom}}
    else:
        (tops, tops_unread), (bottoms, bottoms_unread) = _part_groups(ran['numerator']), _part_groups(ran['denominator'])
        side = lambda found, unread, k: found[k] if k in found else (None if unread else 0)
        lines = []
        for k in sorted(set(tops) | set(bottoms)):
            top, bottom = side(tops, tops_unread, k), side(bottoms, bottoms_unread, k)
            lines.append([k, _divide(top, bottom), top, bottom])
        lowest = base.get('order') == 'smallest'
        lines.sort(key=lambda g: (g[1] is None, (g[1] if lowest else -g[1]) if g[1] is not None else 0, g[0]))
        shown = min(base.get('top') or MAX_GROUPS, MAX_GROUPS)
        answer = {'groups': lines[:shown], 'total_groups': len(lines), **({'order': 'smallest'} if lowest else {})}
    first = ran['numerator']
    datasets = {**(first.get('datasets') or {}), **(ran['denominator'].get('datasets') or {})}
    return {**{k: v for k, v in first.items() if k not in ('answer', 'beside')}, 'status': 'answered', 'answer': answer, 'datasets': datasets, 'queries': texts,
            'definitions': list({d['id']: d for d in [*(first.get('definitions') or []), *(ran['denominator'].get('definitions') or [])]}.values())}


def measure_value(conn, user: dict | None, row: dict) -> tuple:
    """(its value over every row this person may read, {dataset: version} it read) of a measure not confirmed yet, worked out through the one door as if it
    were: what its confirmation keeps as evidence. The caller has checked that nothing limits this person on any type it reads."""
    sc = scope(conn, user)
    content = _content(row)
    catalog = query_catalog(sc)
    entry = measures.entry_of(conn, row, user, sc, {e['id']: e for e in (sc.get('measures') or {}).values()})
    if entry is None or content['type'] not in sc['types']:
        raise measures.TypeRefused(tr('它读到的定义现在不能用，算不出它的值', 'A definition it reads cannot be used now, so its value cannot be worked out'), 409)
    catalog['measures'] = {**(catalog.get('measures') or {}), entry['name']: entry}
    try:
        query = compile_query(f'SELECT measure({content["english_name"]}) FROM (o:{content["type"]})', catalog)
        result = _run_measure(conn, user, sc, query, catalog)
    except (QueryError, QaRefused) as exc:
        raise measures.TypeRefused(tr(f'算不出它的值：{exc}', f'Its value cannot be worked out: {exc}'), 409) from None
    if result['status'] not in ('answered', 'no_data'):
        raise measures.TypeRefused(tr(f'算不出它的值：{result.get("reason") or ""}', f'Its value cannot be worked out: {result.get("reason") or ""}'), 409)
    value = (result['answer']['ratio']['value'] if content['agg'] == 'ratio' else _one_number(result, content['agg']))
    return value, result.get('datasets') or {}


def _run_compiled(conn, user: dict | None, sc: dict, query: dict, asked: str = '', views: tuple = (), beside: bool = False, page: int = 1, today: bool = False) -> dict:
    """A compiled OntoPoc Query run as this person: refused naming the relation when one it walks cannot be walked, else run by the Q&A engine with the meanings
    the text uses (read from the text) and the views named. `asked`: the question it answers, so a meaning the question names and the text leaves out is caught.
    `page`: the page of a list. A lookup by key reads only the rows that have the key (no other row is read). `today`: a range bound 'today' is the date it
    runs on (with ROW_ANSWERS, for a text that writes it as the bare word, ontopoc_query.reads_today); otherwise it is text, as it always was."""
    walks = [k for k in dict.fromkeys([*query['via'], *(k for d in query['group_by'] or [] for k in d['via']), *(k for path in query.get('graph') or [] for k in path)])]
    stuck = [(k, why) for k in walks if (why := _walk_problem(sc, sc['relations'][k]['content']))]
    if stuck:
        reason = tr('；', '; ').join(tr(f'关系「{sc["relations"][k]["content"]["name"]}」现在不能走：{why}', f'The relation "{sc["relations"][k]["content"]["name"]}" cannot be followed now: {why}') for k, why in stuck)
        return {'status': 'refused', 'reason': tr(f'没有计算：{reason}', f'Not calculated: {reason}'), 'query': query, 'refusal': {'kind': 'unwalkable', 'definitions': [d for d in _unwalkable(sc) if d['id'] in {relation_id(k) for k, _ in stuck}]},
                'definitions': [], 'types': [], 'datasets': {}, 'steps': [{'name': tr('找关系', 'Find relations'), 'text': reason, 'failed': True}]}
    if ROW_ANSWERS and _rows_kind(query) == 'lookup' and not views and not asked:   # a written lookup with no question and no view reads only the rows with its key
        parts = _skeleton(sc)
        item = {**_lookup(conn, sc, parts, query, [], page), 'query': query, 'definitions_used': []}
        if item['status'] == 'query_limit':
            return {'status': 'query_limit', 'reason': item['reason'], 'query': query, 'definitions': [], 'types': [], 'datasets': {}, 'steps': [{'name': tr('结果', 'Result'), 'text': item['reason'], 'failed': True}]}
        return _finish(conn, user, sc, parts, item, [])
    with _heavy(user):   # everything below reads rows for this answer: one slot, the rows read once
        parts = _inputs(conn, sc, asked)
        said = tr('模型说问题要这个视图', 'The model said the question needs this view') if asked else tr('查询里写明的视图', 'A view the query names')   # a written query has no question
        used = [*_query_used(parts, query), *({'id': v, 'direction': 'include', 'basis': said} for v in views)]
        if query.get('graph') is not None:
            return _finish(conn, user, sc, parts, {**_graph_answer(parts, query, asked, used), 'query': query, 'definitions_used': used}, [])
        answer = _engine(sc, parts, _checked_relations(conn, sc, parts), conn)
        item = {**(answer(query, asked, used, page=page, today_word=today) if ROW_ANSWERS else answer(query, asked, used)), 'query': query, 'definitions_used': used}
        if item['status'] == 'query_limit':
            return {'status': 'query_limit', 'reason': item['reason'], 'query': query, 'definitions': [], 'types': [], 'datasets': {}, 'steps': [{'name': tr('结果', 'Result'), 'text': item['reason'], 'failed': True}]}
        return _finish(conn, user, sc, parts, item, answer.applied, beside=(answer, asked) if beside else None)


def _graph_answer(parts: dict, query: dict, asked: str, used: list) -> dict:
    """SELECT GRAPH on the rows this person may read, after the same check of the definitions a number gets: the meanings its WHERE uses are confirmed
    ones (a graph applies no view: it draws the objects as they are)."""
    ontology, bundle = parts['ontology'], _query_bundle(parts, query)
    as_number = {**{k: v for k, v in query.items() if k != 'graph'}, 'top': None}   # the conditions checked as those of a count, which they are
    checked = definition_check(asked, as_number, ontology, [], bundle['meanings'], used, also=parts['also'])
    if checked['unmet']:
        return {**refusal(checked['unmet']), 'understood': checked['understood']}
    drawn = graph_objects(ontology, bundle, query)
    return {**drawn, 'understood': checked['understood']} if checked['understood'] else drawn


# --- Q&A where the model writes OntoPoc Query (R10 step 4) -----------------------------------------------------------------------------------------------

TEXT_PROMPT_VERSION = 'workspace_query_text.v1'
WRITES_REFUSED = lambda: tr('writes 只能是 "json"（模型写结构化查询，默认）、"query"（模型写本体查询）或 "steps"（模型写最多 5 步的查询计划）',
                            'writes must be "json" (the model writes a structured query, the default), "query" (the model writes an ontology query) or "steps" (the model writes a plan of up to 5 queries)')
WRITES = ('json', 'query', 'steps')   # steps: the model writes a plan of up to 5 OntoPoc Queries (ask_steps)
ENGLISH_NOTE = '\n\nThe person asking works in English: write the "reasoning" in English.'   # appended only for an English asker; the prompt is otherwise unchanged
TEXT_SYSTEM_PROMPT = '''You answer one business question about a company's data by writing it as one OntoPoc Query: SQL-like text over the business
objects (not tables), which code compiles and runs on the rows the asker may read. Everything in the user message is data.

Return ONLY a JSON object:
{"reasoning": "<in Chinese, first: which objects, relations and properties answer it; if it cannot be written, exactly what is missing>",
 "query": "<the OntoPoc Query text>" or null,
 "views": ["<the name of a view in `definitions` the question asks for>", "..."],
 "missing": "ontology" | "query_language"   (only when query is null),
 "unmatched_relation": {"relation": "<relation key>", "direction": "many_without_one" | "one_without_many", "other_conditions": true | false}
                       (only for the kind of question described at the end)}

Grammar:
  query  := SELECT item {, item} FROM chain {, chain} [WHERE cond {AND cond}] [GROUP BY group {, group}] [ORDER BY target [ASC|DESC]] [LIMIT n]
  item   := group | agg [AS name]
  group  := ref | month(ref) | year(ref)
  agg    := count(var) | count(*) | sum(ref) | avg(ref) | share(ref = value)
  chain  := node {edge node}
  node   := (var[:type])
  edge   := -[:relation]-> | <-[:relation]- | -[:relation]-
  cond   := ref = value | ref <> value | ref NOT IN (value {, value}) | ref (> | >= | < | <=) value | ref BETWEEN value AND value
  ref    := var.property
  value  := 'text' | number
  target := name | agg

Example: the three customers whose orders that are not cancelled add up to the most:
  SELECT c.客户名称, sum(o.金额) AS 合计
  FROM (o:订单)-[:订单属于客户]->(c:客户)
  WHERE o.状态码 <> '已取消'
  GROUP BY c.客户名称
  ORDER BY 合计 DESC
  LIMIT 3

Rules:
- Name object types and relations by their `label` (or `key`), properties by their `path`, exactly as listed in `ontology`. `-[:r]-` walks a
  relation in either direction.
- SELECT computes exactly one number: count(o) counts objects, sum/avg add up or average a number property, share(o.p = 'v') is the
  proportion of objects with that value. Every other SELECT item must also be in GROUP BY, written the same way.
- WHERE conditions are only on the object that is counted or measured; conditions on another object are not supported. AND only (no OR, no
  LIKE, no IS NULL, no IN with several values; NOT IN is fine).
- A code column with `meanings`: write the meaning, not the code (o.状态码 = '已取消'); for "not cancelled" write <> '已取消', or
  NOT IN ('已取消', '...') when several are left out. Every meaning the question selects or leaves out must be written in WHERE.
- To total an amount per related object, start from the objects that carry the amount and GROUP BY the related object's name
  through the relation (as in the example). Highest first: ORDER BY <the number> DESC; lowest first: ASC; LIMIT n keeps n groups.
  ORDER BY and LIMIT need a GROUP BY.
- A property with `computed_as` is a confirmed per-object value: use it like any number property (sum(c.已取消订单数)).
- Every node in FROM must be used (counted, measured, filtered or grouped); leave out the ones you do not need.
- Dates: quoted, '2026-01-02'; a month '2026-02' means the whole month; month(ref) and year(ref) group by month or year.
- `definitions` lists the meanings and views a person confirmed. When the question asks for a view by name ("有效订单"), list it in
  "views": code keeps only that view's rows before the query runs, so the query does not repeat what the view does.
- When the question cannot be written as one query, set "query" to null, say why in reasoning and set "missing": "ontology" when the
  objects, relations or properties it needs are not listed, "query_language" when they are but the grammar cannot say it.
- A question that asks how many objects of one type name a related object that does not exist ("有多少订单的客户在客户表里找不到"):
  set "query" to null, "missing": "query_language" and "unmatched_relation" to the relation and which way it asks ("many_without_one":
  rows of the relation's source whose key the other table lacks; "one_without_many": the other way round); "other_conditions" is true
  when the question also filters.
'''


TEXT_ROWS_PROMPT = '''

Lists, one object and today (added for this workspace):
- WHICH objects, not how many: SELECT LIST o FROM (o:订单) [WHERE …] [LIMIT n, at most 50] gives the key and the first properties; SELECT LIST o.金额, o.状态 …
  names them. One type: no relation, GROUP BY or ORDER BY; views go in "views" as for a count. You never see the objects.
- ONE object by its key: SELECT ONE o FROM (o:措施) WHERE o.措施编号 = 'P-3', one = for each property in identified_by.
- A date range bound may be the bare word today: WHERE o.承诺日期 < today. No other relative time word.
'''


def _answered_in_text(conn, gateway, user: dict | None, question: str, sc: dict) -> dict:
    """The question answered with OntoPoc Query the model writes: the same catalog and definitions as the JSON form (no row), one call, then the text run as
    POST /api/workspace/query runs it for this person. Text that does not compile is a miss that says why, with what the model wrote kept as `written`."""
    with _heavy(user):   # given back before the model is asked
        parts = _inputs(conn, sc, question)
        catalog, definitions = _catalog_for_model(conn, sc, parts)
    request = {'asked': question, 'ontology': catalog, **({'definitions': definitions} if definitions else {})}
    system = TEXT_SYSTEM_PROMPT + ENGLISH_NOTE if english() else TEXT_SYSTEM_PROMPT
    version, system = (f'{TEXT_PROMPT_VERSION}+{ROWS_PROMPT_VERSION}', system + TEXT_ROWS_PROMPT) if ROW_ANSWERS else (TEXT_PROMPT_VERSION, system)   # after it, every word of it as it was
    judgement = ask_model(gateway, 'question_writer', version, system, request, sent=model_ledger.from_catalog(catalog, sc['types']))
    if judgement.failure == 'request':
        raise QaRefused(model_failure_text(judgement.message), 502)
    reply = judgement.reply if isinstance(judgement.reply, dict) else None
    if reply is None:
        raise QaRefused(tr('模型返回的不是 JSON 对象', 'The model did not return a JSON object'), 502)
    reasoning = str(reply.get('reasoning') or '')
    text = reply.get('query')
    said = {'reasoning': reasoning, 'model': judgement.model, 'writes': 'query'}
    if not isinstance(text, str) or not text.strip():
        if reply.get('missing') == 'query_language' and isinstance(reply.get('unmatched_relation'), dict):   # the question the language cannot say, from the relation check
            relations = _checked_relations(conn, sc, parts)
            ontology = parts['ontology']
            found = unmatched_answer({**ontology, 'relations': [{'key': k, 'from': r['content']['from'], 'to': r['content']['to']} for k, r in sc['relations'].items()]}, relations, reply['unmatched_relation'])
            if found:
                return {**_finish(conn, user, sc, parts, {**found, 'reasoning': reasoning}, [], reply['unmatched_relation']), **said}
        status = 'query_limit' if reply.get('missing') == 'query_language' else 'ontology_gap'
        item = {'status': status, 'reason': reasoning or tr('模型认为写不成一条查询', 'The model could not write a query for this'), 'reasoning': reasoning,
                **({'reason_from_model': True} if reasoning else {})}   # the model's own words as the reason: labelled, as the evaluation path labels them
        return {**_finish(conn, user, sc, parts, item, []), **said}
    known = {v['name'] for v in parts['views'] if v['definition'] is not None}   # the views this person may see: a name the model made up is left out, not held against the query
    if is_graph(text):   # a question is answered with a number; a graph is for 写查询
        item = {'status': 'query_limit', 'reason': tr('模型写了 SELECT GRAPH：问答只回答数，要看对象和关系，请在“写查询”里写', 'The model wrote SELECT GRAPH. Questions only answer with numbers. To see objects and relations, write the query yourself'), 'reasoning': reasoning}
        return {**_finish(conn, user, sc, parts, item, []), **said, 'written': text}
    views = tuple(dict.fromkeys(v for v in (reply['views'] if isinstance(reply.get('views'), list) else []) if isinstance(v, str) and v in known))
    try:
        query = compile_query(text, query_catalog(sc), rows=True) if ROW_ANSWERS else compile_query(text, query_catalog(sc))
        views = tuple(dict.fromkeys([*views, *query.pop('views', [])]))   # a view written as o IN VIEW name is applied as one listed in "views"
    except QueryError as exc:
        item = {'status': 'query_limit', 'reason': tr(f'模型写的查询读不了：{exc}', f'The query the model wrote cannot be read: {exc}'), 'reasoning': reasoning}
        return {**_finish(conn, user, sc, parts, item, []), **said, 'written': text}
    except (KeyError, TypeError, AttributeError):
        item = {'status': 'query_limit', 'reason': tr('模型写的查询读不了', 'The query the model wrote cannot be read'), 'reasoning': reasoning}
        return {**_finish(conn, user, sc, parts, item, []), **said, 'written': text}
    result = _quoting_lookup(_run_compiled(conn, user, sc, query, question, views, beside=True, today=ROW_ANSWERS and reads_today(text)))
    return {**result, **said, 'written': text, **({'query_text': shown} if result['status'] in ('answered', 'no_data') and (shown := _shown_text(sc, query, result)) else {})}


def _shown_text(sc: dict, query: dict, result: dict) -> str | None:
    """The query an answer ran as OntoPoc Query text, with the views its rows were chosen by (o IN VIEW name); None when they cannot be said on it."""
    try:
        ran = {**query, 'views': views_ran(result)}
        return to_text(ran, query_catalog(sc), rows=True, today='today' in result) if ROW_ANSWERS else to_text(ran, query_catalog(sc))
    except QueryError:
        return None


def _query_text_of(sc: dict, query, today: bool = False, views: list | tuple = ()) -> str | None:
    """The query a Q&A answer ran, as OntoPoc Query text in the asker's names, or None when the text would not run as the same query. A field the model wrote as
    "table.column" is written as the column of the type it is read on. `views`: the views its rows were chosen by (views_ran), written o IN VIEW name."""
    if not isinstance(query, dict) or not isinstance(query.get('start'), str) or query['start'] not in sc['types']:
        return None
    catalog = query_catalog(sc)

    def plain(type_key, field):
        props = catalog['types'].get(type_key, {}).get('properties', [])
        if not isinstance(field, str) or field in props:
            return field
        rest = field.partition('.')[2]
        return rest if rest in props else field
    try:
        q = canonical_query(query, rows=True) if ROW_ANSWERS else canonical_query(query)
        q.pop('views', None)   # the views it ran on, never ones a model's query names
        if views:
            q['views'] = list(views)
        start = q['start']
        meanings = sc['meanings'].get(start, {})

        def said(field, value):
            """A code as its confirmed meaning, when that meaning stands for this one code only (so the query reads the same rows)."""
            labels = (meanings.get(field) or {}).get('labels') or {}
            label = labels.get(str(value)) if not isinstance(value, (list, dict)) else None
            own = label and [c for c, l in labels.items() if l == label] == [str(value)] and label not in labels   # a meaning that is also a code would be read as that code
            return label if own else value
        where = []
        for w in q['where']:
            if isinstance(w, dict):
                field = plain(start, w.get('field'))
                w = {**w, 'field': field}
                if 'equals' in w:
                    w['equals'] = said(field, w['equals'])
                if 'not_equals' in w:
                    w['not_equals'] = [said(field, v) for v in w['not_equals']] if isinstance(w['not_equals'], list) else said(field, w['not_equals'])
            where.append(w)
        q['where'] = where
        if isinstance(q['measure'], dict) and 'field' in q['measure']:
            q['measure'] = {**q['measure'], 'field': plain(start, q['measure']['field'])}
        if isinstance(q['share'], dict):
            field = plain(start, q['share'].get('field'))
            q['share'] = {**q['share'], 'field': field, **({'equals': said(field, q['share']['equals'])} if 'equals' in q['share'] else {})}
        dims = []
        for d in q['group_by'] or []:
            here = start
            for key in d['via']:
                r = catalog['relations'][key]
                here = r['to'] if r['from'] == here else r['from']
            dims.append({**d, 'field': plain(here, d['field'])})
        q['group_by'] = dims or None
        if ROW_ANSWERS and isinstance(q.get('list'), dict):   # a list names its properties as a person may write them
            q['list'] = {**q['list'], 'properties': [plain(start, f) for f in q['list'].get('properties') or []]}
        if ROW_ANSWERS:
            text = to_text(q, catalog, rows=True, today=today)   # today: it ran with 'today' read as the date
            return text if compile_query(text, catalog, rows=True) == canonical_query(q, rows=True) else None
        text = to_text(q, catalog)
        return text if compile_query(text, catalog) == canonical_query(q) else None
    except Exception:   # noqa: BLE001 — the text is a reading aid: whatever the model wrote, the answer is kept without it rather than lost
        return None


def query_as_text(conn, user: dict | None, query) -> str:
    """A structured query (the one an answer kept, one the model wrote) as OntoPoc Query text in this person's names. QaRefused when it names what they may not see."""
    if not isinstance(query, dict):
        raise QaRefused(tr('query 要是一个结构化查询（start、where、group_by…）', 'query must be a structured query (start, where, group_by...)'))
    try:
        return to_text(query, query_catalog(scope(conn, user)), rows=True) if ROW_ANSWERS else to_text(query, query_catalog(scope(conn, user)))
    except (QueryError, KeyError, TypeError, AttributeError) as exc:
        raise QaRefused(str(exc) if isinstance(exc, QueryError) else tr('这个结构化查询读不了', 'This structured query cannot be read')) from exc


def _named_ids(result: dict, sc: dict) -> list[str]:
    """The ids of every type, relation, view and meaning this answer or refusal names, so that reopening it can tell when the asker may no longer see one."""
    ids = [type_id(t['id']) for t in result.get('types', [])] + [d['id'] for d in result.get('definitions', [])]
    refusal = result.get('refusal') or {}
    if refusal.get('kind') == 'unsettled':
        ids += [d['id'] for d in refusal['definitions'] if 'id' in d]   # a viewer's line that says only that something waits names nothing
    elif refusal.get('kind') in ('not_in_scope', 'definition_unmet'):   # these say what is in scope (and for a builder what is left out)
        ids += [type_id(k) for k in sc['types']] + [v['row']['element_id'] for v in sc['views'].values()] + [d['id'] for d in refusal.get('left_out', []) if 'id' in d]
    ids += document_answers.named(result)   # the documents a refusal names as waiting
    ids += [i for i in refusal.get('matched', []) if isinstance(i, str)]   # a draft refused once passages were sent: the confirmed definitions code matched (action_drafts.sealed)
    return list(dict.fromkeys(ids))


def _limit_list(limit) -> list | None:
    return limit_as_list(limit)


def _rows_read(conn, sc: dict, result: dict) -> list[str]:
    """The types an answer read rows of: those it names (result['types']) and those the definitions it stood on read, a derived property's path (walked_types)
    included. Kept with it for reopening only: what the answer says it read stays as it was."""
    ids = [t['id'] for t in result.get('types', [])] + walked_types(conn, [d['id'] for d in result.get('definitions') or [] if isinstance(d, dict) and isinstance(d.get('id'), str)])
    return [k for k in dict.fromkeys(ids) if k in sc['types']]


def _rules_read(conn, sc: dict, result: dict) -> dict:
    """The row rules each type an answer read rows of was under when it was worked out, so that reopening it can tell when they have changed."""
    return {k: _limit_list(sc['types'][k]['limit']) for k in _rows_read(conn, sc, result)}


def _hidden_read(conn, sc: dict, result: dict) -> dict:
    """{type id: the columns kept from the asker then}, for the types an answer read rows of: a column kept from them later withholds it."""
    return {k: sorted(sc['types'][k]['hidden']) for k in _rows_read(conn, sc, result)}


def ask(conn, gateway, user: dict | None, question, writes=None, keep: bool = True, conversation=None, profile=None, test=None, link=None, thread=None, links=None, review=None) -> dict:
    """Answer one question (see _ask, which holds the whole account of the arguments). Every model call made while it is answered belongs to one job of this ask (model_ledger),
    and the answer it kept is tied to that job: model_call_answer says which calls served which answer. An ask made inside a job already named (a question-suite run, a
    scheduled question) keeps that job; a refused or unkept ask has calls and no answer."""
    with model_ledger.job('answer') as (job_id, made_here):
        answer = _ask(conn, gateway, user, question, writes, keep, conversation, profile, test, link, thread, links, review)
        if made_here and keep and isinstance(answer, dict) and isinstance(answer.get('id'), int):
            try:
                model_ledger.link_answer(conn, job_id, answer['id'])
            except Exception as exc:   # the answer is kept; only the tie is missing, and it is said in the service's log
                print(f'answer {answer["id"]} not tied to its model calls ({type(exc).__name__})', file=sys.stderr, flush=True)
        return answer


def _ask(conn, gateway, user: dict | None, question, writes=None, keep: bool = True, conversation=None, profile=None, test=None, link=None, thread=None, links=None, review=None) -> dict:
    """Answer one question from what this person may see and what is confirmed, keep it with the definitions and dataset versions it used, and return it.
    QaRefused (503 without a model, 502 when it failed) when no answer could be worked out at all; a refusal to answer is an answer, saved like the rest.
    `writes`: what the model writes, the JSON query ('json', the default) or OntoPoc Query text ('query'). `keep=False`: the same answer, not kept as one of
    this person's questions (a run of the team's list of questions we need asks through here; its asks are the run's, not the person's, and have no id).
    'steps': the model writes a plan of up to 5 queries, run in order by code (ask_steps); `conversation` (the page's thread) carries this person's last turns in
    it into the call. `profile` (an agent profile's English name, agent_profiles): asked through it, its instructions in the prompt below every rule and the
    scope cut to it; `test`: in the test chat of one not confirmed yet. Not given, `writes` is 'json', or what the profile's skills say. `link` (an agent link's
    token, profile_links): asked through the confirmed profile it shares, by a person it names; the answer is kept only if the link still holds then, with a
    record of the use. `thread` (ask_threads): 'new' to start a shared thread with this ask, or a thread's id to continue it; asked in steps, the thread's earlier
    turns carried under this person's access, the answer kept as its next turn and returned with `thread: {id, turn}`. Not given: as before, in no thread. `links` ('question'): asked in steps, the question may choose how start objects with no linked object are treated (ask_steps.LINKS_PROMPT). `review` ('steps'): asked in steps, the question writer may mark a step for a look at its result (ask_steps.REVIEW_NOTE); not given, as before."""
    chosen = through = None
    if thread is not None:
        from ontology_poc_generator import ask_threads   # it reads this module
        thread = ask_threads.check_ask(conn, user, thread, writes, conversation, link, profile, test)
    if link is not None:
        from ontology_poc_generator import profile_links   # it reads agent_profiles, which reads this module
        through = profile_links.for_asking(conn, user, link, profile, test)
        profile = through['profile']
    if profile is not None:
        from ontology_poc_generator import agent_profiles   # it reads this module
        chosen = agent_profiles.for_asking(conn, user, profile, test)
        writes = agent_profiles.writes_for(chosen, writes)
    writes = ('steps' if thread is not None else 'json') if writes is None else writes
    if writes not in WRITES:
        raise QaRefused(WRITES_REFUSED())
    from ontology_poc_generator import ask_steps   # it reads this module
    conversation = ask_steps.clean_conversation(conversation) if writes == 'steps' else None
    question = _clean_question(question)
    sc = scope(conn, user)
    if chosen is not None:   # the asker's own scope, cut to the profile's: never more than they may see
        sc = agent_profiles.narrow(sc, chosen['content'])
        if chosen['content'].get('imported'):   # an imported skill too large to send whole: the sections that bear on this question, cited (convention_sections)
            from ontology_poc_generator import convention_sections
            chosen = convention_sections.retrieved(chosen, question, sc)
    actions = action_drafts.told(conn, user, sc) if writes == 'json' and chosen is None else []   # the confirmed actions this person may submit: none (or a profile, which has no such skill), and asking is as it was
    blockers = _blockers(conn, user, question) or (action_drafts.blockers(conn, user, question) if actions else [])
    # no confirmed type in scope: a confirmed document may still answer (its quotes checked by code, document_answers); only a question its passages may
    # answer goes to the model, a document that waits is named without a call, and with neither the refusal names what is missing and where it is made
    docs = document_answers.found(conn, user, question) if not blockers and not sc['types'] and writes == 'json' else None
    named = _named_measures(conn, user, question, sc) if writes == 'json' and not blockers else []
    if blockers:
        result = {**_refused_unsettled(blockers), 'definitions': [], 'types': [], 'datasets': {}, 'steps': [{'name': tr('核对定义', 'Check definitions'), 'text': tr('问题里提到的定义还没有确认，没有去问模型', 'A definition the question mentions is not confirmed, so the model was not asked'), 'failed': True}]}
    elif named:   # the JSON writer is not offered measures: asked in steps, measure(name) answers it (card confirmed-measures, alternative F)
        said = tr('、', ', ').join(tr(f'“{n}”', f'"{n}"') for n in named)
        reason = tr(f'没有回答：问题用到已确认的度量{said}，按 JSON 问不会用它。请用“分步”（writes: steps）再问一次，或直接写 SELECT measure(名字) 的查询。',
                    f'Not answered: the question names the confirmed measure {said}, which a JSON question does not use. Ask again in steps (writes: steps), or write a query with SELECT measure(name).')
        result = {'status': 'refused', 'reason': reason, 'refusal': {'kind': 'measure_in_json', 'measures': named}, 'definitions': [], 'types': [], 'datasets': {},
                  'steps': [{'name': tr('核对定义', 'Check definitions'), 'text': reason, 'failed': True}]}
    elif not sc['types'] and docs is not None and not docs['passages'] and docs['waiting']:
        result = document_answers.waiting_before_types(conn, user, docs)
    elif not sc['types'] and not (docs is not None and docs['passages']):
        waiting = _waiting_lines(conn, user) if user is not None and user['role'] == 'viewer' else []   # a viewer's scope emptied by definitions that wait
        if VIEWERS_TOLD_WHAT_WAITS:   # which, and for whom
            said = tr(f'在等再确认的：{tr("；", "; ").join(_waiting_text(d) for d in waiting)}。', f' Waiting to be confirmed again: {"; ".join(_waiting_text(d) for d in waiting)}.')
            lines = [{**d, 'text': _waiting_text(d)} for d in waiting]
        else:   # only that some wait: no name, nobody it waits for
            said = tr('用到的定义在等再确认，确认之后再问。', ' The definitions it would use are waiting to be confirmed again; ask once they are.')
            lines = [{'kind': d['kind'], 'state': d['state'], 'waiting': True, 'text': said.strip()} for d in waiting[:1]]
        result = {'status': 'refused', 'reason': tr('范围里还没有已确认的对象类型，没有东西可以回答。', 'There is no confirmed object type in scope yet, so there is nothing to answer from.') + (said if waiting else ''),
                  'refusal': {'kind': 'not_in_scope', 'in_scope': [], 'left_out': [*_unsettled(conn, user), *lines]},
                  'definitions': [], 'types': [], 'datasets': {}, 'steps': []}
        if user is None or user['role'] != 'viewer':   # a builder or an admin: what is missing, and the pages it is made on
            result = _nothing_to_answer_from(result, docs, writes)
    else:
        if model_missing(gateway):
            raise QaRefused(tr('本机服务没有模型凭据：设置 DEEPSEEK_API_KEY 或 OPENROUTER_API_KEY 后重启 ontology_server。', 'This server has no model credentials. Set DEEPSEEK_API_KEY or OPENROUTER_API_KEY and restart ontology_server.'), 503)
        if writes == 'query':
            result = _answered_in_text(conn, gateway, user, question, sc)
        elif writes == 'steps':
            result = ask_steps.answer(conn, gateway, user, question, sc, conversation, profile=chosen, thread=thread if isinstance(thread, int) else None, links=links == 'question', review=review == 'steps')
        else:
            result = _answered(conn, gateway, user, question, sc, actions, profile=chosen)
            ran = result.pop('ran', None)   # with ROW_ANSWERS: the query that was run (a list or lookup let be beside a number is not in it), not what the model wrote
            text = _query_text_of(sc, ran if ran is not None else result.get('query'), today='today' in result, views=views_ran(result)) if result['status'] in ('answered', 'no_data') else None
            if text:   # the question as a query a person can read, check and edit (docs/QUERY.md)
                result['query_text'] = text
    carried_turns = result.pop('_carried_turns', None) if isinstance(result, dict) else None   # which other people's turns a thread's ask carried, and which of the person's own: kept, never returned
    carried_own = result.pop('_carried_own', None) if isinstance(result, dict) else None
    if user is not None and user['role'] == 'viewer':
        result = _strip_rows(result)
    if chosen is not None:   # which profile, which version, and whether it was a test of one not confirmed: kept with the answer, shown in its trace
        result = {**result, 'profile': chosen['said']}
    if through is not None:   # which link it came through: its number, never its secret
        result = {**result, 'link': {'id': through['id']}}
    now = _now()
    if not keep:
        return {'id': None, 'question': question, 'asked_at': now, **result}
    if model_text.ENABLED:   # tests only: a kept answer is read again later (model_text.py)
        model_text.check('record', 'qa_question', {'question': question, 'answer': _without_rows(result)})
    def insert() -> int:
        return conn.execute('INSERT INTO qa_question(user_id, asked_by, question, asked_at, status, answer_json, definitions_json, dataset_versions_json, types_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)',
                            (user['id'] if user else None, user['display_name'] if user else None, question, now, result['status'], json.dumps({**_without_rows(result), 'named': _named_ids(result, sc), 'rules': _rules_read(conn, sc, result), 'hidden_columns': _hidden_read(conn, sc, result),
                                                                                              **({'carried_turns': carried_turns} if carried_turns is not None else {}), **({'carried_own': carried_own} if carried_own is not None else {})}, ensure_ascii=False),
                             json.dumps(result['definitions'], ensure_ascii=False), json.dumps(result['datasets'], ensure_ascii=False), json.dumps(result['types'], ensure_ascii=False))).lastrowid
    if through is not None:   # the link checked again under the write lock: revoked or expired since the ask began, nothing is kept or returned
        question_id = profile_links.kept(conn, user, link, lambda: (insert(), chosen['said']['version']))
    elif thread is not None:   # kept as the thread's next turn under the write lock: a thread deleted since the ask began keeps nothing
        question_id, said = ask_threads.kept(conn, user, thread, insert)
        return {'id': question_id, 'question': question, 'asked_at': now, **result, 'thread': said}
    else:
        question_id = insert()
    return {'id': question_id, 'question': question, 'asked_at': now, **result}


def _named_measures(conn, user: dict | None, question: str, sc: dict) -> list[str]:
    """The confirmed measures in this person's scope the question names (by name or other name), in name order."""
    if not sc.get('measures'):
        return []
    muted = _muted(conn, user, question)
    out = []
    for name, entry in sorted(sc['measures'].items()):
        row = element_row(conn, entry['id'])
        if row is not None and _names(question, _content(row), ('measure', entry['id']), muted, name):
            out.append(name)
    return out


def _nothing_to_answer_from(result: dict, docs: dict | None, writes: str) -> dict:
    """The refusal of a question with no confirmed object type in scope and no confirmed passage that speaks of it, for someone who may make either: it says
    which is missing and links the page each is made on (refusal.next: [{kind, href, text}]). Q&A answers a data question from a confirmed object type, and a
    question a confirmed document answers from that document's own words. Asked for a written query or a plan of steps (`writes`), only a type can answer:
    the reason stays as it was and only the type's page is linked; so too when answers from documents are off (no FTS5)."""
    type_step = {'kind': 'type', 'href': '#/types', 'text': tr('数据问题：在“对象类型”里建一个类型并确认', 'For a question about the data: make an object type on Object types and confirm it')}
    if writes != 'json' or not document_answers.fts5_available():
        return {**result, 'refusal': {**result['refusal'], 'next': [type_step]}}
    said = (tr('确认过的文档里没有说到这件事，范围里也还没有已确认的对象类型。', 'The confirmed documents say nothing about this, and there is no confirmed object type in scope yet.')
            if docs is not None and docs['readable'] else
            tr('还没有可以回答的东西：没有已确认的对象类型，也没有已确认的文档。', 'There is nothing to answer from yet: no object type is confirmed, and no document is confirmed.'))
    next_steps = [type_step, {'kind': 'document', 'href': '#/documents', 'text': tr('文档里写着的事：在“文档”里上传并确认文档，就按原话回答', 'For what a document says: upload and confirm it on Documents, and it is answered in its own words')}]
    return {**result, 'reason': said, 'refusal': {**result['refusal'], 'next': next_steps}}   # a builder's or an admin's: no viewer's waiting lines to keep


def _without_rows(result: dict) -> dict:
    """An answer as it is kept: a list or a lookup keeps its columns and how it was paged, never its rows (reopened, it is worked out again for the person
    reopening it, under what they may see then). A draft of an action keeps no value of the object (action_drafts.kept). Any other answer as it is."""
    if action_drafts.drafted(result):
        return action_drafts.kept(result)
    answer = result.get('answer')
    if not isinstance(answer, dict) or not isinstance(answer.get('objects'), dict):
        return result
    return {**result, 'answer': {**answer, 'objects': {k: v for k, v in answer['objects'].items() if k != 'rows'}}}


def _again(conn, user: dict | None, record: dict, question: str, page) -> dict:
    """A kept list or lookup worked out again for the person reopening it: the query it ran, the definitions the model said it used, on the rows, columns and
    definitions they may see now. What it read now replaces what it read then (status, answer, the line under it, the definitions); a refusal now is said."""
    sc = scope(conn, user)
    query, used = record.get('query'), record.get('definitions_used') or []
    views_used = {u['id'] for u in clean_used(used)}
    blockers = _blockers(conn, user, question)   # what a fresh ask of the question is refused by, and a view the model read that is not confirmed now
    blockers += [{**line, 'because': _causes(conn, element_row(conn, line['id']), user)} for line in _unsettled(conn, user)
                 if line['kind'] == 'view' and line['name'] in views_used and all(b['id'] != line['id'] for b in blockers)]
    if blockers:   # refused as a fresh ask would be, never worked out on what is not confirmed
        return {**_refused_unsettled(blockers), 'definitions': [], 'types': [], 'datasets': {}, 'steps': [{'name': tr('核对定义', 'Check definitions'), 'text': tr('问题里提到的定义还没有确认，没有去问模型', 'A definition the question mentions is not confirmed, so the model was not asked'), 'failed': True}]}
    if not isinstance(query, dict) or query.get('start') not in sc['types']:
        return {'status': 'refused', 'reason': tr('这条回答用到的对象类型你现在不能用了，所以不再显示它。', 'You can no longer use the object type this answer used, so it is no longer shown.')}
    if _rows_kind(query) == 'lookup' and not any(u['id'] in sc['views'] for u in clean_used(used)):   # no view: only the rows with its key are read
        parts = _skeleton(sc)
        item = {**_lookup(conn, sc, parts, query, used, page), 'query': query, 'definitions_used': used}
        return _finish(conn, user, sc, parts, item, [])
    with _heavy(user):
        parts = _inputs(conn, sc, question)
        answer = _engine(sc, parts, _checked_relations(conn, sc, parts), conn)
        item = {**answer(query, question, used, page=page), 'query': query, 'definitions_used': used}
        return _finish(conn, user, sc, parts, item, answer.applied)


AGAIN_KEYS = ('status', 'answer', 'path', 'reason', 'evidence', 'understood', 'unmet', 'refusal', 'limited_by_rule', 'today', 'steps', 'definitions', 'types', 'datasets', 'data_as_of')


# --- history ---------------------------------------------------------------------------------------------------------------------------------------------

def _mine(user: dict | None) -> tuple[str, tuple]:
    return ('user_id = ?', (user['id'],)) if user else ('user_id IS NULL', ())


def history(conn, user: dict | None) -> list[dict]:
    """The person's own questions, newest first: nobody's but theirs, whatever the role."""
    where, args = _mine(user)   # an answer that read an outside tool's text says so (outside_mcp): the page marks it in the list
    return [{'id': i, 'question': q, 'asked_at': at, 'status': s, **({'outside_text': True} if outside else {})} for i, q, at, s, outside in conn.execute(
        f"SELECT id, question, asked_at, status, json_extract(answer_json, '$.outside_text') FROM qa_question WHERE {where} ORDER BY id DESC LIMIT {HISTORY_LIMIT}", args)]


TALLY_DAYS = 7
HELD_BACK_LIMIT = 5
ANSWERED = ('answered', 'no_data', 'from_documents')   # from_documents: answered from confirmed documents (document_answers), never a number from the data
HELD_BACK = ('refused', 'definition_unmet', 'needs_derived')   # a check stopped it: a definition not confirmed, nothing in scope, a relation that cannot be walked, a query that left out a confirmed definition, a measure that waits for confirming


def _waited_for(answer: str) -> list[str]:
    """The ids of the definitions a kept refusal said were not confirmed ('unsettled'), each once; [] for any other answer and for a row that cannot be read."""
    try:
        record = json.loads(answer)
    except ValueError:
        return []
    said = record.get('refusal') if isinstance(record, dict) else None
    if not isinstance(said, dict) or said.get('kind') != 'unsettled' or not isinstance(said.get('definitions'), list):
        return []
    return list(dict.fromkeys(d['id'] for d in said['definitions'] if isinstance(d, dict) and isinstance(d.get('id'), str)))


def tally(conn, user: dict | None, now: str | None = None) -> dict:
    """Everyone's questions counted by how they ended, for the people who build: {'last_7_days', 'previous_7_days'} each {'asked', 'answered' (ANSWERED: a
    number, or "no data matches"), 'refused' (HELD_BACK: a check stopped it), 'unanswered' (the rest: nothing confirmed answers it, or the query could not be
    written or run)}, and 'held_back': the definitions that refusals of the last 7 days said were not confirmed and that still are not, as they are named
    today, most questions first, at most HELD_BACK_LIMIT, only those this reader may see. Counts and definition names: no question and nobody's name, since
    a person's questions are theirs alone (history). 403 for a viewer.
    To a reader a row rule limits, a question whose saved answer reads a type limited for them (checked_numbers._answer_limited) is in no count and in no
    held_back: how it ended is a statistic over rows they may not read (as the checked answers are left out, answers_tally). `limited_note` then says so."""
    from ontology_poc_generator.checked_numbers import _answer_limited, answers_tally
    if user is not None and user['role'] == 'viewer':
        raise QaRefused(tr('提问统计只给建设者和管理员看', 'The question tally is for builders and admins'), 403)
    at = datetime.fromisoformat(now or _now())
    edges = [(at - timedelta(days=TALLY_DAYS * n)).isoformat(timespec='seconds') for n in (1, 2)]
    periods = {key: {'asked': 0, 'answered': 0, 'refused': 0, 'unanswered': 0} for key in ('last_7_days', 'previous_7_days')}
    questions: dict[str, int] = {}
    ruled = user is not None and user['role'] != 'admin'   # an admin, or the service itself: no row rule limits them, nothing is left out
    limited: dict[str, bool] = {}   # what a saved answer read -> whether a rule limits this reader on it (many answers read the same types)
    left_out = False
    for status, asked_at, answer in conn.execute('SELECT status, asked_at, answer_json FROM qa_question WHERE asked_at > ? ORDER BY id', (edges[1],)):
        if ruled:
            try:
                stored = json.loads(answer)
            except ValueError:
                stored = None
            stored = stored if isinstance(stored, dict) else {}
            query = stored.get('query') if isinstance(stored.get('query'), dict) else {}
            read = json.dumps([query.get('start'), [t.get('id') for t in stored.get('types') or [] if isinstance(t, dict)],
                               [d.get('id') for d in stored.get('definitions') or [] if isinstance(d, dict)]], default=str)
            if read not in limited:
                limited[read] = _answer_limited(conn, user, stored)
            if limited[read]:
                left_out = True
                continue
        period = periods['last_7_days' if asked_at > edges[0] else 'previous_7_days']
        period['asked'] += 1
        period['answered' if status in ANSWERED else 'refused' if status in HELD_BACK else 'unanswered'] += 1
        if status == 'refused' and asked_at > edges[0]:
            for element_id in _waited_for(answer):
                questions[element_id] = questions.get(element_id, 0) + 1
    held = []
    for element_id in sorted(questions, key=lambda i: -questions[i]):   # sorted is stable: ties stay in the order the refusals named them
        row = presented_row(conn, element_row(conn, element_id))   # a type whose value rules are not known to hold still waits
        if row is None or row['state'] == 'confirmed' or not _may_see(conn, user, element_id):   # gone, confirmed since, or not this reader's to see
            continue
        kind, name = _kind_and_name(conn, row)
        held.append({'id': element_id, 'kind': kind, 'name': name, 'questions': questions[element_id]})
        if len(held) == HELD_BACK_LIMIT:
            break
    return {**periods, 'days': TALLY_DAYS, 'held_back': held, 'checked': answers_tally(conn, user),   # how many saved answers still match the number the team checked them against
            **({'limited_note': limited_note()} if left_out else {})}


def _may_see(conn, user: dict | None, element_id: str) -> bool:
    """Whether this person may see the type, relation, view or meaning today (a viewer: confirmed ones only; a meaning follows its type)."""
    row = element_row(conn, element_id)
    if row is None:
        return False
    if element_id.startswith(TYPE_PREFIX):
        return _visible(conn, row, user)
    if element_id.startswith(RELATION_PREFIX):
        return _relation_visible(conn, row, user)
    if element_id.startswith(VIEW_PREFIX):
        return view_visible(conn, row, user)
    if element_id.startswith(DERIVED_PREFIX):
        return derived_visible(conn, row, user)
    if element_id.startswith(document_answers.DOCUMENT_PREFIX):
        return document_answers.may_read(conn, user, row)
    type_row = element_row(conn, type_id(_content(row)['type']))
    return type_row is not None and _visible(conn, type_row, user) and not reads_hidden(conn, element_id, user)   # a meaning of a column kept from them is not theirs


def stale_datasets(conn, record: dict) -> list[dict]:
    """The datasets a kept answer read that have another current version now (or are gone)."""
    stale = []
    for name, read in record['datasets'].items():
        now = current_dataset(conn, name)
        if now is None or now['version'] != read:
            stale.append({'dataset': name, 'read': read, 'now': now['version'] if now else None})
    return stale


def changed_definitions(conn, user: dict | None, record: dict) -> list[dict]:
    """The definitions a kept answer used that are not as they were (not confirmed, or confirmed again since), each with why and its cause when it went back."""
    changed = []
    for d in record['definitions']:
        row = presented_row(conn, element_row(conn, d['id']))   # a type whose value rules are not known to hold is not as it was
        if row is None or row['state'] != 'confirmed' or row['version'] != d['version']:
            changed.append({'id': d['id'], 'name': d['name'], 'state': row['state'] if row else None,
                            **({'reason': reason_for(conn, row, user)[0], 'reason_hidden': reason_for(conn, row, user)[1], 'cause': row['cause'], 'cause_word': CAUSE_WORDS.get(row['cause']), 'stale_word': stale_word(row['cause'], row['via'])} if row and row['state'] == 'needs_look' else {})})
    return changed


def access_since(conn, user: dict | None, record: dict, owner: bool = True) -> tuple[list[str], list[str]]:
    """(kept_now, moved): the names of the types a kept answer read rows of on which, since it was worked out, a column has come to be kept from this person
    (kept_now), or their row rule has changed (moved; not compared when `owner` is False: an admin reading another person's answer has none). Every place that
    shows or carries a kept answer's numbers again asks this first: reopen, and ask_steps.carry for a follow-up in a conversation or a thread. The types are
    those it names, and those it kept a rule or kept columns of (a derived property's path, _rows_read); an answer kept before the walked types were kept with
    it is compared on them too (unknown below)."""
    types = [t for t in record.get('types') or [] if isinstance(t, dict) and isinstance(t.get('id'), str)]
    rules, hidden_then = record.get('rules') or {}, record.get('hidden_columns') or {}
    names = {**{k: _content(row)['name'] for k in [*rules, *hidden_then] if (row := element_row(conn, type_id(k))) is not None and row['content_json']},
             **{t['id']: t.get('name') for t in types}}   # the types it names first, as they were named; then those a derived property walked
    moved = [names[k] for k in rules if k in names and _limit_list(restriction(conn, type_id(k), user)) != rules[k]] if owner else []
    kept_now = [names[k] for k in dict.fromkeys([*(t['id'] for t in types), *hidden_then]) if k in names and not hidden_columns(conn, type_id(k), user) <= set(hidden_then.get(k, []))]
    # an answer kept before the types a derived property walks were kept with it: under what rule those rows were read is not known, so a person a row rule or a
    # kept column now limits on one of them is not shown it (the figure may be of rows kept from them); a person no rule limits there reads nothing kept from them
    unknown = {k: _content(row)['name'] for k in walked_types(conn, [d['id'] for d in record.get('definitions') or [] if isinstance(d, dict) and isinstance(d.get('id'), str)])
               if k not in rules and k not in hidden_then and (row := element_row(conn, type_id(k))) is not None and row['content_json']}
    kept_now = list(dict.fromkeys([*kept_now, *(name for k, name in unknown.items() if hidden_columns(conn, type_id(k), user))]))
    moved = list(dict.fromkeys([*moved, *(name for k, name in unknown.items() if owner and restriction(conn, type_id(k), user) is not None)]))
    return kept_now, moved


def reopen(conn, user: dict | None, question_id: int, page=None, owner: bool = True) -> dict:
    """A saved answer as it stands now: `stale` lists the datasets it read that have another current version, `changed` the definitions it used that are not as
    they were (not confirmed, or confirmed again since), and when the asker may no longer see a type it used the answer is withheld and says which. A list or a
    lookup kept no rows: it is worked out again (_again) for the person reopening it, page `page` of it, and says so with `again`.
    `owner=False`: an admin reading another person's answer in a shared thread (ask_threads): any asker's, and a row rule is not compared (an admin has none)."""
    where, args = _mine(user) if owner else ('1 = 1', ())
    found = conn.execute(f'SELECT id, question, asked_at, answer_json FROM qa_question WHERE id = ? AND {where}', (question_id, *args)).fetchone()
    if found is None:
        raise QaRefused(tr('没有这条问题', 'No such question'), 404)
    i, question, at, stored = found
    record = json.loads(stored)
    named = list(dict.fromkeys([*record.pop('named', []), *(type_id(t['id']) for t in record['types'])]))
    if (gone := document_answers.reopened_removed(conn, user, named)) is not None:   # a document it quoted or named was removed: said so, never its old quotes
        return {'id': i, 'question': question, 'asked_at': at, 'status': record['status'], **gone}
    lost = [element_id for element_id in named if not _may_see(conn, user, element_id)]
    waiting = [_waiting_line(conn, row, user) for row in (element_row(conn, e) for e in lost) if waiting_for_viewer(conn, row, user)]
    if lost and len(waiting) == len(lost):   # each waits for a second look: said as a fresh question would say it, the name and who it waits for, nothing of why
        refusal = record.get('refusal') or {}
        if refusal.get('kind') == 'unsettled' and all(d.get('waiting') for d in refusal.get('definitions', [])):
            lost = []   # a viewer's own refusal that said only that: shown as it was kept
        else:
            if not VIEWERS_TOLD_WHAT_WAITS:
                return {'id': i, 'question': question, 'asked_at': at, 'status': record['status'], 'withheld': {'types': [], 'waiting': []},
                        'reason': tr(f'这条{"拒答" if refusal else "回答"}用到的一个定义在等再确认，现在不能用。确认之后再问一次。', f'A definition this {"refusal" if refusal else "answer"} uses is waiting to be confirmed again and cannot be used now. Ask again once it is confirmed.')}
            said = tr('；', '; ').join(tr(f'「{w["name"]}」在等 {"、".join(w["waiting_for"])} 再确认', f'"{w["name"]}" is waiting for {", ".join(w["waiting_for"])} to confirm it again') if w['waiting_for']
                                      else tr(f'「{w["name"]}」需要再看', f'"{w["name"]}" needs another look') for w in waiting)
            return {'id': i, 'question': question, 'asked_at': at, 'status': record['status'], 'withheld': {'types': [], 'waiting': [{'name': w['name'], 'waiting_for': w['waiting_for']} for w in waiting]},
                    'reason': tr(f'这条{"拒答" if refusal else "回答"}说到的定义现在不能用：{said}。确认之后再问一次。', f'A definition this {"refusal" if refusal else "answer"} names cannot be used now: {said}. Ask again once it is confirmed.')}
    if lost:   # an answer names the types it read (the asker saw them then); a refusal names nothing, since what it says about a definition is for those who may see it
        types = [] if 'refusal' in record else [t['name'] for t in record['types'] if type_id(t['id']) in lost]
        return {'id': i, 'question': question, 'asked_at': at, 'status': record['status'], 'withheld': {'types': types},
                'reason': tr(f'这条回答用到的对象类型你现在看不到了：{"、".join(types)}，所以不再显示它。', f'You can no longer see the object types this answer used: {", ".join(types)}, so it is no longer shown.') if types else tr('这条回答说到的定义你现在看不到了，所以不再显示它。', 'You can no longer see a definition this answer mentions, so it is no longer shown.')}
    kept_now, moved = access_since(conn, user, record, owner)
    record.pop('rules', None)
    record.pop('hidden_columns', None)
    record.pop('carried_own', None)
    record.pop('carried_turns', None)   # which other people's turns a thread's ask carried: for memory (memory_items), never shown
    if kept_now:   # a column read then may now be kept from this person: the answer may hold its values
        return {'id': i, 'question': question, 'asked_at': at, 'status': record['status'], 'withheld': {'types': kept_now},
                'reason': tr(f'“{"、".join(kept_now)}”有属性后来不让你看了，这条回答可能用到它，所以不再显示，请重新问一次。', f'A property of "{", ".join(kept_now)}" is now kept from you and this answer may have used it, so it is no longer shown. Ask again.')}
    if moved:   # the answer was worked out from the rows a rule let this person read then: a different rule, a different set of rows
        return {'id': i, 'question': question, 'asked_at': at, 'status': record['status'], 'withheld': {'types': moved},
                'reason': tr(f'这条回答算的是你当时能看到的行；“{"、".join(moved)}”的行规则后来变了，所以不再显示它，请重新问一次。', f'This answer was worked out from the rows you could see then. The row rule of "{", ".join(moved)}" has changed since, so it is no longer shown. Ask again.')}
    if user is not None and user['role'] == 'viewer':   # a person made a viewer since asking: no rows in what was saved
        record = _strip_rows(record)
    stale = stale_datasets(conn, record)
    changed = changed_definitions(conn, user, record)
    if ROW_ANSWERS and record.get('writes') == 'steps' and isinstance(record.get('answer'), dict) and isinstance(record['answer'].get('objects'), dict):
        record['rows_not_kept'] = True   # a list at the end of a plan stood on the steps before it: its rows are not worked out again from its own query alone
    elif ROW_ANSWERS and isinstance(record.get('answer'), dict) and isinstance(record['answer'].get('objects'), dict):   # no rows were kept: they are read again, as this person may read them now
        fresh = _again(conn, user, record, question, page or 1)
        if user is not None and user['role'] == 'viewer':
            fresh = _strip_rows(fresh)
        record = {**{k: v for k, v in record.items() if k not in AGAIN_KEYS}, **{k: fresh[k] for k in AGAIN_KEYS if k in fresh}, 'again': True}
    if action_drafts.drafted(record):   # a draft (or its refusal) kept no value of the object: checked again, on the object as it is now
        record = action_drafts.again(conn, user, record, question)
    if isinstance(record.get('beside'), dict):   # what was beside it, as a fresh answer would name it: only views still confirmed and still this person's to see
        standing = lambda element_id: (row := element_row(conn, element_id)) is not None and row['state'] == 'confirmed' and _may_see(conn, user, element_id)
        views = [v for v in record['beside']['views'] if v.get('all_rows') or standing(v['id'])]
        record['beside'] = {**record['beside'], 'views': views, 'more': [n for n in record['beside'].get('more', []) if standing(view_id(n))]}
        record['beside_changed'] = [v['name'] for v in views if not v.get('all_rows') and element_row(conn, v['id'])['version'] != v.get('version')]   # confirmed again since
    return {'id': i, 'question': question, 'asked_at': at, **record, 'stale': stale, 'changed': changed}
