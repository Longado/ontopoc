"""The ontology drawn: the relation graph (types as nodes, relations as edges) and the lineage graph (dataset -> type -> relation, view, action -> saved answer),
and what the type page says about what uses it. Everything is read from what already exists (element_state, element_dep, the confirmations, the saved answers);
nothing is stored here.

Who sees what is decided by the functions the other pages use: a type is a node only for a person who may see it (object_types._visible), a relation an edge only
when both its types are visible, a view and an action follow their type, a saved answer is its asker's. A person a row rule limits reads counts of their own rows
(visible_rows, check_relation with user), never of the whole data, and the words of a stale cause, which may quote whole-data counts and keys, are not sent to them.

A node that needs another look says why in one of four causes (数据变了, 定义改了, 上一步过时, 更上游过时). The two first are a node's own: the reason the store
wrote when the data or the definition moved. The two last mean its own data and definition are as they were and what it reads is not: the cause then
carries the words of the node at the root of the chain and says how far away it is. The reasons are sentences (object_types._flag, _flag_readers); `_own_cause`
reads them in one place.
"""
from __future__ import annotations

from ontology_poc_generator.lang import TrMap, tr
import json

from ontology_poc_generator import type_groups
from ontology_poc_generator.derived_properties import derived_visible
from ontology_poc_generator.object_actions import action_visible
from ontology_poc_generator.object_relations import _relation_visible, cardinality_false, check_relation, name_from
from ontology_poc_generator.object_types import (
    ACTION_PREFIX, DERIVED_PREFIX, ENUM_PREFIX, RELATION_PREFIX, TYPE_PREFIX, VIEW_PREFIX, TypeRefused, _content, _label, _type_row, _types_read, _visible, element_row, hidden_type_count, type_id)
from ontology_poc_generator.object_views import view_visible
from ontology_poc_generator import reader_rows
from ontology_poc_generator.row_rules import restriction
from ontology_poc_generator.type_access import dataset_hidden, hidden_columns, reads_hidden
from ontology_poc_generator.workspace_pipelines import pipeline_id, pipeline_visible
from ontology_poc_generator.workspace_questions import _mine, reopen
from ontology_poc_generator.workspace_store import current_dataset

CAUSE_LABEL = TrMap({'data': ('数据变了', 'Data changed'), 'definition': ('定义改了', 'Definition changed'), 'upstream': ('上一步过时', 'Upstream'), 'far_upstream': ('更上游过时', 'Far upstream')})
ANSWER_NODES = 15   # the latest saved answers of the person, drawn in the lineage
ANSWER_LOOK = 100   # and how many of the newest are looked at to find them: reopening one reads the answer and every dataset it used
def hidden_words() -> str:
    return tr('原因里有全部数据的统计，你受行规则限制，看不到', 'The reason has statistics over all the data, which a row rule keeps you from seeing')
NEAR = lambda: {'views': [], 'actions': [], 'relations': [], 'derived': []}   # what is about one type, by kind
CARDINALITY_NAME = TrMap({'many_to_one': ('多对一', 'many to one'), 'one_to_many': ('一对多', 'one to many'), 'one_to_one': ('一对一', 'one to one'),
                          'many_to_many': ('多对多', 'many to many')})


# --- why something needs another look ------------------------------------------------------------------------------------------------------------

def _own_cause(reason: str | None, stored: str | None = None) -> str:
    """'definition' for a reason that says a definition changed (it ends 要重新确认), 'cascade' for one that only says what it reads needs a look
    (it begins 它用的 and says 需要再看), else 'data': a new version of a dataset moved what a check found. `stored` is the cause the store wrote with the flag: a reason
    the words do not place (the edit of the pipeline a type's data comes from) is a definition change when the store says so."""
    reason = reason or ''
    if reason.endswith(('要重新确认', 'confirming again')):
        return 'definition'
    if (reason.startswith('它用的') and '需要再看' in reason) or (reason.startswith('It uses ') and 'needs review' in reason):
        return 'cascade'
    return 'definition' if stored == 'definition' else 'data'


def _chain(conn, element_id: str, path: tuple = ()) -> dict | None:
    """For an element in needs_look: {depth, own, root, text}: `own` the root's cause (data / definition; None when the chain is cut), `root` the element id at its
    end, `text` the root's reason, `depth` the steps from the element to it (0: the element itself)."""
    row = element_row(conn, element_id)
    if row is None or row['state'] != 'needs_look':
        return None
    own = _own_cause(row['reason'], row.get('cause'))
    if own != 'cascade':
        return {'depth': 0, 'own': own, 'root': element_id, 'text': row['reason']}
    parents = [p for (p,) in conn.execute('SELECT depends_on FROM element_dep WHERE element_id = ?', (element_id,)) if p not in path and p != element_id]
    found = [c for c in (_chain(conn, p, (*path, element_id)) for p in parents) if c]
    if not found:   # what it read has been put right since, and it has not been looked at again
        return {'depth': 1, 'own': None, 'root': element_id, 'text': row['reason']}
    best = min(found, key=lambda c: c['depth'])
    if best['own'] and best['depth'] == 0 and element_id.startswith(TYPE_PREFIX) and best['root'].startswith(f'{ENUM_PREFIX}{element_id[len(TYPE_PREFIX):]}:'):
        return {**best, 'at': element_id}   # the meanings of its own columns are the type's own input: the data or definition moved under it, it is not one step behind a parent
    return {**best, 'depth': best['depth'] + 1, 'at': element_id}


def _cause(conn, chain: dict | None, hide: bool, root_kept: bool = False) -> dict | None:
    if chain is None:
        return None
    kind = chain['own'] if chain['depth'] == 0 else 'upstream' if chain['depth'] == 1 else 'far_upstream'
    root_row = element_row(conn, chain['root'])
    root = _label(conn, chain['root']) if root_row and not root_kept and chain.get('at', chain['root']) != chain['root'] else None   # a root that reads a column kept from them is not named
    return {'cause': kind, 'label': CAUSE_LABEL[kind], 'root_cause': chain['own'], 'root': root, 'short': None if hide else _short(conn, kind, root_row),
            'text': None if hide else chain['text'], **({'text_hidden': hidden_words()} if hide else {})}


