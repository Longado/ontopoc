"""The question queue (D30): one list of the judgement calls a requirement document's rule items and an imported case set leave open, each owned and ruled on
by a person, with a record of who decided what, when and why.

Not the list of questions we need (needed_questions: the Q&A regression list). No model is asked anywhere here: every question is found by code, from what
the workspace already holds, and none is stored until a person rules on it.

Where questions come from (SOURCES), each read from what already finds it:
  reading     a clause written as two to four readings, none picked yet (rule_items: readings, choose)
  reference   a rule item that refers or links to an item whose clause the document's latest version no longer has (change_walk.walk: referrers at depth 1
              of a touched item whose clause was removed or cannot be found; R9.1, reading R4.1, in version 2)
  conflict    two state rules that set one output (or reach two states) to two values in one world, as far as their conditions can be read: an all-group of
              values, value sets, scopes, thresholds and negated values, and each branch of an any-group alone (change_walk._constraints, _together;
              R3.1 and R3.2 on the inlet valve below 10 %, R11.1's Fault and R2.3's Maintenance). The rule items read are those that speak for the document's
              current text: an item a new version sent back because its clause changed or went is left out until it is proposed again. Not found yet:
              conflicts that involve a timer (a condition held for a time), an event rule (a change from one value to another) or a latch; these
              wait for a person (R2.3/R4.1, R3.1/R10.1, R3.2/R5.1 and R3.2/R9.1 on the fixture are of this kind)
  case_check  the latest case check on the document (case_check.latest): every expected value against a rule (contradicts_rule, an error), and every
              conflict note between rules that no conflict above already holds (a conflict note on a pair above adds its cases to that question), an
              event that undoes another rule's write among them (R9.2 reopening the valve R5.1's leak shut: the two rules are named, never settled by
              who wrote last). When the set checked is one the model drafted (case_drafter), also every case it fails on an error (fix the case, or drop
              it: nobody wrote it but the model), every case that needs a look for D37's reason or for want of a run with its setup (fix, keep or
              drop) and every rule item with a required check no case covers, the order of results aside (draft more, or
              not needed); a set written elsewhere keeps these on the case check's own page, with its author
  no_form     a rule item whose sentence fits no form of the catalogue (rule_items: a form the catalogue does not hold, or no_form; a person's or the rule
              drafter's), among the items that speak for the document's current text: how to read it is a person's call, and no form is invented for it
              (R12.2's hysteresis band on the fixture). Its options: a person writes it in the catalogue's forms (proposing the item again, which ends the
              question), or it is not a rule item at all

Each question has a stable id (its source and what it is about), the clauses, rule items and case ids involved, one plain sentence in English and in
Chinese, the options where they are known (the readings; the two values; whether the case or the rule item is wrong; what a reference now means), an owner (the
person who confirmed the document, unless a builder named another; either only while they are an enabled builder or admin, who can rule: otherwise
no owner, and the question is every builder's) and a status: open, ruled, or superseded (ruled once, and no longer raised).

A ruling records who, when, the option and a one-line reason, and is read back after it is written (D-3). A two-reading question is ruled through choose, so
the person who picks a reading is its proposer and, while two-person confirmation is on, does not also confirm it (D22.5): the queue never confirms an item.
A ruling stands on what it read (its basis: the document's version, and every rule item named, a picked reading apart; for a case check question the case
set's version too): when any of it moves, the question is open again, saying why (as D24 sends a rule item back).

Who sees what (D-2): a question is shown only to a person who may read its document and see every rule item it names (rule_items.visible), and a case check
question only to a builder or admin whom no rule limits (as the case check itself). Ruling, and naming an owner, is a builder's."""
from __future__ import annotations

import hashlib
import json

from ontology_poc_generator import case_check, case_drafter, change_walk, document_answers, rule_items
from ontology_poc_generator.lang import speaking, tr
from ontology_poc_generator.object_types import _content, element_row
from ontology_poc_generator.workspace_store import log_write, now_text

SOURCES = ('reading', 'reference', 'conflict', 'case_check', 'no_form')
STATUSES = ('open', 'ruled', 'superseded')
KINDS = ('ruling', 'owner')   # what a record holds: a ruling, or an owner named
MAX_REASON = 200
KIND_ZH = {'wrong_version': '版本不对', 'requirement_not_exercised': '需求没有被执行到', 'unreadable': '读不了', 'value_never_seen': '值没见过',
           'negative_cannot_fail': '反例不会失败', 'positive_cannot_fail': '正例不会失败', 'effect_not_asserted': '结果没有断言', 'order_not_checked': '顺序没有核对',
           'contradicts_rule': '预期值和规则相反', 'purpose_terms_differ': '目的写的词和值不同', 'rests_on_default': '靠默认值'}   # the case check page's words
REFERENCE_OPTIONS = ('void', 'keep_old')
CASE_OPTIONS = ('case', 'rule')
CHOSEN_FIELDS = ('kind', 'start', 'when', 'then', 'links', 'questions', 'chosen')   # what choose writes: a picked reading is the ruling, not its basis
_TABLE = '''CREATE TABLE IF NOT EXISTS question_record (
    id INTEGER PRIMARY KEY AUTOINCREMENT, question TEXT NOT NULL, document TEXT NOT NULL, kind TEXT NOT NULL, basis TEXT, basis_json TEXT, option TEXT,
    reason TEXT, owner TEXT, by_name TEXT, by_user_id INTEGER, at TEXT NOT NULL, snapshot_json TEXT NOT NULL)'''
