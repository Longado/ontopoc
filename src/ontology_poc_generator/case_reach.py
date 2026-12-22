"""Case-level change reach (D30): given a case set made elsewhere and a new version of the requirement document it was written for, which cases the new version
affects, and why. No model is asked anywhere here: clauses are paired by code (change_walk.diff), and each case's steps are walked by the case check's own
walk (case_check._Trace) once over the rule items as they read the old version and once as they read the new one.

Every case is held against the change in three ways:
- its citations: a cited clause renumbered (paired by its words, change_walk.diff), changed (value or structural) or removed;
- a reference walk: a cited item that refers or links to a changed or removed one, however deep, followed to the end with no cap (change_walk.referrers:
  R9.1 reads R4.1, R9.2 reads R9.1), the whole chain given as the reason;
- a silent flip: a changed, removed or added clause whose items, over the case's steps, hold on one side only (R4.1 held at 8.5 bar for 3 s; version 2 has
  no R4.1; the tank at 4 % makes version 2's R11.1 hold), or hold on both and give something else (R7.2 setting the run command to 1 instead of 0, reached
  through R11.1's Fault), though the case does not cite it. A clause that holds on neither side, decided or left unsaid by
  the steps, flips nothing: what it gives is on neither version.
A cited clause that changed counts when it holds on one side only, when it holds and gives something else now (its kind or results differ), or when the steps make one of its conditions read differently (decided both ways: R11.2's
mode 3 is in version 1's set and not in version 2's), or make an added or removed condition true; a cited clause that changed where the steps never reach the
change (R11.1's new tank branch, the tank never below 5 %) does not.

Each affected case gets one label (LABELS), the first that fits: obsolete (every clause it cites is removed), expectation_may_change (a cited clause changed or was
removed, or a cited item refers to one that did), silent_flip (none of that, but a flip), renumber_only (only renumbered citations). The rest are listed as
unaffected. Affected cases are ordered silent flips first (no citation shows them), then the others in that order.

The rule items of each side: the old side is the items citing the old version, and items citing the new one on a clause that did not change (renumbered or
not); the new side is the items citing the new version, the old items on unchanged clauses carried over (relabelled when renumbered), and an old item on a
clause whose numbers alone changed read as if only the number changed (change_walk.projected), when that is certain. A changed or added clause with no item on
the new side is "unread": no case is held against its new words. A case citing it may change; a case that does not cite it, where the old reading held, is
"cannot tell" (its own list and count, never unaffected: D24 fails toward the reader looking again), and the clause names those cases, so a person knows where
the walk is blind.

This reports and orders, nothing else (D24): it writes nothing, and every rule item citing the document went back for another look all the same."""
from __future__ import annotations

from ontology_poc_generator import change_walk, document_answers, rule_items, rule_levels
from ontology_poc_generator.lang import tr
from ontology_poc_generator.object_types import _content, element_row
from ontology_poc_generator.workspace_store import drafted_by_model, version_model_written

LABELS = ('silent_flip', 'expectation_may_change', 'obsolete', 'renumber_only')   # in the order affected cases are listed
CHANGED = ('value', 'structural')


def _fold(text) -> str:
    return str(text).strip().casefold()


def _referred(side: dict) -> dict:
    """What a reference reads through to, on one side: the item named as that side reads it; one not on that side cannot be read through."""
    return {i: {k: v['content'].get(k) for k in ('kind', 'start', 'when', 'then', 'links')} for i, v in side.items() if v['content'].get('then') is not None}


def sides(changes: list[dict], old_items: dict, cur_items: dict) -> tuple[dict, dict, list[str]]:
    """(the old side, the new side, the labels of the changed or added clauses no item reads on the new side). Items as case_check.judge reads them
    ({id: {'content', 'clause', ...}}); `old_items` cite the old version, `cur_items` the new one."""
    by_old = {c['old']['label']: c for c in changes if c['old'] is not None and c['old']['label'] is not None}
    by_new = {c['new']['label']: c for c in changes if c['new'] is not None and c['new']['label'] is not None}
    new_labels = {v['clause'] for v in cur_items.values()}
    old_labels = {v['clause'] for v in old_items.values()}
    new = {i: dict(v) for i, v in cur_items.items()}
    unread = []
    for i, v in old_items.items():
        change = by_old.get(v['clause'])
        if change is None or change['kind'] == 'renumber':
            label = change['new']['label'] if change else v['clause']
            if label not in new_labels and i not in new:
                new[i] = {**v, 'clause': label}
        elif change['kind'] == 'value' and change['new']['label'] not in new_labels and v['content'].get('then') is not None:
            reading, _ = change_walk.projected(v['content'], change['old']['text'], change['new']['text'])
            if reading is not None:
                new[i] = {**v, 'content': reading, 'clause': change['new']['label'], 'projected': True}
    for c in changes:   # a changed clause some old item read, or an added one, that no item reads now
        label = (c['new'] or {}).get('label')
        read_before = c['kind'] == 'added' or any(v['clause'] == c['old']['label'] for v in old_items.values())
        if c['kind'] in (*CHANGED, 'added') and label is not None and read_before and not any(v['clause'] == label for v in new.values()):
            unread.append(label)
    old = {i: dict(v) for i, v in old_items.items()}
    for i, v in cur_items.items():
        change = by_new.get(v['clause'])
        if change is None or change['kind'] == 'renumber':
            label = change['old']['label'] if change else v['clause']
            if label not in old_labels and i not in old:
                old[i] = {**v, 'clause': label}
    return old, new, list(dict.fromkeys(unread))


