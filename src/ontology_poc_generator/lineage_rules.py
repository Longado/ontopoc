"""The requirement side of the lineage: the rule items a person may see, the clause each comes from and its document, the vocabulary terms each uses, and the case
sets checked against them (ontology_graph.lineage_graph draws them after the types).

Every edge is read from what is stored, never guessed:
  document -> clause    the item's own record: the document it cites and the anchor of the clause its quote sits in (rule_items.anchor)
  clause -> rule item   the same record
  type -> term -> item  the terms its conditions and results name (term, and both sides of a relation), each a row of its vocabulary type
  type -> item          its state map's type
  item -> item          an item that refers or links to another reads it (rule_items.targets_of: what element_dep holds)
  item -> case set      a case of the set cited it, as the last check of that set on the item's document resolved the citation (its id, or its clause's number)
  dataset -> case set   the cases and the executed records it ran on, with the version it read
A citation the check could not resolve (a clause no rule item of the document had, free text) is listed on the case set as "can't trace" with the reason, and
drawn nowhere; so is one whose item has gone or whose number no item has any more.

Who sees what follows the pages these come from: a rule item only when rule_items.visible says so (its document, its vocabulary and state-map types with no row or
column rule there, everything it reads); a clause and a term only through an item the person sees; a document only when they may read it; a case set only for a
builder or an admin whom no rule limits (case_check._may), and a run that read an item the person cannot see now is left out (fail closed, as case_check.latest).
Nothing here is counted for what is not drawn: the case check page and the rule items page do not say what someone may not see exists."""
from __future__ import annotations

import json

from ontology_poc_generator import case_check, document_answers, rule_items
from ontology_poc_generator.lang import tr
from ontology_poc_generator.object_types import _content, element_row, type_id
from ontology_poc_generator.ontology_graph import CAUSE_LABEL, stale_cause
from ontology_poc_generator.workspace_store import current_dataset

MAX_CANT_TRACE = 50   # the citations a case set lists as "can't trace"; their number is always given
QUOTE_SHOWN = 60


def terms_of(content: dict) -> list[str]:
    """The vocabulary terms an item's conditions and results name, its written readings included, sorted."""
    found: set[str] = set()

    def walk(node):
        if isinstance(node, dict):
            for field in ('term', 'left', 'right'):
                if isinstance(node.get(field), str):
                    found.add(node[field])
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)
    walk([content.get('when'), content.get('then'), *[[r.get('when'), r.get('then')] for r in content.get('readings') or [] if isinstance(r, dict)]])
    return sorted(found)


def clause_id(content: dict) -> str:
    return f'clause:{content["anchor"]}'


def term_id(vocabulary: str, term: str) -> str:
    return f'term:{vocabulary}:{term}'


def _short(text: str) -> str:
    text = ' '.join(str(text or '').split())
    return text if len(text) <= QUOTE_SHOWN else text[:QUOTE_SHOWN - 1] + '…'