def _short(conn, kind: str, root_row: dict | None) -> str | None:
    """What moved, in a few words for the node itself: for a data cause on a set of meanings, '订单 第 2 版 状态码 取值变了'."""
    if kind != 'data' or root_row is None or not root_row['element_id'].startswith(ENUM_PREFIX):
        return None
    content = _content(root_row)
    dataset = current_dataset(conn, content['dataset'])
    return tr(f'{content["dataset"]} 第 {dataset["version"]} 版 {content["column"]} 取值变了', f'{content["dataset"]} version {dataset["version"]}: values of {content["column"]} changed') if dataset else None


def _limited(conn, row: dict | None, user: dict | None) -> bool:
    """Whether a row rule limits this person on any type the element is about. Unlike object_types.limited_on this holds for actions too: an action's own definition
    quotes no counts, but the cause on it is the words of the element at the root of the chain, which do."""
    return row is not None and any(restriction(conn, t, user) is not None or hidden_columns(conn, t, user) for t in _types_read(row, conn))   # a column kept from them: not all of it either


def stale_cause(conn, row: dict, user: dict | None) -> dict | None:
    """The cause of an element that needs another look, or None when it does not. The words are held back when the person is limited on this element or on the one
    at the root of the chain, whose reason they are."""
    chain = _chain(conn, row['element_id'])
    root_kept = chain is not None and reads_hidden(conn, chain['root'], user)
    return _cause(conn, chain, root_kept or _limited(conn, row, user) or (chain is not None and _limited(conn, element_row(conn, chain['root']), user)), root_kept)


# --- the pieces both graphs draw -----------------------------------------------------------------------------------------------------------------

def _small(conn, row: dict, user: dict | None) -> dict:
    """A view or an action as a line under its type: id, name, state."""
    content = _content(row)
    return {'id': row['element_id'], 'key': content['name'], 'name': content['name'], 'state': row['state'], 'stale': stale_cause(conn, row, user)}


def _mine_answers(conn, user: dict | None, limit: int = 1000) -> list[tuple[int, str, str, list[str]]]:
    """The person's own saved answers, newest first, at most `limit`: (id, question, when, the element ids of the types it read)."""
    where, args = _mine(user)
    return [(i, q, at, [type_id(t['id']) for t in json.loads(types)]) for i, q, at, types in conn.execute(
        f'SELECT id, question, asked_at, types_json FROM qa_question WHERE {where} ORDER BY id DESC LIMIT {int(limit)}', args)]


def _by_type(conn, user: dict | None) -> dict[str, dict]:
    """For each type element id: the views, actions and relations this person may see that are about it."""
    out: dict[str, dict] = {}
    for prefix, kind, can_see in ((VIEW_PREFIX, 'views', view_visible), (ACTION_PREFIX, 'actions', action_visible), (RELATION_PREFIX, 'relations', _relation_visible),
                                  (DERIVED_PREFIX, 'derived', derived_visible)):
        for (element_id,) in conn.execute('SELECT element_id FROM element_state WHERE element_id LIKE ? ORDER BY element_id', (f'{prefix}%',)).fetchall():
            row = element_row(conn, element_id)
            if not can_see(conn, row, user):
                continue
            content = _content(row)
            for t in dict.fromkeys([type_id(content['from']), type_id(content['to'])] if kind == 'relations' else [type_id(content['type'])]):   # a relation from a type to itself is listed once
                out.setdefault(t, NEAR())[kind].append(row)
    return out


def _type_nodes(conn, user: dict | None) -> list[dict]:
    """Every type this person may see, as a node: what the drawer shows."""
    by_type = _by_type(conn, user)
    answers = _mine_answers(conn, user)
    nodes = []
    for (element_id,) in conn.execute("SELECT element_id FROM element_state WHERE element_id LIKE 'objtype:%' ORDER BY element_id").fetchall():
        row = element_row(conn, element_id)
        if not _visible(conn, row, user):
            continue
        content = _content(row)
        dataset = current_dataset(conn, content['dataset'])
        confirmed = conn.execute('SELECT confirmed_by, confirmed_at, dataset_versions_json FROM confirmation WHERE element_id = ? ORDER BY id DESC LIMIT 1', (element_id,)).fetchone()
        limit = restriction(conn, element_id, user)
        kept = hidden_columns(conn, element_id, user)
        near = by_type.get(element_id, NEAR())
        nodes.append({
            'id': element_id, 'kind': 'type', 'key': content['english_name'], 'name': content['name'], 'description': content['description'], 'state': row['state'],
            'model_draft': row['state'] == 'proposed' and row['proposed_by'] is None,
            'objects': None if dataset is None else dataset['rows_stored'] if limit is None else len(reader_rows.rows(conn, dataset, reader_rows.reader_of(conn, user))), 'rows_limited': limit is not None,
            'dataset': {'name': content['dataset'], 'version': dataset['version'] if dataset else None},
            'key_columns': content['key'], 'properties': [{'name': p['name'], 'column': p['column'], 'type': p['type'], 'key': p['column'] in content['key']} for p in content['properties']
                                                          if p['column'] not in kept],
            'confirmed_by': confirmed[0] if confirmed else None, 'confirmed_at': confirmed[1] if confirmed else None, 'confirmed_on': json.loads(confirmed[2]) if confirmed else None,
            'proposed_by': row['proposed_by'],
            'stale': stale_cause(conn, row, user),
            'views': [_small(conn, r, user) for r in near['views']], 'actions': [_small(conn, r, user) for r in near['actions']],
            'derived': [{**_small(conn, r, user), 'kind': _content(r)['kind'], 'tag': tr('派生', 'Derived')} for r in sorted(near['derived'], key=lambda r: (r['state'] != 'confirmed', r['element_id']))],   # the confirmed ones first
            'relations': [{'id': r['element_id'], 'key': _content(r)['english_name'], 'name': _content(r)['name']} for r in near['relations']],
            'answers': sum(1 for _, _, _, types in answers if element_id in types)})
    return nodes