_FIELDS = ('question', 'document', 'kind', 'basis', 'basis_json', 'option', 'reason', 'owner', 'by_name', 'by_user_id', 'at', 'snapshot_json')


class QuestionRefused(ValueError):
    """A question-queue request that cannot be served: str() says why, in the asker's language; `status` is the HTTP status."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def _refuse(zh: str, en: str, status: int = 400):
    raise QuestionRefused(tr(zh, en), status)


def _both(fn) -> dict:
    """A sentence in both languages: {'en', 'zh'}."""
    out = {}
    for code in ('en', 'zh'):
        with speaking(code):
            out[code] = fn()
    return out


def _hash(value, n: int = 16) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode('utf-8')).hexdigest()[:n]


def _qid(*parts) -> str:
    return 'q:' + _hash(list(parts), 12)


def _list(xs) -> str:
    return ', '.join(str(x) for x in xs)


# --- conflicts between rule items (pure) ---------------------------------------------------------------------------------------------------------------

def _results(content: dict) -> list[dict]:
    then = content.get('then') or {}
    return then.get('results', []) if isinstance(then, dict) else then


def _outputs(content: dict, state_term: str | None) -> dict[str, str]:
    """{term: value} an item sets (set), and the state it reaches as {the state term: the state's name}."""
    out = {}
    for r in _results(content):
        if r['form'] == 'set':
            out[r['term']] = str(r['to'])
        elif r['form'] == 'reach' and state_term:
            out[state_term] = r['state']
    return out


def _branches(content: dict) -> list[tuple[dict, dict | None]]:
    """(constraints, the branch: a condition or a group, None for no condition) for each way the item's conditions can hold that can be read: its all-group as
    one, or each member of an any-group alone; none when nothing can be read."""
    when = content.get('when')
    if when is None:
        return [({}, None)]
    if 'any' in when:
        out = []
        for m in when['any']:
            found = change_walk._constraints({'when': m if 'all' in m else {'all': [m]}}) if 'any' not in m else None
            if found is not None:
                out.append((found, m))
        return out
    found = change_walk._constraints(content)
    return [] if found is None else [(found, when)]


def conflicts(items: dict[str, dict], states: dict | None) -> list[dict]:
    """[{'items': [a, b], 'term', 'values': [a's, b's], 'branches': [[a's branch or None, b's branch or None], ...]}]: two state rules that set one output to two
    values (or reach two states), from compatible start states, when their conditions can hold together, as far as they can be read. `items`: {id: content}
    in the document's order."""
    state_terms = (states or {}).get('terms') or []
    state_term = state_terms[0] if len(state_terms) == 1 else None
    readable = {i: (c, _branches(c), _outputs(c, state_term)) for i, c in items.items() if c.get('kind') == 'state' and c.get('then')}
    ids = [i for i, (_, branches, outputs) in readable.items() if branches and outputs]
    out = []
    for n, a in enumerate(ids):
        for b in ids[n + 1:]:
            (ca, branches_a, outs_a), (cb, branches_b, outs_b) = readable[a], readable[b]
            if ca.get('start') and cb.get('start') and ca['start'] != cb['start']:
                continue
            for term in sorted(set(outs_a) & set(outs_b)):
                if outs_a[term] == outs_b[term]:
                    continue
                where = [[ma, mb] for xa, ma in branches_a for xb, mb in branches_b if change_walk._together(xa, xb)]
                if where:
                    out.append({'items': [a, b], 'term': term, 'values': [outs_a[term], outs_b[term]], 'branches': where})
    return out


# --- the questions, found ---------------------------------------------------------------------------------------------------------------------------------

def _rulers(conn) -> set[str]:
    """Who can rule now: an enabled builder or admin (each may read every document, as document_answers.may_read says), by name."""
    return {name for (name,) in conn.execute("SELECT display_name FROM user WHERE disabled = 0 AND role IN ('builder', 'admin')")}


def _owner(conn, doc: dict) -> str | None:
    """Who confirmed the document (its current version, else the last one confirmed), while they can rule; None (no owner: every builder's) otherwise."""
    if doc['state'] == 'confirmed' and doc['confirmed_by']:
        name = doc['confirmed_by']
    else:
        found = conn.execute('SELECT confirmed_by FROM confirmation WHERE element_id = ? ORDER BY id DESC LIMIT 1', (doc['element_id'],)).fetchone()
        name = found[0] if found else None
    return name if name in _rulers(conn) else None


def _fingerprint(content: dict, reading: bool = False) -> str:
    return _hash({k: v for k, v in content.items() if not (reading and k in CHOSEN_FIELDS)})


def _items_of(conn, user, doc: dict) -> dict[str, dict]:
    """The rule items on the document this person may see, in its order: {id: row}."""
    rows = [element_row(conn, e) for (e,) in conn.execute("SELECT element_id FROM element_state WHERE element_id LIKE 'reqrule:%' ORDER BY element_id").fetchall()]
    rows = sorted((r for r in rows if r is not None and _content(r)['document'] == doc['element_id'] and r['state'] != 'rejected' and rule_items.visible(conn, r, user)),
                  key=rule_items._order)
    return {r['element_id']: r for r in rows}


def _case_run(conn, user, doc: dict) -> dict | None:
    """The latest case check on the document, when this person may see it (a builder or admin whom no rule limits); None otherwise."""
    if not rule_items._builder(user) or case_check._limited(conn, user):
        return None
    try:
        return case_check.latest(conn, user, doc['element_id']).get('run')
    except case_check.CaseCheckRefused:
        return None


def _found(conn, user, doc: dict) -> list[dict]:
    """Every question the document raises now, as this person may see it, before rulings are read: each with its id, source, clauses, items, cases, sentence,
    options and basis parts."""
    rows = _items_of(conn, user, doc)
    if not rows:
        return []
    contents = {i: _content(r) for i, r in rows.items()}
    clause = {i: c.get('clause') or i for i, c in contents.items()}
    _, states, _ = rule_items._basis(conn, next(iter(contents.values())), {})
    doc_sha = _content(doc).get('sha256')
    head = {'document': {'id': doc['element_id'], 'name': _content(doc)['name'], 'sha': doc_sha,
                         'n': document_answers.version_number(conn, doc['element_id'], doc_sha)}}
    run = _case_run(conn, user, doc)
    if run is not None and run.get('document_version') != head['document']['n']:
        run = None   # questions come from the current version only: a run on an older one raises none (_rerun says to run it again)
    verdicts = (run or {}).get('verdicts') or []
    by_clause: dict[str, list[str]] = {}
    for i, c in clause.items():
        by_clause.setdefault(c, []).append(i)

    def citing(clauses) -> list[str]:
        wanted = {rule_items._fold(c) for c in clauses}
        return [v['id'] for v in verdicts if any(rule_items._fold(r) in wanted for r in v['requirements'])]
    out = []

    def add(source, key, items, clauses, cases, statement, options, reading=False, extra=None):
        parts = {**head['document'], 'items': {i: _fingerprint(contents[i], reading and n == 0) for n, i in enumerate(items)}}   # a reading question: its own item first
        if source == 'case_check' and run:
            parts['cases'] = [run['cases_dataset'], run['cases_version']]
        out.append({'id': _qid(source, doc['element_id'], *key), 'source': source, 'items': list(items), 'clauses': list(dict.fromkeys(clauses)), 'cases': list(dict.fromkeys(cases)),
                    'statement': statement, 'options': options, 'parts': parts, **(extra or {})})
    # readings; and the items on the same clause that read it a way none of the readings does (R1.3 stored without Priming, both readings with it)
    said = ('kind', 'start', 'when', 'then', 'links')
    for i, c in contents.items():
        if not c.get('readings'):
            continue
        ways = [{k: r.get(k) for k in said} for r in c['readings']]
        others = [j for j, d in contents.items() if j != i and clause[j] == clause[i] and not d.get('readings') and d.get('then') is not None
                  and {k: d.get(k) for k in said} not in ways]
        options = [{'key': str(n), 'says': _both(lambda r=r: rule_items.says(r, states))} for n, r in enumerate(c['readings'])]

        def stated(i=i, c=c, others=others):
            lead = tr(f'{clause[i]} 写成了 {len(c["readings"])} 种读法：文档指的是哪一种？（原文：“{c["quote"]}”）',
                      f'{clause[i]} is written {len(c["readings"])} ways: which one does the document mean? (it says: "{c["quote"]}")')
            if others:
                lead += tr(f' 同一条款上的 {_list(others)} 的读法和这几种都不一样：{"；".join(rule_items.says(contents[j], states) for j in others)}',
                           f' {_list(others)}, on the same clause, reads it a way none of these does: {"; ".join(rule_items.says(contents[j], states) for j in others)}')
            return lead
        add('reading', [i, *others], [i, *others], [clause[i]], citing([clause[i]]), _both(stated), options, reading=True,
            extra={'chosen': c.get('chosen'), 'item_version': rows[i]['version'], 'differs': others})
    # references to a clause the latest version no longer has; and which items still speak for the current text
    walked = change_walk.walk(conn, user, doc['element_id'], packets=False)
    gone = {t['id'] for t in walked['touched'] if t['change'] in ('removed', 'unmatched')}
    left_out = {t['id'] for t in walked['touched'] if t['label'] == 'clause_changed'}
    for r in walked['referrers']:
        if r['depth'] != 1 or r['of'] not in gone or r['id'] not in contents or r['of'] not in contents:
            continue
        x, y = r['id'], r['of']
        after = [s['id'] for s in walked['referrers'] if s['of'] == x]
        old = contents[y]
        n = head['document']['n']
        options = [{'key': 'void', 'says': _both(lambda: tr(f'{clause[x]} 不再适用：它永远不会成立', f'{clause[x]} no longer applies: it never holds'))},
                   {'key': 'keep_old', 'says': _both(lambda: tr(f'{clause[x]} 把 {clause[y]} 原来的条件当作自己的：{rule_items.says(old, states)}',
                                                                f'{clause[x]} keeps {clause[y]}\'s old conditions as its own: {rule_items.says(old, states)}'))}]
        add('reference', [x, y], [x, y], [clause[x], clause[y]], citing([clause[x], *[clause[a] for a in after if a in clause]]),
            _both(lambda: tr(f'{clause[x]} 引用的 {clause[y]} 在第 {n} 版里已经没有了：{clause[x]} 还适用吗？按什么条件？',
                             f'{clause[x]} refers to {clause[y]}, which version {n} no longer has: does {clause[x]} still apply, and on what conditions?')),
            options)
    # sentences that fit no form, among the items that speak for the current text
    for i, c in contents.items():
        if i in left_out or c.get('then') is not None or c.get('readings'):
            continue
        q = next((q for q in c.get('questions') or [] if q['kind'] == 'no_form'), {'forms': []})
        options = [{'key': 'write', 'says': _both(lambda i=i: tr(f'由人按目录里的形式重写 {clause[i]}（重新提出这一条）', f'A person writes {clause[i]} in forms of the catalogue (proposing the item again)'))},
                   {'key': 'not_a_rule', 'says': _both(lambda i=i: tr(f'{clause[i]} 不是要写成规则条目的句子', f'{clause[i]} is not a sentence to write as a rule item'))}]
        add('no_form', [i], [i], [clause[i]], citing([clause[i]]),
            _both(lambda i=i, c=c, q=q: tr(f'{clause[i]} 写不进目录里的任何形式{"（" + "、".join(q["forms"]) + "）" if q.get("forms") else ""}：怎么读由人决定，不新造形式。（原文：“{c["quote"]}”）',
                                           f'{clause[i]} fits no form of the catalogue{" (" + ", ".join(q["forms"]) + ")" if q.get("forms") else ""}: how to read it is a person\'s call; no form is invented. (it says: "{c["quote"]}")')),
            options)
    # conflicts between the items that speak for the current text
    speaking_now = {i: c for i, c in contents.items() if i not in left_out and c.get('then') is not None}
    pairs = conflicts(speaking_now, states)
    pair_questions = {}
    for p in pairs:
        a, b = p['items']

        def where(p=p):
            said = []
            for ma, mb in p['branches']:
                parts = [rule_items._says_guard(m, states) for m in (ma, mb) if m is not None]
                said.append(tr(' 且 ', ' and ').join(parts) if parts else tr('它们的条件都成立', 'both their conditions hold'))
            return tr('；或 ', '; or ').join(dict.fromkeys(said))
        options = [{'key': k, 'says': _both(lambda i=i, v=v: tr(f'{clause[i]} 优先：{p["term"]}={v}', f'{clause[i]} wins: {p["term"]}={v}'))}
                   for k, i, v in (('a', a, p['values'][0]), ('b', b, p['values'][1]))]
        cases = []
        add('conflict', [a, b, p['term']], [a, b], [clause[a], clause[b]], cases,
            _both(lambda: tr(f'{clause[a]} 和 {clause[b]} 在同一情形下把 {p["term"]} 定成两个值（{p["values"][0]} 和 {p["values"][1]}），情形是：{where()}。哪一条优先？',
                             f'{clause[a]} and {clause[b]} set {p["term"]} to two values ({p["values"][0]} and {p["values"][1]}) in one world: {where()}. Which one holds there?')),
            options)
        pair_questions[(frozenset((clause[a], clause[b])), p['term'])] = out[-1]
    # the latest case check: expected values against a rule, and conflict notes
    grouped: dict = {}
    for v in verdicts:
        agrees = next((c for c in v['checks'] if c['check'] == 'agrees'), None)
        if agrees is None:
            continue
        for c in agrees['facts'].get('contradicts', []):
            key = ('contradicts', c['cell'], json.dumps(c['gives'], sort_keys=True))
            grouped.setdefault(key, {'kind': 'contradicts', 'fact': c, 'cases': []})['cases'].append(v['id'])
        for c in agrees['facts'].get('conflicts', []):
            plain = [g for g in c['gives'] if not g.get('undecided') and not g.get('latch')]
            named = frozenset(x for g in plain for x in g['items'])
            term = c['term']
            if len(c['gives']) == 2 and len(plain) == 2 and (named, term) in pair_questions:
                pair_questions[(named, term)]['cases'].append(v['id'])
                continue
            key = ('conflict', term, json.dumps(c['gives'], sort_keys=True))
            grouped.setdefault(key, {'kind': 'conflict', 'fact': c, 'cases': []})['cases'].append(v['id'])
    for key, g in grouped.items():
        fact = g['fact']
        named = list(dict.fromkeys(x for gv in fact['gives'] for x in gv['items']))
        ids = [i for c in named for i in by_clause.get(c, [])]
        if len(ids) < len(named):   # a clause the reader cannot see now: fail closed
            continue
        cases = g['cases']
        if g['kind'] == 'contradicts':
            statement = _both(lambda: tr(f'{_list(cases)} 预期 {fact["cell"]}，但{"、".join(case_check._gives(x) for x in fact["gives"])}：错的是用例，还是规则条目？',
                                         f'{_list(cases)} expect {fact["cell"]}, but {"; ".join(case_check._gives(x) for x in fact["gives"])}: is the case wrong, or the rule item?'))
            options = [{'key': 'case', 'says': _both(lambda: tr(f'用例错了：应该预期 {_list(named)} 给出的值', f'The case is wrong: it should expect what {_list(named)} give'))},
                       {'key': 'rule', 'says': _both(lambda: tr(f'规则条目错了：用例对文档的理解是对的（{_list(named)} 要改）', f'The rule item is wrong: the case reads the document right ({_list(named)} to change)'))}]
        else:
            statement = _both(lambda: tr(f'{_list(cases)} 里要看一下的冲突：{"、".join(case_check._gives(x) for x in fact["gives"])}。这里哪个成立？',
                                         f'A conflict to look at in {_list(cases)}: {"; ".join(case_check._gives(x) for x in fact["gives"])}. Which holds there?'))
            options = [{'key': str(n), 'says': _both(lambda x=x: tr(f'{_list(x["items"])}：{x["value"]}', f'{_list(x["items"])}: {x["value"]}'))} for n, x in enumerate(fact['gives'])]
        add('case_check', list(key), ids, named, cases, statement, options, extra={'check': 'contradicts_rule' if g['kind'] == 'contradicts' else 'conflict_note',
                                                                                      'run_moved': bool(run.get('moved'))})
    made = case_drafter.drafted(conn, run['cases_dataset'], run['cases_version']) if run is not None else None
    if made is not None:
        _drafted(run, verdicts, contents, clause, by_clause, add, made['asked'])
    return out


def _kinds(kinds: list[str]) -> str:
    return tr('、'.join(KIND_ZH.get(k, k) for k in kinds), ', '.join(k.replace('_', ' ') for k in kinds))


def _drafted(run: dict, verdicts: list[dict], contents: dict, clause: dict, by_clause: dict, add, asked: list[str]) -> None:
    """The questions a set the model drafted raises (case_drafter): every case that fails on an error other than an expected value against a rule (asked above),
    every case that needs a look for D37's reason or for want of a run with its setup (not for want of any run: a set drafted with no records says so),
    and every rule item on a clause it was asked to cover with a required check no case covers, the order of its results aside (no case in the plain columns
    can cover it). Each is added through `add`."""
    for v in verdicts:
        looks = [n for n in v.get('no_runs', []) if n.get('why') in ('may_not_fail', 'undone') or n.get('setup')]
        if v['verdict'] == 'needs_runs' and looks:
            # a case that needs a look for a reason a run would not settle (D37: a positive that may not be able to fail), or no run with its setup:
            # what a person should look at (review of 99af8df8: these were errors, and questions, before)
            named = [c for c in dict.fromkeys(v['requirements']) if c in by_clause]
            ids = [i for c in named for i in by_clause[c]]
            options = [{'key': 'fix', 'says': _both(lambda v=v: tr(f'留下 {v["id"]}，由人改好', f'Keep {v["id"]} and a person fixes it'))},
                       {'key': 'keep', 'says': _both(lambda v=v: tr(f'{v["id"]} 这样就对', f'{v["id"]} is right as it is'))},
                       {'key': 'drop', 'says': _both(lambda v=v: tr(f'删掉 {v["id"]}', f'Drop {v["id"]}'))}]
            add('case_check', ['drafted_case_look', v['id']], ids, named, [v['id']],
                _both(lambda v=v, looks=looks: tr(f'AI 起草的用例 {v["id"]} 要看一眼：{"；".join(case_check._no_runs_says(n) for n in looks)}。改好它、留着，还是删掉？',
                                                  f'{v["id"]}, a case the AI drafted, needs a look: {"; ".join(case_check._no_runs_says(n) for n in looks)}. Fix it, keep it, or drop it?')),
                options, extra={'check': 'drafted_case_look', 'run_moved': bool(run.get('moved'))})
            continue
        if v['verdict'] != 'fails':
            continue
        kinds = list(dict.fromkeys(c['kind'] for c in v['checks'] if c.get('severity') == 'error' and c['check'] != 'agrees'))
        if not kinds:
            continue
        named = [c for c in dict.fromkeys(v['requirements']) if c in by_clause]
        ids = [i for c in named for i in by_clause[c]]
        options = [{'key': 'fix', 'says': _both(lambda v=v: tr(f'留下 {v["id"]}，由人改好', f'Keep {v["id"]} and a person fixes it'))},
                   {'key': 'drop', 'says': _both(lambda v=v: tr(f'删掉 {v["id"]}', f'Drop {v["id"]}'))}]
        add('case_check', ['drafted_case', v['id']], ids, named, [v['id']],
            _both(lambda v=v, kinds=kinds: tr(f'AI 起草的用例 {v["id"]} 没通过用例核对（{_kinds(kinds)}）：改好它，还是删掉？',
                                              f'{v["id"]}, a case the AI drafted, fails the case check ({_kinds(kinds)}): fix it, or drop it?')),
            options, extra={'check': 'drafted_case_error', 'run_moved': bool(run.get('moved'))})
    missing: dict[str, list[str]] = {}
    for m in run['omissions']['missing']:
        if m['check'] != 'order' and m['item'] in contents and clause[m['item']] in asked:   # an item the reader cannot see raises nothing (fail closed)
            missing.setdefault(m['item'], []).append(m['check'])
    for item, checks in missing.items():
        said = lambda checks=checks: '; '.join(tr('正例', 'the positive case') if k == 'positive' else tr(f'条件 {k} 的反例', f'a negative case for condition {k}') for k in checks)
        options = [{'key': 'draft_more', 'says': _both(lambda item=item: tr(f'为 {clause[item]} 再起草用例', f'Draft more cases for {clause[item]}'))},
                   {'key': 'not_needed', 'says': _both(lambda item=item: tr(f'{clause[item]} 不需要这些用例', f'{clause[item]} does not need these cases'))}]
        add('case_check', ['drafted_omission', item], [item], [clause[item]], [],
            _both(lambda item=item, said=said: tr(f'AI 起草的用例没有覆盖 {clause[item]} 的这些必需检查：{said()}。再起草，还是不需要？',
                                                  f'No case the AI drafted covers these required checks of {clause[item]}: {said()}. Draft more, or not needed?')),
            options, extra={'check': 'drafted_omission', 'run_moved': bool(run.get('moved'))})


# --- rulings ----------------------------------------------------------------------------------------------------------------------------------------------

def _table(conn) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'question_record'").fetchone() is not None


def _records(conn, document: str) -> dict[str, dict]:
    """{question: {'ruling': the latest ruling or None, 'owner': the latest owner named or None, 'snapshot'}} on the document."""
    out: dict = {}
    if not _table(conn):
        return out
    for r in conn.execute(f'SELECT id, {", ".join(_FIELDS)} FROM question_record WHERE document = ? ORDER BY id', (document,)).fetchall():
        r = dict(zip(('id', *_FIELDS), r))
        slot = out.setdefault(r['question'], {'ruling': None, 'owner': None, 'snapshot': None})
        slot[r['kind']] = r
        slot['snapshot'] = json.loads(r['snapshot_json'])
    return out


def _basis(parts: dict) -> str:
    return _hash(parts, 24)


def _why_open(parts: dict, was: dict, clause: dict) -> dict:
    """Why a ruled question is open again: what of its basis moved, in both languages."""
    def say():
        reasons = []
        if was.get('n') != parts.get('n') or was.get('sha') != parts.get('sha'):
            reasons.append(tr(f'文档有了新版本（第 {was.get("n")} 版到第 {parts.get("n")} 版）', f'the document has a new version (version {was.get("n")} to {parts.get("n")})'))
        for i, fp in (was.get('items') or {}).items():
            if i not in parts['items']:
                reasons.append(tr(f'{clause.get(i, i)} 不在了', f'{clause.get(i, i)} is gone'))
            elif parts['items'][i] != fp:
                reasons.append(tr(f'{clause.get(i, i)} 改过了', f'{clause.get(i, i)} has changed'))
        if was.get('cases') != parts.get('cases'):
            reasons.append(tr('用例集换了版本', 'the case set has a new version'))
        text = tr('；', '; ').join(reasons) or tr('它依据的内容变了', 'what it rests on changed')
        return tr(f'裁定之后{text}：要再裁定一次', f'Since the ruling, {text}: it needs ruling again')
    return _both(say)


def _ruling_shown(r: dict) -> dict:
    return {'by': r['by_name'], 'at': r['at'], 'option': r['option'], 'reason': r['reason'], 'via': 'queue'}


def _shown(conn, q: dict, slot: dict | None, owner: str | None, rows: dict) -> dict:
    """The question as the reader sees it, with its owner, status, ruling and (when open again) why."""
    clause = {i: (_content(rows[i]).get('clause') if i in rows else None) or i for i in q['items']}
    parts = q.pop('parts')
    basis = _basis(parts)
    ruling = (slot or {}).get('ruling')
    named = (slot or {}).get('owner')
    if named and named['owner'] not in _rulers(conn):
        named = None   # a named owner who can no longer rule is no owner
    shown = {**q, 'document': {'id': parts['id'], 'name': parts['name'], 'version': parts['n']}, 'basis': basis,
             'owner': named['owner'] if named else owner, 'owner_named': named is not None, 'status': 'open', 'ruling': None, 'reopened': None}
    if q['source'] == 'reading':
        chosen, row = q['chosen'], rows[q['items'][0]]
        current = _content(row).get('sha256') == parts['sha']
        if chosen is not None and ruling and ruling['basis'] == basis and ruling['option'] == str(chosen):
            shown.update(status='ruled', ruling=_ruling_shown(ruling))
        elif chosen is not None and current and (ruling is None or ruling['basis'] == basis):   # picked through choose itself: the picker is the proposer
            shown.update(status='ruled', ruling={'by': row['proposed_by'], 'at': None, 'option': str(chosen), 'reason': None, 'via': 'choose'})
        elif ruling is not None:
            shown['reopened'] = _why_open(parts, json.loads(ruling['basis_json']), clause) if ruling['basis'] != basis else _both(
                lambda: tr('裁定之后，这一条又被改过（重新提出或选了另一种读法）：要再裁定一次', 'Since the ruling, the item was changed again (proposed again, or another reading picked): it needs ruling again'))
        elif chosen is not None:
            shown['reopened'] = _both(lambda: tr('选读法之后文档有了新版本：要再裁定一次', 'The document has a new version since a reading was picked: it needs ruling again'))
        return shown
    if ruling is not None and ruling['basis'] == basis:
        shown.update(status='ruled', ruling=_ruling_shown(ruling))
    elif ruling is not None:
        shown['reopened'] = _why_open(parts, json.loads(ruling['basis_json']), clause)
    return shown


def _documents(conn, user, document=None) -> list[dict]:
    if document is not None:
        row = element_row(conn, document) if isinstance(document, str) and document.startswith(document_answers.DOCUMENT_PREFIX) else None
        if not document_answers.may_read(conn, user, row):
            _refuse('没有这份文档', 'There is no such document', 404)
        return [row]
    found = [element_row(conn, e) for (e,) in conn.execute("SELECT element_id FROM element_state WHERE element_id LIKE 'document:%' ORDER BY element_id").fetchall()]
    return [r for r in found if r is not None and document_answers.may_read(conn, user, r)]


def _for(conn, user, doc: dict) -> tuple[list[dict], dict]:
    """(the questions of one document as the reader sees them, the superseded ones among them included; the items read)."""
    rows = _items_of(conn, user, doc)
    found = _found(conn, user, doc)
    records = _records(conn, doc['element_id'])
    owner = _owner(conn, doc)
    out = [_shown(conn, q, records.get(q['id']), owner, rows) for q in found]
    raised = {q['id'] for q in found}
    may_cases = _case_run(conn, user, doc) is not None or (rule_items._builder(user) and not case_check._limited(conn, user))
    for qid, slot in records.items():
        if qid in raised or slot['ruling'] is None:
            continue
        snap = slot['snapshot']
        if any(i not in rows for i in snap['items']) or (snap['source'] == 'case_check' and not may_cases):   # fail closed
            continue
        r = slot['ruling']
        # rebuilt from what the ruler saw, each field as this reader may see it (D-2): the items and clauses are all visible (above), the document readable
        # (_documents), the sentence and options speak of those alone; the cases come from the case check, shown only to whom may see it
        rulers = _rulers(conn)
        named = (slot['owner'] or {}).get('owner')
        owner = named if named in rulers else (snap.get('owner') if snap.get('owner') in rulers else None)
        out.append({**{k: snap[k] for k in ('id', 'source', 'items', 'clauses', 'statement', 'options')}, 'cases': snap['cases'] if may_cases else [],
                    'document': snap['document'], 'basis': None, 'owner': owner, 'owner_named': named is not None and named == owner,
                    'status': 'superseded', 'ruling': _ruling_shown(r), 'reopened': None})
    return out, rows


def _order(q: dict) -> tuple:
    return STATUSES.index(q['status']), q['owner'] or '￿', SOURCES.index(q['source'])


def _rerun(conn, user, doc: dict) -> list[dict]:
    """The document's latest case check, when it ran on an older version than the current one: it raises no question (none is counted as open) until the
    check is run again; said so, to whom may see the case check."""
    run = _case_run(conn, user, doc)
    now = document_answers.version_number(conn, doc['element_id'], _content(doc).get('sha256'))
    if run is None or run.get('document_version') == now:
        return []
    then, name = run.get('document_version'), _content(doc)['name']
    return [{'document': doc['element_id'], 'name': name, 'run_version': then, 'current_version': now, 'cases_dataset': run.get('cases_dataset'),
             'says': _both(lambda: tr(f'《{name}》：用例核对是在第 {then} 版上跑的；在第 {now} 版上再跑一次，才能看到它提出的问题',
                                      f'"{name}": The case check ran on version {then}; run it again on version {now} to see its questions'))}]


def listing(conn, user: dict | None, document=None) -> dict:
    """GET /api/workspace/questions-queue[?document=<id>]: every question this person may see, open first, then by owner; with counts by status and source."""
    questions, reruns = [], []
    for doc in _documents(conn, user, document):
        questions += _for(conn, user, doc)[0]
        reruns += _rerun(conn, user, doc)
    questions.sort(key=_order)   # a stable sort keeps each document's own order within
    counts = {s: sum(q['status'] == s for q in questions) for s in STATUSES}
    by_source = {s: sum(q['source'] == s for q in questions) for s in SOURCES}
    return {'questions': questions, 'counts': {**counts, 'of': len(questions), 'by_source': by_source}, 'reruns': reruns, 'sources': list(SOURCES),
            'statuses': list(STATUSES)}


def _write(conn, record: tuple) -> dict:
    """One record, inside the caller's transaction, read back as written (D-3)."""
    conn.execute(_TABLE)
    made = conn.execute(f'INSERT INTO question_record({", ".join(_FIELDS)}) VALUES ({", ".join("?" * len(_FIELDS))})', record).lastrowid
    back = conn.execute(f'SELECT {", ".join(_FIELDS)} FROM question_record WHERE id = ?', (made,)).fetchone()
    if back is None or tuple(back) != record:
        raise QuestionRefused(tr('裁定读回来和写进去的不一样，没有保存', 'The ruling did not read back as written, so it was not kept'), 500)
    return dict(zip(_FIELDS, back))


def rule(conn, user: dict | None, payload: dict, who: str | None) -> dict:
    """POST /api/workspace/questions-queue/rule {id, basis, option, reason} (a ruling by `who`) or {id, owner} (another owner named). A two-reading question is
    ruled through rule_items.choose, in the same transaction: the item is put forward in `who`'s name and is not confirmed here. Returns the question as it reads
    now."""
    if not rule_items._builder(user):
        _refuse('裁定问题要搭建者', 'Ruling on a question needs a builder', 403)
    extra = sorted(set(payload) - {'id', 'basis', 'option', 'reason', 'owner', 'who'})
    if extra:
        _refuse(f'没有这些字段：{"、".join(extra)}', f'No field {", ".join(extra)}')
    qid = payload.get('id')
    for doc in _documents(conn, user):
        shown, rows = _for(conn, user, doc)
        question = next((q for q in shown if q['id'] == qid), None)
        if question is not None:
            break
    else:
        _refuse('没有这个问题', 'There is no such question', 404)
    if question['status'] == 'superseded':
        _refuse('这个问题已经不再提出，不能再裁定', 'This question is no longer raised, so it cannot be ruled on', 409)
    snapshot = json.dumps({k: question[k] for k in ('id', 'source', 'items', 'clauses', 'cases', 'statement', 'options', 'document', 'owner')}, ensure_ascii=False, sort_keys=True)
    found = next(q for q in _found(conn, user, doc) if q['id'] == qid)
    if 'owner' in payload:
        if set(payload) - {'id', 'owner', 'who'}:
            _refuse('指定负责人只写 id 和 owner', 'Naming an owner takes only id and owner')
        names = [u for (u,) in conn.execute("SELECT display_name FROM user WHERE disabled = 0 AND role IN ('builder', 'admin') ORDER BY display_name")]
        if payload['owner'] not in names:
            _refuse(f'负责人要写一位搭建者或管理员的名字：{"、".join(names)}', f'The owner is a builder or an admin, by name: {", ".join(names)}')
        record = (qid, doc['element_id'], 'owner', None, None, None, None, payload['owner'], who, (user or {}).get('id'), now_text(), snapshot)
        conn.execute('BEGIN IMMEDIATE')
        try:
            _write(conn, record)
            log_write(conn, who or tr('本机', 'This machine'), f'question:{qid}', 'question_owner', {'document': doc['element_id'], 'owner': payload['owner']})
            conn.execute('COMMIT')
        except BaseException:
            conn.execute('ROLLBACK')
            raise
        return _again(conn, user, doc, qid)
    if question['source'] == 'reading' and question['status'] == 'ruled':   # picked already: a second ruling would name someone other than the picker
        _refuse(f'{question["ruling"]["by"]} 已经选了这一条的读法；要改，先把这一条退回，再重新提出',
                f'{question["ruling"]["by"]} already picked this reading; to change it, send the item back and propose it again', 409)
    if payload.get('basis') != question['basis']:
        _refuse('它在你看过之后变了，请刷新后重新看一遍', 'It changed after you looked at it. Refresh and look again', 409)
    option = payload.get('option')
    if option not in [o['key'] for o in question['options']]:
        _refuse(f'option 写这些之一：{"、".join(o["key"] for o in question["options"])}', f'option is one of {", ".join(o["key"] for o in question["options"])}')
    reason = payload.get('reason')
    if not isinstance(reason, str) or not reason.strip() or '\n' in reason.strip() or len(reason.strip()) > MAX_REASON:
        _refuse(f'理由写一行，最多 {MAX_REASON} 个字', f'The reason is one line of at most {MAX_REASON} characters')
    conn.execute('BEGIN IMMEDIATE')
    try:
        if question['source'] == 'reading':   # through choose: the picker is the proposer (D22.5); nothing is confirmed here
            item = question['items'][0]
            rule_items.choose(conn, user, {'id': item, 'version': rows[item]['version'], 'reading': int(option)}, who)
        record = (qid, doc['element_id'], 'ruling', question['basis'], json.dumps(found['parts'], ensure_ascii=False, sort_keys=True), option, reason.strip(), None, who,
                  (user or {}).get('id'), now_text(), snapshot)
        _write(conn, record)
        log_write(conn, who or tr('本机', 'This machine'), f'question:{qid}', 'question_ruled', {'document': doc['element_id'], 'option': option, 'reason': reason.strip()})
        conn.execute('COMMIT')
    except BaseException:
        if conn.in_transaction:
            conn.execute('ROLLBACK')
        raise
    return _again(conn, user, doc, qid)


def _again(conn, user, doc: dict, qid: str) -> dict:
    return next(q for q in _for(conn, user, doc)[0] if q['id'] == qid)