def rule_nodes(conn, user: dict | None, ids: set[str]) -> tuple[list[dict], list[dict]]:
    """(nodes, edges): the documents, clauses, rule items and terms this person may see. `ids` are the nodes already drawn (the types)."""
    nodes: dict[str, dict] = {}
    edges: list[dict] = []
    rows = [element_row(conn, e) for (e,) in conn.execute("SELECT element_id FROM element_state WHERE element_id LIKE 'reqrule:%' ORDER BY element_id").fetchall()]
    rows = sorted((r for r in rows if r is not None and rule_items.visible(conn, r, user)), key=rule_items._order)
    for row in rows:
        content = _content(row)
        item, clause = row['element_id'], clause_id(content)
        doc = element_row(conn, content['document'])
        doc_name = _content(doc)['name'] if doc is not None and document_answers.may_read(conn, user, doc) else None
        label = content.get('clause')
        suffix = item.rsplit('-', 1)[-1]
        nodes[item] = {'id': item, 'kind': 'rule_item', 'key': item, 'name': f'{label or _short(content["quote"])}{"" if suffix == "a" else f" ({suffix})"}', 'clause': label,
                       'clause_id': clause, 'document': content['document'], 'document_name': doc_name, 'state': row['state'], 'stale': stale_cause(conn, row, user),
                       'says': rule_items.says(content), 'terms': terms_of(content), 'vocabulary': content['vocabulary']}
        nodes.setdefault(clause, {'id': clause, 'kind': 'clause', 'key': content['anchor'], 'name': label or _short(content['quote']), 'label': label,
                                  'quote': _short(content['quote']), 'document': content['document'], 'document_name': doc_name, 'state': None, 'stale': None})
        edges.append({'from': clause, 'to': item})
        if doc_name is not None:
            nodes.setdefault(doc['element_id'], {'id': doc['element_id'], 'kind': 'document', 'key': doc['element_id'], 'name': doc_name, 'state': doc['state'], 'stale': None,
                                                 'version': document_answers.version_number(conn, doc['element_id'], _content(doc).get('sha256'))})
            edges.append({'from': doc['element_id'], 'to': clause})
        vocabulary = type_id(content['vocabulary'])
        for term in nodes[item]['terms']:
            tid = term_id(content['vocabulary'], term)
            nodes.setdefault(tid, {'id': tid, 'kind': 'term', 'key': term, 'name': term, 'vocabulary': content['vocabulary'],
                                   'type_name': _content(element_row(conn, vocabulary))['name'], 'state': None, 'stale': None})
            edges.append({'from': tid, 'to': item})
            if vocabulary in ids:
                edges.append({'from': vocabulary, 'to': tid})
        if content.get('states') and type_id(content['states']['type']) in ids:
            edges.append({'from': type_id(content['states']['type']), 'to': item})
    for row in rows:   # what an item refers or links to is read by it: drawn when this person sees that item too
        edges += [{'from': target, 'to': row['element_id']} for target in rule_items.targets_of(_content(row)) if target in nodes]
    return list(nodes.values()), edges


def _latest_runs(conn) -> list[tuple]:
    if not case_check._table(conn):
        return []
    return conn.execute('SELECT id, document, cases, cases_version, records, records_version, run_by, run_at, result_json FROM case_check_run '
                        'WHERE id IN (SELECT MAX(id) FROM case_check_run GROUP BY document, cases) ORDER BY cases, document').fetchall()


def _unresolved(given: str, doc_name: str, how: str) -> str:
    return {'unknown': tr(f'核对时《{doc_name}》上没有条款为“{given}”的规则条目：这条引用连不到任何条目',
                          f'When the check ran, no rule item of "{doc_name}" had the clause "{given}": this citation leads to no item'),
            'removed': tr(f'它引用的规则条目在核对之后删掉了', 'The rule item it cited was removed after the check ran'),
            'renumbered': tr(f'现在没有规则条目的条款是“{given}”：核对之后条款号变了', f'No rule item has the clause "{given}" now: the numbers changed after the check ran')}[how]