def _verdict_words(result: dict) -> str | None:
    """Why the declared cardinality is false on today's data, with the counts and no key values."""
    if result.get('sides'):   # many to many: cardinality_false already words it by counts
        return tr('；', '; ').join(cardinality_false(result)) or None
    n, f, one, many = result['numbers'], result['fanout'], result['one'], result['many']
    words = []
    if n['extra_rows']:
        words.append(tr(f'{one["dataset"]} 里“{one["column"]}”有 {f["keys"]} 个值重复，连上它们的 {f["source_rows"]} 行会多出 {f["extra_rows"]} 行', f'"{one["column"]}" in {one["dataset"]} has {f["keys"]} repeated value{"" if f["keys"] == 1 else "s"}, and the {f["source_rows"]} rows that connect to them gain {f["extra_rows"]} extra rows'))
    if n['many_repeats']:
        words.append(tr(f'一对一不成立：{many["dataset"]} 里“{many["column"]}”有 {n["many_repeats"]} 个值出现了不止一次', f'One to one does not hold: "{many["column"]}" in {many["dataset"]} has {n["many_repeats"]} values that appear more than once'))
    return tr('；', '; ').join(words) or None


def _edge(conn, row: dict, user: dict | None) -> dict:
    content = _content(row)
    result = check_relation(conn, content, record=False, user=user, examples=False)
    ends = {e: element_row(conn, type_id(content[e])) for e in ('from', 'to')}
    limited = any(restriction(conn, r['element_id'], user) is not None for r in ends.values())
    one_end = {'many_to_one': 'to', 'one_to_many': 'from'}.get(content['cardinality'])
    edge = {'id': row['element_id'], 'kind': 'relation', 'key': content['english_name'], 'name': content['name'], 'from': type_id(content['from']), 'to': type_id(content['to']),
            'from_name': _content(ends['from'])['name'], 'to_name': _content(ends['to'])['name'], 'from_column': content['from_column'], 'to_column': content['to_column'],
            'cardinality': content['cardinality'], 'cardinality_label': CARDINALITY_NAME[content['cardinality']], 'arrow_to': type_id(content[one_end]) if one_end else None,
            **({'link': content['link']} if content.get('link') else {}),   # many to many through a link table: no arrow, both ends are "many"
            'state': row['state'], 'reason': row['reason'] if row['state'] == 'rejected' else None, 'stale': stale_cause(conn, row, user), 'rows_limited': limited, 'problems': result['problems']}
    if result['problems']:
        return {**edge, 'connected': None, 'of': None, 'unmatched': None, 'cardinality_ok': None, 'cardinality_text': None}
    n = result['numbers']
    false = cardinality_false(result)
    if limited:   # their own slice of the rows says nothing about whether the cardinality holds on all of them
        return {**edge, 'connected': n['matched'], 'of': n['rows'], 'unmatched': n['unmatched'], 'cardinality_ok': None, 'cardinality_text': None}
    return {**edge, 'connected': n['matched'], 'of': n['rows'], 'unmatched': n['unmatched'], 'cardinality_ok': not false, 'cardinality_text': _verdict_words(result) if false else None}


# --- the relation graph --------------------------------------------------------------------------------------------------------------------------

def relation_graph(conn, user: dict | None, group: str | None = None) -> dict:
    """The map (see _relation_graph), read as one moment of the file: one read transaction, so the types, the relations and a group's members cannot move
    between its reads. Inside a caller's transaction (the lineage), that one."""
    from ontology_poc_generator.needed_questions import _one_moment   # needed_questions reads the questions' module, which this one reads
    with _one_moment(conn):
        return _relation_graph(conn, user, group)


def _relation_graph(conn, user: dict | None, group: str | None = None) -> dict:
    """{nodes: the types this person may see, edges: the relations between them (a relation whose type they may not see is not there)}. An edge says how many
    rows of the many side find the one side ('连上 N / M 行'), and whether the declared cardinality holds on the data now.

    With `group` (type_groups, the group's id as the query gives it), the map of that group: its types this person may see, the types one of their relations reaches (its neighbours), and the
    relations that touch the group; each node says whether it is in the group (`in_group`), and `group` counts both (its types as the types list and the
    group counts do, type_groups.listed: a viewer's type that waits for another look is counted there and, as on the whole map, not drawn). A group they see none of is drawn
    empty and unnamed, as one that does not exist. Everything else is drawn as on the whole map, but for `hidden_types`, the whole map's count of types kept from the
    reader: it is left out, so that nothing on a group's map moves with a type the reader may not see."""
    nodes = _type_nodes(conn, user)
    shown = {n['id'] for n in nodes}
    edges = []
    for (element_id,) in conn.execute("SELECT element_id FROM element_state WHERE element_id LIKE 'relation:%' ORDER BY element_id").fetchall():
        row = element_row(conn, element_id)
        if _relation_visible(conn, row, user) and {type_id(_content(row)[e]) for e in ('from', 'to')} <= shown:
            edges.append(_edge(conn, row, user))
    if group is None:
        return {'nodes': nodes, 'edges': edges, 'rows_limited': any(n['rows_limited'] for n in nodes), 'hidden_types': hidden_type_count(conn, user)}
    wanted = type_groups.group_id(group)   # by id: anything else is no group
    seen = type_groups.members(conn, user, wanted)
    listed = {type_id(t) for t in seen}   # what the types list and the group counts show this reader: one definition
    inside = listed & shown   # drawn as the whole map draws: a viewer's type that waits for another look is counted, not drawn
    edges = [e for e in edges if e['from'] in inside or e['to'] in inside]
    near = {end for e in edges for end in (e['from'], e['to'])} - inside
    nodes = [{**n, 'in_group': n['id'] in inside} for n in nodes if n['id'] in inside or n['id'] in near]
    return {'nodes': nodes, 'edges': edges, 'rows_limited': any(n['rows_limited'] for n in nodes), 'group': {'id': wanted, 'name': type_groups.name_seen(conn, wanted, seen), 'types': len(listed), 'neighbours': len(near)}}