def _walk(steps: list[dict], terms, side: dict):
    from ontology_poc_generator import case_check
    referred = _referred(side)
    models = {i: rule_levels._Model(v['content'], terms.vocabulary, terms.states, referred) for i, v in side.items() if v['content'].get('then') is not None}
    return case_check._Trace(steps, terms, side, models), models


def _status(trace, ids: list[str]):
    """Whether the clause's items hold over the steps: True when one held at some moment, False when every one is decided false and none held, else None."""
    if not ids:
        return False
    if any(i in trace.ever for i in ids):
        return True
    return False if all(trace.truth.get(i) is False for i in ids) else None


def _key(model, atom: dict) -> tuple:
    """What a condition is about, whatever its values: its form, the variables it reads and its comparison (dose_mode in {3, 5} and in {1, 5} share one)."""
    return atom['form'], tuple(model._vars(atom)), atom.get('op')


def _conditions(models: dict, ids: list[str], frames: list, still) -> dict:
    """{key: [the truths of the conditions with that key, at each frame]} over the items `ids`."""
    from ontology_poc_generator import case_check
    out: dict = {}
    for n, frame in enumerate(frames):
        for i in ids:
            model = models.get(i)
            if model is None:
                continue
            truths = case_check._atom_truths(model, case_check._fill(model, *frame), still)
            for atom, truth in zip(model.atoms, truths):
                out.setdefault(_key(model, atom), [[] for _ in frames])[n].append(truth)
    return out


def _sets(side: dict, ids: list[str]) -> list[str]:
    """What the clause's items give, whatever their conditions: each item's kind and results, sorted (R7.2 sets pump_run_cmd to 0 on version 1, to 1 on 2)."""
    import json
    return sorted(json.dumps([side[i]['content'].get('kind'), side[i]['content'].get('then')], sort_keys=True) for i in ids)


def _moved(old: dict, new: dict, frames: list) -> bool:
    """Whether the steps make a condition of the clause read differently: one on both sides decided otherwise at some moment, or one on one side only (added
    or removed) decided true. A condition the steps leave unsaid moves nothing."""
    for key in set(old) | set(new):
        for n in range(len(frames)):
            a, b = (old.get(key) or [None] * len(frames))[n], (new.get(key) or [None] * len(frames))[n]
            if a is not None and b is not None:
                if None not in a and None not in b and sorted(a) != sorted(b):
                    return True
            elif True in (a or b or []):
                return True
    return False