def case_set_nodes(conn, user: dict | None, ids: set[str]) -> tuple[list[dict], list[dict]]:
    """(nodes, edges): one node per case set (a cases dataset) with the last check of it on each document, for a builder or an admin whom no rule limits."""
    try:
        case_check._may(conn, user)
    except case_check.CaseCheckRefused:
        return [], []
    nodes: dict[str, dict] = {}
    edges: list[dict] = []
    for run_id, document, cases_name, cases_version, records_name, records_version, run_by, run_at, stored in _latest_runs(conn):
        doc = element_row(conn, document)
        if doc is not None and not document_answers.may_read(conn, user, doc):
            continue
        try:
            result = json.loads(stored)
        except (ValueError, TypeError, RecursionError):   # a run record that does not read (edited by hand): left out, the rest still drawn
            continue
        if not isinstance(result, dict):
            continue
        basis = result.get('basis') or {}
        if any((r := element_row(conn, i)) is not None and not rule_items.visible(conn, r, user) for i in basis):   # fail closed, as the case check page
            continue
        doc_name = _content(doc)['name'] if doc is not None else document
        clause_now = {i: _content(r).get('clause') for i in basis if (r := element_row(conn, i)) is not None}
        by_label: dict[str, list[str]] = {}   # the items now under each clause label, folded as the case check folds a citation
        for i, label in clause_now.items():
            if label is not None:
                by_label.setdefault(case_check._fold(label), []).append(i)
        sid = f'caseset:{cases_name}'
        node = nodes.setdefault(sid, {'id': sid, 'kind': 'case_set', 'key': cases_name, 'name': cases_name, 'state': None, 'stale': None, 'runs': [], 'cites': [],
                                      'cant_trace': [], 'cant_trace_count': 0, 'cases': 0})
        cites: dict[str, dict] = {c['item']: {**c, 'cases': dict.fromkeys(c['cases'])} for c in node['cites']}   # each item's cases as an ordered set
        verdicts = result.get('verdicts') or []
        for v in verdicts:
            unknown = next((c['facts'].get('unknown') or [] for c in v.get('checks') or [] if c.get('check') == 'requirements'), [])
            for given in v.get('requirements') or []:
                how, found = None, []
                if given in unknown:
                    how = 'unknown'
                else:
                    rid = rule_items.resolve_id(given) if case_check._fold(given).startswith(rule_items.RULE_PREFIX) else None
                    if rid in basis:
                        found = [rid] if rid in clause_now else []
                        how = None if found else 'removed'
                    else:
                        found = by_label.get(case_check._fold(given), [])
                        how = None if found else 'removed' if any(i not in clause_now for i in basis) else 'renumbered'
                if how:
                    node['cant_trace_count'] += 1
                    if len(node['cant_trace']) < MAX_CANT_TRACE:
                        node['cant_trace'].append({'case': v['id'], 'cited': given, 'document': doc_name, 'why': how, 'reason': _unresolved(given, doc_name, how)})
                    continue
                for i in found:
                    cites.setdefault(i, {'item': i, 'clause': clause_now.get(i), 'document': doc_name, 'cases': {}})['cases'][v['id']] = None   # kept once, in order
        node['cites'] = [{**c, 'cases': list(c['cases'])} for c in cites.values()]
        node['cases'] += len(verdicts)
        now = current_dataset(conn, cases_name)
        records_now = current_dataset(conn, records_name)
        moved = case_check._moved(conn, basis)
        added = case_check._added(conn, document, basis)
        why = [case_check._moved_says(how, clause_now.get(i) or i) for i, how in moved.items()] + [case_check._moved_says('added', i) for i in added]
        data = [tr(f'数据集“{n}”换了版本', f'The dataset "{n}" has a new version') for n, then, cur in ((cases_name, cases_version, now), (records_name, records_version, records_now))
                if cur is None or cur['version'] != then]
        node['runs'].append({'id': run_id, 'document': document, 'document_name': doc_name, 'run_by': run_by, 'run_at': run_at, 'cases': len(verdicts),
                             'passes': sum(v.get('verdict') == 'passes' for v in verdicts), 'fails': sum(v.get('verdict') == 'fails' for v in verdicts),
                             'ran_on': {'dataset': cases_name, 'version': cases_version, 'now': now['version'] if now else None},
                             'records': {'dataset': records_name, 'version': records_version, 'now': records_now['version'] if records_now else None}})
        node['ran_on'] = node['runs'][-1]['ran_on']
        node['records'] = node['runs'][-1]['records']
        if why or data:
            kind = 'data' if data and not why else 'definition'
            text = tr('；', '; ').join([*why, *data])
            node['state'] = 'needs_look'
            node['stale'] = {'cause': kind, 'label': CAUSE_LABEL[kind], 'root_cause': kind, 'root': None, 'short': None,
                             'text': text if not node['stale'] else tr('；', '; ').join([node['stale']['text'], text])}
        for name in (cases_name, records_name):
            if f'dataset:{name}' in ids:
                edges.append({'from': f'dataset:{name}', 'to': sid})
    for node in nodes.values():
        edges += [{'from': c['item'], 'to': node['id']} for c in node['cites'] if c['item'] in ids]
    return list(nodes.values()), edges


def cases_touched(node: dict, touched: set[str]) -> list[str]:
    """The ids of the cases of a case set node that cite one of the touched rule items, sorted."""
    return sorted({i for c in node.get('cites') or [] if c['item'] in touched for i in c['cases']})