# --- the lineage graph ---------------------------------------------------------------------------------------------------------------------------

def _may_see(conn, element_id: str, check, user: dict | None) -> bool:
    row = element_row(conn, element_id)
    return row is not None and check(conn, row, user)


def _came_from(conn, origin, told: bool, user: dict | None = None) -> dict:
    """Where the current version of a dataset came from: {'kind': upload | source | pipeline | action | other}, with the source and table, the pipeline or the action named
    only when `told` (a builder who may open the dataset: a source and a pipeline are pages of theirs, not a viewer's) and, for a pipeline or an action, only when this
    person may see that pipeline or action now (the version keeps the name it was written by, which may be one kept from them, or gone)."""
    origin = str(origin or '')
    if origin == 'upload':
        return {'kind': 'upload'}
    if origin.startswith('source:'):
        source, _, table = origin[len('source:'):].partition('/')
        return {'kind': 'source', **({'source': source, 'table': table} if told else {})}
    if origin.startswith('pipeline:'):
        name = origin[len('pipeline:'):].rsplit('@run', 1)[0]
        return {'kind': 'pipeline', **({'pipeline': name} if told and _may_see(conn, pipeline_id(name), pipeline_visible, user) else {})}
    if origin.startswith('action:'):
        name = origin[len('action:'):]
        return {'kind': 'action', **({'action': name} if told and _may_see(conn, f'{ACTION_PREFIX}{name}', action_visible, user) else {})}
    return {'kind': 'other'}


def _dataset_node(conn, name: str, readers: list[dict], user: dict | None) -> dict:
    dataset = current_dataset(conn, name)
    hidden = dataset_hidden(conn, name, user)   # not found to this person: who uploaded it and when are not theirs (the type page already names its version)
    told = not hidden and (user is None or user['role'] != 'viewer')
    return {'id': f'dataset:{name}', 'kind': 'dataset', 'key': name, 'name': name, 'state': None, 'version': dataset['version'], 'uploaded_at': None if hidden else dataset['imported_at'],
            'who': None if hidden else dataset['who'], 'used_for': [r['name'] for r in readers], 'link': not hidden, 'stale': None, 'came_from': _came_from(conn, dataset['origin'], told, user)}


def _source_nodes(conn, user: dict | None) -> list[dict]:
    """The data sources, for a builder or an admin (a viewer has no sources page): name, kind, whether its last test or pull worked, and the tables it fills that this
    person may see. What the source page keeps for an admin (host, port, database, account) is not on the graph."""
    if user is not None and user['role'] == 'viewer':
        return []
    from ontology_poc_generator.workspace_sources import list_sources   # it reads object_types, which this module is read by
    return [{'id': f'source:{s["name"]}', 'kind': 'source', 'key': s['name'], 'name': s['name'], 'kind_label': s['kind_label'], 'status': s['status'],
             'status_label': s['status_label'], 'status_at': s['status_at'], 'tables': [{'table': t['table'], 'dataset': t['dataset']} for t in s['tables']],
             'state': None, 'stale': None, 'link': True} for s in list_sources(conn, user)]


def _answer_node(conn, user: dict | None, answer_id: int, question: str, asked_at: str) -> tuple[dict, list[str]] | None:
    """A saved answer as a node, with the ids of what it read (types, relations, views). None when this person may no longer read it."""
    now = reopen(conn, user, answer_id)
    if 'withheld' in now:
        return None
    named = [d['id'] for d in now.get('definitions', [])] + [type_id(t['id']) for t in now.get('types', [])]
    stale, changed = now.get('stale', []), now.get('changed', [])
    cause, state = None, None   # nobody confirms an answer: it has no state until something under it needs a look
    if changed or stale:
        state = 'needs_look'
        moved = [c for c in (element_row(conn, c['id']) for c in changed) if c]
        chain = min((c for c in (_chain(conn, r['element_id']) for r in moved) if c), key=lambda c: c['depth'], default=None)
        hide = any(_limited(conn, element_row(conn, e), user) for e in named)   # the answer read these: a limit on any of them is a limit on the words
        if chain:
            cause = _cause(conn, {**chain, 'depth': chain['depth'] + 1}, hide)
        elif changed:
            cause = {'cause': 'definition', 'label': CAUSE_LABEL['definition'], 'root_cause': 'definition', 'root': None, 'text': tr(f'它用的{tr("、", ", ").join(c["name"] for c in changed)}后来改过', f'{", ".join(c["name"] for c in changed)} it uses was changed later')}
        else:
            cause = {'cause': 'data', 'label': CAUSE_LABEL['data'], 'root_cause': 'data', 'root': None,
                     'text': tr('；', '; ').join(tr(f'它读的“{s["dataset"]}”是第 {s["read"]} 版，现在是第 {s["now"]} 版', f'It read version {s["read"]} of "{s["dataset"]}", and it is now version {s["now"]}') if s['now'] else tr(f'它读的“{s["dataset"]}”已经不在了', f'"{s["dataset"]}", which it read, is gone') for s in stale)}
    return {'id': f'answer:{answer_id}', 'kind': 'answer', 'key': answer_id, 'name': question, 'state': state, 'asked_at': asked_at, 'stale': cause}, list(dict.fromkeys(named))


def _pipeline_nodes(conn, user: dict | None) -> list[dict]:
    """The pipelines this person may see (workspace_pipelines.pipeline_visible: a builder's, and not one that reads what they are kept from; a viewer has none), each
    with its state and, when it needs another look, why."""
    out = []
    for (element_id,) in conn.execute("SELECT element_id FROM element_state WHERE element_id LIKE 'pipeline:%' ORDER BY element_id").fetchall():
        row = element_row(conn, element_id)
        if row is not None and pipeline_visible(conn, row, user):
            name = _content(row)['name']
            out.append({'id': element_id, 'kind': 'pipeline', 'key': name, 'name': name, 'state': row['state'], 'stale': stale_cause(conn, row, user), 'link': True})
    return out