def reach(cases: list[dict], old_passages: list[dict], new_passages: list[dict], old_items: dict, cur_items: dict, vocabulary: dict, states: dict | None) -> dict:
    """The change reach of a new version over `cases` (as plain.read_case gives them): each case affected with its label and why, the rest unaffected. Pure: the
    same input gives the same output."""
    from ontology_poc_generator import case_check
    changes = change_walk.diff(change_walk.clauses(old_passages), change_walk.clauses(new_passages))
    numbered = [c for c in changes if (c['old'] or {}).get('label') is not None or (c['new'] or {}).get('label') is not None]
    old_side, new_side, unread = sides(numbered, old_items, cur_items)
    old_labels = {_fold(c['label']) for c in change_walk.clauses(old_passages) if c['label'] is not None}
    by_old = {_fold(c['old']['label']): c for c in numbered if c['old'] is not None and c['old']['label'] is not None}
    touched = [i for i, v in old_side.items() if (by_old.get(_fold(v['clause'])) or {}).get('kind') in (*CHANGED, 'removed')]
    contents = {i: v['content'] for i, v in {**new_side, **old_side}.items()}
    order = {i: n for n, i in enumerate(old_side)}
    reached = {r['id']: r for r in change_walk.referrers(touched, contents, lambda i: (order.get(i, len(order)), i))}
    clause_of = {i: v['clause'] for i, v in {**new_side, **old_side}.items()}
    flips = [(c, (c['old'] or {}).get('label'), (c['new'] or {}).get('label')) for c in numbered if c['kind'] in (*CHANGED, 'removed', 'added')]
    terms = case_check._Terms(vocabulary, states)
    affected, unaffected, unsure, blind = [], [], [], {}
    for case in cases:
        old_trace, old_models = _walk(case['steps'], terms, old_side)
        new_trace, new_models = _walk(case['steps'], terms, new_side)
        frames, still = old_trace.frames + new_trace.frames, old_trace.still()

        def on(side, label):
            return [i for i, v in side.items() if label is not None and v['clause'] == label]
        cited, why = [], []
        for given in case['requirements']:
            rid = rule_items.resolve_id(given) if _fold(given).startswith(rule_items.RULE_PREFIX) else None
            label = _fold(old_side[rid]['clause']) if rid in old_side else _fold(given)
            if label not in old_labels:
                why.append({'kind': 'unknown', 'clause': given})
                continue
            cited.append(label)
            change = by_old.get(label)
            if change is None:
                continue
            was_label, now_label = change['old']['label'], (change['new'] or {}).get('label')
            if change['kind'] == 'renumber':
                why.append({'kind': 'renumbered', 'clause': was_label, 'to': now_label})
            elif change['kind'] == 'removed':
                why.append({'kind': 'removed', 'clause': was_label})
            elif now_label in unread:   # its new words are read by no item: it cannot be told apart, so it is looked at
                why.append({'kind': 'changed', 'clause': was_label, 'change': change['kind'], 'unread': True})
            else:
                olds, news = on(old_side, was_label), on(new_side, now_label)
                was, now = _status(old_trace, olds), _status(new_trace, news)
                sets = (was is True or now is True) and _sets(old_side, olds) != _sets(new_side, news)   # it holds, and gives something else now
                if sets or (was is True) != (now is True) or _moved(_conditions(old_models, olds, frames, still), _conditions(new_models, news, frames, still), frames):
                    why.append({'kind': 'changed', 'clause': was_label, 'change': change['kind'], 'sets': sets})
        for i, v in old_side.items():   # a cited item that reads a changed or removed one, and held here: what it held on may be gone
            if _fold(v['clause']) in cited and i in reached and (i in old_trace.ever or old_trace.truth.get(i) is True):
                chain, at = [v['clause']], reached[i]
                while at is not None:
                    chain.append(clause_of.get(at['of'], at['of']))
                    at = reached.get(at['of'])
                why.append({'kind': 'reference', 'clause': v['clause'], 'via': chain[1:]})
        for change, was_label, now_label in flips:
            if was_label is not None and _fold(was_label) in cited:
                continue
            was = _status(old_trace, on(old_side, was_label)) if was_label is not None else False
            if now_label in unread:
                if was is True:   # the old reading held here, and nothing reads the new words: what the case rests on cannot be told
                    blind.setdefault(now_label, []).append(case['id'])
                    why.append({'kind': 'unread', 'clause': now_label, 'change': change['kind']})
                continue
            now = _status(new_trace, on(new_side, now_label)) if now_label is not None else False
            sets = was is True and now is True and _sets(old_side, on(old_side, was_label)) != _sets(new_side, on(new_side, now_label))
            if (was is True) != (now is True) or sets:   # it holds on one side only, or on both giving something else: what it gives differs between versions
                why.append({'kind': 'flip', 'clause': was_label or now_label, 'change': change['kind'], 'was': was, 'now': now, 'sets': sets})
        kinds = {w['kind'] for w in why}
        if cited and all((by_old.get(c) or {}).get('kind') == 'removed' for c in cited):
            label = 'obsolete'
        elif kinds & {'changed', 'removed', 'reference'}:
            label = 'expectation_may_change'
        elif 'flip' in kinds:
            label = 'silent_flip'
        elif 'unread' in kinds:   # D24: fail toward the reader looking again, never "unaffected" on what the code cannot read
            clauses = [w['clause'] for w in why if w['kind'] == 'unread']
            unsure.append({'id': case['id'], 'purpose': case['purpose'], 'requirements': case['requirements'], 'why': why,
                           'says': {'en': f"Can't tell: clause {', '.join(clauses)} changed in a way OntoPoc can't read; check by hand",
                                    'zh': f"说不准：条款 {'、'.join(clauses)} 的改动 OntoPoc 读不出来；请人工核对"}})
            continue
        elif 'renumbered' in kinds:
            label = 'renumber_only'
        else:
            unaffected.append(case['id'])
            continue
        affected.append({'id': case['id'], 'purpose': case['purpose'], 'requirements': case['requirements'], 'label': label, 'why': why})
    rank = {label: n for n, label in enumerate(LABELS)}
    affected.sort(key=lambda a: rank[a['label']])   # a stable sort keeps the set's own order within each label
    counts = {label: sum(a['label'] == label for a in affected) for label in LABELS}
    return {'changes': [change_walk._shown_change(c) for c in numbered], 'cases': len(cases),
            'counts': {'affected': len(affected), 'cannot_tell': len(unsure), 'unaffected': len(unaffected), 'of': len(cases), **counts},
            'affected': affected, 'cannot_tell': unsure, 'unaffected': unaffected,
            'unread': [{'clause': label, 'held_in': blind.get(label, [])} for label in unread]}