def _field_reads(conn, english: str, key) -> set[str]:
    """What a field of a query on type `english` reads besides its type: a derived property ('derived:<name>'), or a relation and the type on its other end
    ('via:<relation>:<column>'). A column of the type itself reads nothing more."""
    if not isinstance(key, str):
        return set()
    if key.startswith(DERIVED_PREFIX):
        return {f'{DERIVED_PREFIX}{english}:{key[len(DERIVED_PREFIX):]}'}
    if key.startswith('via:') and key.count(':') >= 2:
        relation = key.split(':', 2)[1]
        row = element_row(conn, f'{RELATION_PREFIX}{relation}')
        return {f'{RELATION_PREFIX}{relation}', *({type_id(_content(row)[e]) for e in ('from', 'to')} if row and row['content_json'] else set())}
    return set()


def _query_reads(conn, query: dict, bar: list[dict]) -> set[str]:
    """The definitions a stored board query names: its type, its view, the derived properties and relations its filters and the board's filter bar read (a bar
    field the type has), and what a pivot goes through and starts from."""
    english = str(query.get('type'))
    reads = {type_id(english), *([f'{VIEW_PREFIX}{query["view"]}'] if query.get('view') else [])}
    for f in [*(query.get('filters') or []), *bar]:
        reads |= {r for r in _field_reads(conn, english, f.get('field')) if f in (query.get('filters') or []) or element_row(conn, r) is not None}
    pivot = query.get('pivot')
    if isinstance(pivot, dict):
        reads.add(f'{RELATION_PREFIX}{pivot.get("relation")}')
        if isinstance(pivot.get('source'), dict):
            reads |= _query_reads(conn, pivot['source'], [])
    return reads


def card_cant_trace() -> str:
    return tr('这张卡片是一条本体查询：它读哪些定义，要到运行时才知道，这里不画', 'This card is an OntoPoc Query: which definitions it reads is known only when it runs, so it is not drawn')


def board_unreadable() -> str:
    return tr('这个看板存的内容读不出来（可能被手工改过）：它读哪些定义，这里画不出', "This board's stored spec cannot be read (it may have been edited by hand), so what it reads cannot be drawn")


_UNREADABLE = (ValueError, TypeError, KeyError, AttributeError, RecursionError)   # a stored record that is not what its page writes (nested too deep, too)


def watch_unreadable() -> str:
    return tr('这个提醒存的内容读不出来（可能被手工改过）：它读哪些定义，这里画不出', "This watch's stored spec cannot be read (it may have been edited by hand), so what it reads cannot be drawn")


def _board_reads(conn, spec: dict) -> tuple[set[str], list[dict]]:
    """What a board's stored spec reads (each card's query and chart: group, measure; and the board's filter bar), and its cards written as an OntoPoc Query."""
    reads, cant = set(), []
    for card in spec['components']:
        if 'query' not in card:
            cant.append({'card': card['title'], 'reason': card_cant_trace()})
            continue
        reads |= _query_reads(conn, card['query'], spec.get('filters') or [])
        chart = card.get('chart') or {}
        reads |= {r for k in ('group', 'measure') for r in _field_reads(conn, str(card['query'].get('type')), chart.get(k))}
    return reads, cant


def _board_nodes(conn, user: dict | None, ids: set[str]) -> tuple[list[dict], list[dict]]:
    """The boards this person may open (as dashboards._found decides, board by board), each with a line from every drawn definition its cards read, read from the
    stored spec. A card written as an OntoPoc Query is listed as "can't trace" instead. A board whose stored record cannot be read (edited by hand) is not
    drawn for whoever cannot be told who may open it; to its owner and an admin it is drawn alone, as "can't trace", and the rest of the lineage still is."""
    from ontology_poc_generator import dashboards   # it reads the explorer, which reads this module's neighbours
    nodes, edges = [], []
    if not dashboards.has_schema(conn):   # no board was ever made here: nothing to draw, and nothing made (this is a read)
        return nodes, edges
    for board_id, name, owner_id, owner in conn.execute('SELECT id, name, owner_id, owner FROM dashboard ORDER BY id').fetchall():
        bid = f'board:{board_id}'
        try:
            record = dashboards._found(conn, user, board_id)
            reads, cant = _board_reads(conn, record['spec'])
            cards = len(record['spec']['components'])
        except dashboards.DashboardRefused:   # not theirs to open (or expired): not drawn, as the boards page does not list it
            continue
        except _UNREADABLE:   # its stored record is not what the boards page writes
            if user is None or user['role'] == 'admin' or user.get('id') == owner_id:
                nodes.append({'id': bid, 'kind': 'board', 'key': board_id, 'name': name, 'cards': 0, 'owner': owner, 'state': None, 'stale': None,
                              'cant_trace': [{'card': name, 'reason': board_unreadable()}]})
            continue
        nodes.append({'id': bid, 'kind': 'board', 'key': board_id, 'name': name, 'cards': cards, 'owner': owner, 'state': None, 'stale': None, 'cant_trace': cant})
        edges += [{'from': r, 'to': bid} for r in sorted(reads) if r in ids]
    return nodes, edges


def _watch_nodes(conn, user: dict | None, ids: set[str]) -> tuple[list[dict], list[dict]]:
    """The watches this person may read (watches.readable, as the watches page lists them), each with a line from the type, the view and the derived property its
    number reads, from its stored spec. Its state is the watches page's: waiting while a definition it reads is not confirmed. Read one by one: a watch whose
    stored spec does not read is drawn alone, as "can't trace", for its owner and an admin, and the rest still is."""
    from ontology_poc_generator import watches   # it reads the explorer, which reads this module's neighbours
    from ontology_poc_generator.derived_properties import derived_id
    from ontology_poc_generator.object_views import view_id
    nodes, edges = [], []
    if not watches.has_schema(conn):   # no watch was ever made here
        return nodes, edges
    cursor = conn.execute('SELECT * FROM watch ORDER BY id')
    names = [c[0] for c in cursor.description]
    for w in [dict(zip(names, r)) for r in cursor.fetchall()]:
        wid = f'watch:{w["id"]}'
        try:
            spec = json.loads(w['spec_json'])
            if not watches.readable(conn, spec, user):
                continue
            made = {'id': wid, 'kind': 'watch', 'key': w['id'], 'name': w['name'], 'owner': w['owner'], 'type': spec['type'], 'fn': spec['fn'],
                    'when_text': watches.when_text(spec['when']), 'state': 'waiting' if watches._waiting(conn, spec) else 'confirmed', 'stale': None, 'cant_trace': []}
            reads = [type_id(spec['type'])] + ([view_id(spec['view'])] if spec['view'] else [])
            if spec['measure'] and spec['measure'].startswith('derived:'):
                reads.append(derived_id(spec['type'], spec['measure'][len('derived:'):]))
        except _UNREADABLE:
            if user is None or user['role'] == 'admin' or user.get('id') == w['owner_id']:
                nodes.append({'id': wid, 'kind': 'watch', 'key': w['id'], 'name': w['name'], 'owner': w['owner'], 'when_text': '', 'state': None, 'stale': None,
                              'cant_trace': [{'card': w['name'], 'reason': watch_unreadable()}]})
            continue
        nodes.append(made)
        edges += [{'from': r, 'to': wid} for r in reads if r in ids]
    return nodes, edges


def page_unreadable() -> str:
    return tr('这个页面存的内容读不出来（可能被手工改过）：它用到什么，这里画不出', "This page's stored spec cannot be read (it may have been edited by hand), so what it uses cannot be drawn")


def profile_unreadable() -> str:
    return tr('这个智能体配置存的内容读不出来（可能被手工改过）：它用到什么，这里画不出',
              "This agent profile's stored record cannot be read (it may have been edited by hand), so what it uses cannot be drawn")



def _page_reads(conn, spec: dict, ids: set[str]) -> tuple[set[str], dict[str, list[str]], list[dict]]:
    """What a page's parts use, read from its stored spec: the board of each card it holds (when the card is still on it), the type, view and the derived
    properties and relations the filters of each object view read, and the action of each button. And, of each board, the drawn definitions the cards the page
    holds read: a change reaches the page through a board only when one of those cards reads what changed (touched). And each card it holds that is written as
    an OntoPoc Query, listed as "can't trace" as on its board."""
    from ontology_poc_generator import app_pages
    reads, cards, cant = set(), {}, []
    for part in spec['components']:
        if part['kind'] == 'board':
            bid = f'board:{part["board"]}'
            board = app_pages._board(conn, part['board']) if bid in ids else None
            spec_of = board['spec'] if board is not None and isinstance(board['spec'], dict) else {}
            card = next((c for c in spec_of.get('components') or [] if isinstance(c, dict) and c.get('id') == part['component']), None)
            if card is None:   # a board this person may not open, or the card is gone from it: closed on the page, nothing drawn
                continue
            reads.add(bid)
            card_reads, card_cant = _board_reads(conn, {'components': [card]})   # the page shows the card without the board's bar
            cards.setdefault(bid, set()).update(r for r in card_reads if r in ids)
            cant += card_cant
        elif part['kind'] == 'object':
            reads |= _query_reads(conn, {'type': part['type'], 'view': part['view'], 'filters': part['filters']}, [])
        else:
            reads.add(f'{ACTION_PREFIX}{part["action"]}')
    return reads, {b: sorted(r) for b, r in cards.items()}, cant


def _page_nodes(conn, user: dict | None, ids: set[str]) -> tuple[list[dict], list[dict]]:
    """The low-code pages this person finds on the pages list (app_pages: one they may open with a part that opens for them; its owner and an admin find every
    one of theirs), each with a line from every drawn board, type, view, derived property, relation and action its parts use. A part that does not read is
    listed as "can't trace" with the page's own reason; a page whose stored record does not read is drawn alone, as "can't trace", for whoever may change it."""
    from ontology_poc_generator import app_pages, dashboards
    nodes, edges = [], []
    if not app_pages._made(conn):   # no page was ever made here: nothing to draw, and nothing made (this is a read)
        return nodes, edges
    for row in conn.execute(f'SELECT {app_pages.COLUMNS} FROM app_page ORDER BY id').fetchall():
        record = app_pages._record(row)
        pid = f'page:{record["id"]}'
        base = {'id': pid, 'kind': 'page', 'key': record['id'], 'name': record['name'], 'owner': record['owner'], 'state': None, 'stale': None}
        try:
            if not dashboards._may_open(user, record) or app_pages._reads_nothing(conn, user, record):
                continue
            spec, skipped = app_pages.read_spec(record['spec_json'])
            reads, cards, held = _page_reads(conn, spec, ids)
        except (*_UNREADABLE, dashboards.DashboardRefused, TypeRefused):
            if app_pages._may_change(user, record):
                nodes.append({**base, 'parts': 0, 'card_reads': {}, 'cant_trace': [{'card': record['name'], 'reason': page_unreadable()}]})
            continue
        cant = held + [{'card': s['id'] or (tr(f'第 {s["position"]} 个部件', f'Part {s["position"]}') if s['position'] else record['name']), 'reason': s['reason']} for s in skipped]
        nodes.append({**base, 'parts': len(spec['components']), 'card_reads': cards, 'cant_trace': cant})
        edges += [{'from': r, 'to': pid} for r in sorted(reads) if r in ids]
    return nodes, edges