# --- in the workspace -----------------------------------------------------------------------------------------------------------------------------------

def _version_named(cases: list[dict]) -> int | None:
    """The version of the document the cases say they were written for: the one most of them name (the first named, on a tie); None when none names one."""
    from ontology_poc_generator import case_check
    named = [int(m[1]) for c in cases if (m := case_check._VERSION.fullmatch(c['version'] or ''))]
    return max(dict.fromkeys(named), key=named.count) if named else None


def change_reach(conn, user: dict | None, document, cases_name) -> dict:
    """GET /api/workspace/case-check/change-reach?document=<id>&cases=<dataset>: the reach of the document's current text over the cases, from the version
    the cases were written for. For a builder or admin whom no rule limits (as the case check), over the rule items they may see. Nothing is written."""
    from ontology_poc_generator import case_check
    from ontology_poc_generator.grammars import plain
    case_check._may(conn, user)
    doc = element_row(conn, document) if isinstance(document, str) and document.startswith(document_answers.DOCUMENT_PREFIX) else None
    if not document_answers.may_read(conn, user, doc):
        case_check._refuse('没有这份文档', 'There is no such document', 404)
    dataset = case_check._dataset(conn, cases_name, ('用例', 'cases'))
    run = case_check.latest(conn, user, doc['element_id']).get('run') or {}
    columns = run.get('columns') if run.get('cases_dataset') == dataset['name'] and run.get('columns') else plain.COLUMNS
    cases = case_check._read_rows(conn, dataset, plain.read_case, columns, case_check.MAX_CASES, ('用例', 'cases'))
    now_sha = _content(doc).get('sha256')
    now_n = document_answers.version_number(conn, doc['element_id'], now_sha)
    from_n = _version_named(cases)
    found = conn.execute('SELECT sha256 FROM doc_passage_kept WHERE element_id = ? AND n = ? LIMIT 1', (doc['element_id'], from_n)).fetchone() if from_n is not None else None
    if found is None:
        case_check._refuse(f'用例没写是给文档哪一版写的，或那一版没有留着（第 {from_n} 版）：比不了', f'The cases do not name a version of the document that is kept (version {from_n}), so there is nothing to compare', 409)
    old_passages = document_answers.version_passages(conn, doc['element_id'], found[0]) or []
    new_passages = document_answers._passages(conn, doc['element_id'])
    items = case_check._items(conn, user, doc['element_id'])
    old_items = {i: v for i, v in items.items() if v['content'].get('sha256') == found[0]}
    cur_items = {i: v for i, v in items.items() if v['content'].get('sha256') == now_sha and found[0] != now_sha}
    basis = next(iter(items.values()))['content'] if items else None
    vocabulary, states, _ = rule_items._basis(conn, basis, {}) if basis else (None, None, None)
    if vocabulary is None:
        case_check._refuse('这份文档上还没有能读的规则条目', 'The document has no rule items that can be read yet', 409)
    out = reach(cases, old_passages, new_passages, old_items, cur_items, vocabulary, states)
    drafted = {'drafted_by_model': True} if drafted_by_model(dataset.get('origin')) else \
        {'model_written': True} if version_model_written(conn, dataset['name'], dataset['version']) else {}   # cases the case drafter wrote, or a person's version that keeps its words
    return {**drafted, 'document': {'id': doc['element_id'], 'name': _content(doc)['name'], 'state': doc['state']}, 'from': {'n': from_n}, 'to': {'n': now_n},
            'cases_dataset': dataset['name'], 'cases_version': dataset['version'], **out,
            'note': tr('这里只列出和排序；新版本照样把引用这份文档的每条规则条目退回再看（D24），不会因为这里没列就留着确认',
                       'This lists and orders only: every rule item citing the document still went back for another look (D24); nothing stays confirmed because it is not listed here')}