def _profile_nodes(conn, user: dict | None, ids: set[str]) -> tuple[list[dict], list[dict]]:
    """The agent profiles this person finds on the profiles page (agent_profiles.visible: every one for a builder, a confirmed one for a viewer), each with a line
    from every drawn type, relation, view and measure (derived property) of its scope. It names its skills and counts its imported skills and outside tools: what
    those say is outside text, which stays on the profiles page, labelled. A profile whose stored record does not read is drawn alone, as "can't trace", for a
    builder, who may mend it."""
    from ontology_poc_generator import agent_profiles
    from ontology_poc_generator.derived_properties import derived_id
    from ontology_poc_generator.object_relations import relation_id
    from ontology_poc_generator.object_types import PROFILE_PREFIX
    from ontology_poc_generator.object_views import view_id
    nodes, edges = [], []
    for (element_id,) in conn.execute('SELECT element_id FROM element_state WHERE substr(element_id, 1, ?) = ? ORDER BY element_id', (len(PROFILE_PREFIX), PROFILE_PREFIX)).fetchall():
        row = element_row(conn, element_id)
        if not agent_profiles.visible(row, user, conn):
            continue
        english = element_id[len(PROFILE_PREFIX):]
        base = {'id': element_id, 'kind': 'profile', 'key': english, 'state': row['state'], 'stale': None}
        try:
            content = _content(row)
            scope = content['scope']
            reads = ([type_id(t) for t in scope['types']] + [relation_id(r) for r in scope['relations']] + [view_id(v) for v in scope['views']]
                     + [derived_id(*m.split(':', 1)) for m in scope['measures'] if ':' in m])
            made = {**base, 'name': str(content['name']), 'skills': [s for s in agent_profiles.SKILLS if s in content['skills']],
                    'imported_skills': len(content.get('imported') or []), 'tools': len(content.get('tools') or []), 'cant_trace': []}
        except _UNREADABLE:
            if agent_profiles._builder(user):
                name = tr('读不出来的智能体配置', 'An agent profile that cannot be read')
                nodes.append({**base, 'name': name, 'skills': [], 'imported_skills': 0, 'tools': 0, 'cant_trace': [{'card': name, 'reason': profile_unreadable()}]})
            continue
        nodes.append(made)
        edges += [{'from': r, 'to': element_id} for r in dict.fromkeys(reads) if r in ids]
    return nodes, edges


def lineage_graph(conn, user: dict | None) -> dict:
    """The lineage, read as one moment of the file (one read transaction: the definitions, runs and boards it reads cannot move between its reads). Nothing
    inside it writes: a write there would hold the write lock from every other request until the listing ends, or fail when another writer holds it."""
    from ontology_poc_generator.needed_questions import _one_moment
    with _one_moment(conn):
        return _lineage_graph(conn, user)


def _lineage_graph(conn, user: dict | None) -> dict:
    """Data sources -> datasets -> pipelines -> the datasets they write -> object types -> relations, views, actions and derived properties -> the person's saved answers, from
    element_dep and the answers' own record. A derived property comes after every type and relation it walks; its data comes in through those types. A dataset is drawn when a type this person may see reads it (a builder also sees one nothing reads); a hidden type is not there at all. A pipeline is
    drawn for the people who may see it, between what it reads (datasets, views) and what it writes. Then what stands on the types and is not one of their own definitions:
    the boards whose cards read them, the watches whose number reads them, and the requirement side (lineage_rules: documents -> clauses -> rule items, with the vocabulary terms they use, -> the case sets
    whose cases cite them). Last, what is built on all that: the low-code pages (the boards whose cards they hold, the types and views they show, the actions
    their buttons submit) and the agent profiles (the types, relations, views and measures of their scope)."""
    drawn_relations = relation_graph(conn, user)
    types = drawn_relations['nodes']
    nodes: list[dict] = list(types)
    for t in types:
        for kind in ('view', 'action'):
            nodes += [{**v, 'kind': kind, 'type': t['key'], 'type_name': t['name']} for v in t[f'{kind}s']]
        nodes += [{**d, 'kind': 'derived', 'derived_kind': d['kind'], 'type': t['key'], 'type_name': t['name'], **({'ai_generated': True} if d['kind'] == 'ai' else {})}
                  for d in t['derived']]   # d['kind'] is function, statistic or ai (its values come from the model: drawn as derived, labelled AI)
    relations = drawn_relations['edges']
    nodes += relations
    by_dataset: dict[str, list[dict]] = {}
    for t in types:
        by_dataset.setdefault(t['dataset']['name'], []).append(t)
    for (name,) in conn.execute('SELECT name FROM current_dataset ORDER BY name').fetchall():
        readers = by_dataset.get(name, [])
        if readers or (user is None or user['role'] != 'viewer') and not dataset_hidden(conn, name, user):
            nodes.append(_dataset_node(conn, name, readers, user))
    pipelines = _pipeline_nodes(conn, user)
    nodes += pipelines
    sources = _source_nodes(conn, user)
    nodes += sources
    ids = {n['id'] for n in nodes}
    edges = [{'from': t, 'to': r['id']} for r in relations for t in (r['from'], r['to'])]
    edges += [{'from': s['id'], 'to': f'dataset:{t["dataset"]}'} for s in sources for t in s['tables'] if f'dataset:{t["dataset"]}' in ids]   # a source fills the datasets read from its tables
    for p in pipelines:   # what it reads (datasets, views) into the pipeline, and the pipeline into the datasets it writes
        edges += [{'from': parent, 'to': p['id']} for (parent,) in conn.execute('SELECT depends_on FROM element_dep WHERE element_id = ?', (p['id'],)).fetchall() if parent in ids and parent.startswith(('dataset:', VIEW_PREFIX))]
        edges += [{'from': p['id'], 'to': written} for (written,) in conn.execute("SELECT element_id FROM element_dep WHERE depends_on = ? AND element_id LIKE 'dataset:%'", (p['id'],)).fetchall() if written in ids]
    for n in nodes:   # what each element reads that is drawn: the datasets under a type, the type under a view or action, the types and relations a derived property walks
        if n['kind'] in ('type', 'view', 'action', 'derived'):
            for (parent,) in conn.execute('SELECT depends_on FROM element_dep WHERE element_id = ?', (n['id'],)).fetchall():
                if parent in ids and (n['kind'] == 'type') == parent.startswith('dataset:'):
                    edges.append({'from': parent, 'to': n['id']})
    drawn = 0
    for answer_id, question, asked_at, read_types in _mine_answers(conn, user, ANSWER_LOOK):
        if drawn >= ANSWER_NODES:
            break
        if not ids.intersection(read_types):   # it read no type that is drawn (a refusal, or a type this person no longer sees): nothing to draw, nothing to reopen
            continue
        made = _answer_node(conn, user, answer_id, question, asked_at)
        reads = [r for r in made[1] if r in ids] if made else []
        if reads:
            drawn += 1
            nodes.append(made[0])
            edges += [{'from': r, 'to': made[0]['id']} for r in reads]
    from ontology_poc_generator import lineage_rules   # it reads this module's causes
    ids = {n['id'] for n in nodes}
    for made in (_board_nodes(conn, user, ids), _watch_nodes(conn, user, ids), lineage_rules.rule_nodes(conn, user, ids)):
        nodes += made[0]
        edges += made[1]
    ids = {n['id'] for n in nodes}
    for made in (_page_nodes(conn, user, ids), _profile_nodes(conn, user, ids), lineage_rules.case_set_nodes(conn, user, ids)):
        nodes += made[0]
        edges += made[1]
    return {'nodes': nodes, 'edges': list({(e['from'], e['to']): e for e in edges}.values()), 'rows_limited': any(n['rows_limited'] for n in types), 'hidden_types': drawn_relations['hidden_types']}


def no_such_node() -> str:
    return tr('血缘图上没有这一项', 'There is no such node on the lineage')


def touched(conn, user: dict | None, node_id) -> dict:
    """What a change to one node of the lineage would touch, for POST /api/workspace/impact {touches}: everything that reads it, all the way down the lines the
    lineage draws for this person (each read from what is stored), and of each case set the cases that cite a touched rule item. Nothing is worked out on a copy
    and nothing is written; what the person may not see is not on their lineage, so it is neither touched nor counted. A page is reached through a board only
    by way of the cards it holds (or a change to the board itself), not through the board's other cards. A node not on it is refused (404), whether
    it does not exist or is kept from them. {'touches', 'touched': [ids], 'cases': {case set: [case ids]}, 'cant_trace': [what a touched case set, board, watch, page or profile could
    not trace]}."""
    from ontology_poc_generator import lineage_rules
    graph = lineage_graph(conn, user)
    by_id = {n['id']: n for n in graph['nodes']}
    if not isinstance(node_id, str) or node_id not in by_id:
        raise TypeRefused(no_such_node(), 404)
    readers: dict[str, list[str]] = {}
    kind = lambda i: by_id[i]['kind'] if i in by_id else None
    for e in graph['edges']:
        if not (kind(e['from']) == 'board' and kind(e['to']) == 'page'):   # a page holds some cards of a board: reached through them, below
            readers.setdefault(e['from'], []).append(e['to'])
    found, todo = set(), [node_id]
    while todo:
        for reader in readers.get(todo.pop(), []):
            if reader not in found and reader != node_id:
                found.add(reader)
                todo.append(reader)
    hit = found | {node_id}
    for page in graph['nodes']:   # nothing reads a page: it is touched through a board when the board itself changes or a card it holds reads what is touched
        if page['kind'] == 'page' and page['id'] not in hit and any(b == node_id or b in found and set(reads) & hit for b, reads in page['card_reads'].items()):
            found.add(page['id'])
    cases = {by_id[i]['key']: lineage_rules.cases_touched(by_id[i], hit) for i in sorted(found) if by_id[i]['kind'] == 'case_set'}
    cant = [{**c, 'at': i} for i in sorted(found) if by_id[i]['kind'] in ('case_set', 'board', 'watch', 'page', 'profile') for c in by_id[i].get('cant_trace') or []]
    return {'touches': node_id, 'touched': sorted(found), 'cases': {k: v for k, v in cases.items() if v}, 'cant_trace': cant}


# --- the type page: what uses it, and the data it stands on ---------------------------------------------------------------------------------------

def _seen_from(relation: dict, english: str) -> str:
    """A relation's name as the page of one of its types reads it: from its far end ('to'), the reverse name when it has one."""
    return name_from(relation, 'to' if relation['to'] == english and relation['from'] != english else 'from')


def type_uses(conn, english_name: str, user: dict | None) -> dict:
    """{data: the dataset, its version and when it was uploaded, used_by: [{kind, label, count, items}]} for the type page. Kinds with nothing are left out."""
    row = _type_row(conn, english_name, user)
    content = _content(row)
    dataset = current_dataset(conn, content['dataset'])
    element_id = row['element_id']
    near = _by_type(conn, user).get(element_id, NEAR())
    answers = [{'id': i, 'name': q} for i, q, _at, types in _mine_answers(conn, user) if element_id in types]
    kinds = [('views', tr('视图', 'Views'), [{'id': _content(r)['name'], 'name': _content(r)['name'], 'state': r['state']} for r in near['views']]),
             ('actions', tr('行为', 'Actions'), [{'id': _content(r)['name'], 'name': _content(r)['name'], 'state': r['state']} for r in near['actions']]),
             ('relations', tr('关系', 'Relations'), [{'id': _content(r)['english_name'], 'name': _seen_from(_content(r), english_name), 'state': r['state']} for r in near['relations']]),
             ('derived', tr('派生属性', 'Derived properties'), [{'id': _content(r)['english_name'], 'name': _content(r)['name'], 'state': r['state']} for r in sorted(near['derived'], key=lambda r: (r['state'] != 'confirmed', r['element_id']))]),
             ('answers', tr('你存下的回答', 'Answers you saved'), answers)]
    hidden = dataset is not None and dataset_hidden(conn, content['dataset'], user)
    return {'data': {'dataset': content['dataset'], 'version': dataset['version'] if dataset else None, 'uploaded_at': None if hidden or not dataset else dataset['imported_at'],
                     'who': None if hidden or not dataset else dataset['who'], 'link': dataset is not None and not hidden},
            'used_by': [{'kind': k, 'label': label, 'count': len(items), 'items': items} for k, label, items in kinds if items]}
