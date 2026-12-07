"""Confirmation in levels (Definition A, P0.4): how far what an output rests on has been checked, so it can say so.

Three levels, computed from what is stored, never set by hand:
- drafted: the default. Anything not confirmed and not validated by use.
- validated by use: a rule item (rule_items) whose use check passed on what it says now. The use check is pure code, after unique-cause MC/DC (DO-178C's
  modified condition/decision coverage): for each condition of the item (its start state, and each condition of its groups) it finds a positive example, in
  which the conditions hold and the result follows, and a negative one, in which only that condition is made false, every other condition keeps its truth, and
  the result no longer follows. A condition with no such negative (it is always true, or another condition implies it, or a sibling decides alone) cannot fail:
  the check fails and the item stays drafted. An item with no condition, or no form, has nothing to vary: skipped, drafted.
- confirmed: confirmed by a named person, with who, when, and how: two-person, or a self-confirmation (two-person confirmation off, or one person who can
  confirm), which is labelled as such (confirmation.self_confirmed).

An output's level is the lowest over everything it reads, directly or through what those read (workspace_store.reads_now): one drafted dependency makes it
drafted; one sent back lowers it at once, as the level is read from the states as they are. When it is confirmed throughout, `how` is "self" if any
confirmation it rests on was a self-confirmation. The dependencies that hold it lower than its own level are named, only those the reader may see; the level
itself is worked out over all of them.

Two identical drafts (two items on the same clause, neither confirmed, saying the same) earn no level: each carries a "look here first" flag naming the other.
Agreement between drafts is not a check (two drafts share their default readings).

What the use check models: values of the vocabulary's terms (a value list, or points around every threshold of a range), the value just before an edge, how
long a condition has held (duration), how long since an edge (derived, timer), and whether a referenced item's conditions hold (taken as given, not expanded).
Conditions inside results (set_when, the until of a latch or a hold) are not varied. Nothing here asks a model."""
from __future__ import annotations

import itertools
import json

from ontology_poc_generator import rule_items
from ontology_poc_generator.lang import tr
from ontology_poc_generator.object_types import _content, element_row, enum_id, presented_row
from ontology_poc_generator.workspace_store import fingerprint, reads_now, record_result

LEVELS = ('drafted', 'validated_by_use', 'confirmed')   # lowest first
CHECK_TYPE = 'use_check'   # its rows in check_result: element_id the item, query its basis (USE_BASIS), samples the conditions, dataset_id the vocabulary's
UNIT_MS = {'ms': 1, 's': 1000, 'min': 60000}
MAX_COMBINATIONS = 20000   # values tried for one group of conditions that read the same things
MAX_STEPS = 100000   # partial choices tried when holding the other conditions for one condition
KEEP = 32   # examples kept for one pattern of truths
OTHER = '(another value)'   # a value of a free-text term that no condition names


# --- the use check (pure) -------------------------------------------------------------------------------------------------------------------------------

def _num(x):
    if isinstance(x, float):
        x = round(x, 6)
        return int(x) if x.is_integer() else x
    return x


def _ms(t: dict) -> float:
    return t['value'] * UNIT_MS[t['unit']]


def _short(c: dict) -> str:
    """A condition in a few neutral characters, to name what a time measures: "flow_rate>5", "start_cmd 0->1"."""
    form = c['form']
    if form == 'value':
        return f'{c["term"]}={c["equals"]}'
    if form in ('value_set', 'scope'):
        return f'{c["term"]} in {"|".join(c["one_of"])}'
    if form == 'threshold':
        return f'{c["term"]}{rule_items.OPS[c["op"]]}{_num(float(c["value"]))}'
    if form == 'relation':
        offset = c.get('offset') or 0
        return f'{c["left"]}{rule_items.OPS[c["op"]]}{c["right"]}{"" if not offset else f"{offset:+g}"}'
    if form == 'edge':
        return f'{c["term"]} {c.get("from", "*")}->{c["to"]}'
    return json.dumps(c, sort_keys=True)


def _cmp(x: float, op: str, y: float) -> bool:
    return x > y if op == 'gt' else x >= y if op == 'ge' else x < y if op == 'lt' else x <= y


class _Model:
    """An item's conditions as a tree of all/any groups over atoms, each atom a predicate over named variables with a few values each."""

    def __init__(self, item: dict, vocabulary: dict, states: dict | None):
        self.vocabulary, self.states = vocabulary, states
        state_terms = (states or {}).get('terms') or []
        self.state_var = state_terms[0] if len(state_terms) == 1 else '@state'
        self.atoms: list[tuple[str, dict]] = []
        members = []
        if item.get('start'):
            code = (states or {}).get('codes', {}).get(item['start'])
            self.atoms.append(('start', {'form': 'start', 'state': item['start'], 'code': code}))
            members.append(('atom', 0))
        if item.get('when'):
            members.append(self._node(item['when'], 'when'))
        self.tree = ('all', members)
        self.vars = [list(dict.fromkeys(self._vars(c))) for _, c in self.atoms]
        self.candidates = self._candidates()

    def _node(self, group: dict, path: str):
        how, members = next(iter(group.items()))
        out = []
        for i, m in enumerate(members):
            if isinstance(m, dict) and ('all' in m or 'any' in m):
                out.append(self._node(m, f'{path}.{i}'))
            else:
                self.atoms.append((f'{path}.{i}', m))
                out.append(('atom', len(self.atoms) - 1))
        return how, out

    def _vars(self, c: dict) -> list[str]:
        form = c['form']
        if form in ('value', 'value_set', 'scope', 'threshold'):
            return [c['term']]
        if form == 'relation':
            return [c['left'], c['right']]
        if form == 'edge':
            return [c['term'], c['term'] + '@before']
        if form == 'duration':
            return [*self._vars(c['of']), f'held_ms({_short(c["of"])})']
        if form in ('derived', 'timer'):
            return [f'since_ms({_short(c["after"])})']
        if form == 'not':
            return self._vars(c['of'])
        if form == 'refers_to':
            return [f'holds({c["item"]})']
        if form == 'start':
            return [self.state_var]
        raise AssertionError(form)

    def _walk(self, c: dict):
        yield c
        for key in ('of', 'after'):
            if isinstance(c.get(key), dict):
                yield from self._walk(c[key])

    def _info(self, term: str) -> dict:
        return self.vocabulary.get(term) or {'kind': None, 'values': None, 'range': None, 'unit': None}

    def _candidates(self) -> dict[str, list]:
        named: dict[str, list] = {}   # term -> the values conditions name, in order
        points: dict[str, set] = {}   # ranged term -> numbers conditions name
        times: dict[str, set] = {}   # held_ms / since_ms variable -> bounds (ms)
        relations = []

        def name(term, value):
            named.setdefault(term, [])
            if value not in named[term]:
                named[term].append(value)
        for _, atom in self.atoms:
            for c in self._walk(atom):
                form = c['form']
                if form == 'value':
                    name(c['term'], c['equals'])
                elif form in ('value_set', 'scope'):
                    for v in c['one_of']:
                        name(c['term'], v)
                elif form == 'edge':
                    for v in (c.get('from'), c['to']):
                        if v is not None:
                            name(c['term'], v)
                elif form == 'threshold':
                    points.setdefault(c['term'], set()).add(float(c['value']))
                elif form == 'relation':
                    relations.append(c)
                elif form == 'duration':
                    times.setdefault(f'held_ms({_short(c["of"])})', set()).add(_ms(c.get('at_least') or c.get('at_most')))
                elif form in ('derived', 'timer'):
                    times.setdefault(f'since_ms({_short(c["after"])})', set()).add(_ms(c['at_least']))
                elif form == 'start':
                    name(self.state_var, c['code'])
        out: dict[str, list] = {}
        ranged: dict[str, list] = {}
        for var in dict.fromkeys(v for vs in self.vars for v in vs):
            term = var[:-len('@before')] if var.endswith('@before') else var
            info = self._info(term)
            if var.startswith('held_ms('):
                out[var] = sorted({0.0, *(x for t in times[var] for x in (t / 2, t, t * 2))})
            elif var.startswith('since_ms('):
                out[var] = [None, *sorted({0.0, *(x for t in times[var] for x in (t / 2, t, t * 2))})]
            elif var.startswith('holds('):
                out[var] = [False, True]
            elif var == '@state':
                codes = list((self.states or {}).get('labels') or {})
                out[var] = self._some(codes, named.get(var, []))
            elif info['range'] is not None:
                ranged.setdefault(term, [])
                out[var] = ranged[term]   # filled below, shared by the term and its value before an edge
            elif info['values'] is not None:
                out[var] = self._some(info['values'], named.get(term, []))
            else:
                out[var] = [*named.get(term, []), OTHER]
        for term, filled in ranged.items():
            low, high = self._info(term)['range']
            delta = (high - low) / 1000 or 1
            found = {low, high, *(float(v) for v in named.get(term, []))}
            for p in points.get(term, ()):
                found |= {p - delta, p, p + delta}
            for r in relations:   # left against right + offset: every point of the right side, shifted, and just around it
                if r['left'] == term:
                    rl, rh = self._info(r['right'])['range']
                    for q in {rl, rh, *points.get(r['right'], ())}:
                        p = q + (r.get('offset') or 0)
                        found |= {p - delta, p, p + delta}
            filled.extend(sorted({round(x, 6) for x in found if low <= x <= high}))
        return out

    @staticmethod
    def _some(values: list, named: list) -> list:
        """The values conditions name, in the vocabulary's order, and one they do not (every value no condition names behaves the same)."""
        kept = [v for v in values if v in named]
        other = next((v for v in values if v not in named), None)
        return kept + ([other] if other is not None else [])

    def _same(self, term: str, x, v) -> bool:
        if x is None or v is None:
            return False
        if self._info(term)['range'] is not None and term != '@state':
            try:
                return abs(float(x) - float(v)) < 1e-9
            except (TypeError, ValueError):
                return False
        return str(x) == str(v)

    def holds(self, c: dict, w: dict) -> bool:
        form = c['form']
        if form == 'value':
            return self._same(c['term'], w.get(c['term']), c['equals'])
        if form in ('value_set', 'scope'):
            return any(self._same(c['term'], w.get(c['term']), v) for v in c['one_of'])
        if form == 'threshold':
            return w.get(c['term']) is not None and _cmp(float(w[c['term']]), c['op'], float(c['value']))
        if form == 'relation':
            return w.get(c['left']) is not None and w.get(c['right']) is not None and _cmp(float(w[c['left']]), c['op'], float(w[c['right']]) + (c.get('offset') or 0))
        if form == 'edge':
            now, was = w.get(c['term']), w.get(c['term'] + '@before')
            return self._same(c['term'], now, c['to']) and (self._same(c['term'], was, c['from']) if 'from' in c else not self._same(c['term'], was, c['to']))
        if form == 'duration':
            held = w.get(f'held_ms({_short(c["of"])})')
            if held is None or not self.holds(c['of'], w):
                return False
            return held >= _ms(c['at_least']) if 'at_least' in c else held <= _ms(c['at_most'])
        if form in ('derived', 'timer'):
            since = w.get(f'since_ms({_short(c["after"])})')
            return since is not None and since >= _ms(c['at_least'])
        if form == 'not':
            return not self.holds(c['of'], w)
        if form == 'refers_to':
            return bool(w.get(f'holds({c["item"]})'))
        if form == 'start':
            return c['code'] is not None and str(w.get(self.state_var)) == str(c['code'])
        raise AssertionError(form)

    def decide(self, node, truth: list):
        """The tree's value over atom truths, None while one it needs is unknown (three-valued: an all-group with one false member is false)."""
        if node[0] == 'atom':
            return truth[node[1]]
        values = [self.decide(m, truth) for m in node[1]]
        if node[0] == 'all':
            return False if False in values else None if None in values else True
        return True if True in values else None if None in values else False

    def path(self, node, atom: int, out: list) -> bool:
        """(group, the member on the way to `atom`) from the root down, into out; whether the atom is under node."""
        if node[0] == 'atom':
            return node[1] == atom
        for i, m in enumerate(node[1]):
            if self.path(m, atom, out):
                out.insert(0, (node, i))
                return True
        return False


def _components(model: _Model) -> list[list[int]]:
    """The atoms grouped so that atoms reading the same variable are together (the others are independent of them)."""
    parent = list(range(len(model.atoms)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    owner: dict[str, int] = {}
    for i, vs in enumerate(model.vars):
        for v in vs:
            if v in owner:
                parent[find(i)] = find(owner[v])
            else:
                owner[v] = i
    groups: dict[int, list[int]] = {}
    for i in range(len(model.atoms)):
        groups.setdefault(find(i), []).append(i)
    return list(groups.values())


def _patterns(model: _Model, atoms: list[int]) -> tuple[list[str], dict[tuple, list[dict]]] | None:
    """(the variables of these atoms, {truths of the atoms: up to KEEP assignments giving them}), or None when there are too many combinations to try."""
    names = list(dict.fromkeys(v for a in atoms for v in model.vars[a]))
    size = 1
    for v in names:
        size *= max(len(model.candidates[v]), 1)
    if size > MAX_COMBINATIONS:
        return None
    found: dict[tuple, list[dict]] = {}
    for values in itertools.product(*(model.candidates[v] for v in names)):
        w = dict(zip(names, values))
        pattern = tuple(model.holds(model.atoms[a][1], w) for a in atoms)
        kept = found.setdefault(pattern, [])
        if len(kept) < KEEP:
            kept.append(w)
    return names, found


def _closest(xs: list[dict], ys: list[dict]) -> tuple[dict, dict]:
    """The pair, one from each list, that agrees on the most variables: the negative changes as little as it can."""
    return max(((x, y) for x in xs for y in ys), key=lambda p: sum(p[0][k] == p[1].get(k) for k in p[0]))


def use_check(item: dict, vocabulary: dict, states: dict | None) -> dict:
    """{'status': passed | failed | skipped, 'conditions': [{'key', 'reads', 'positive', 'negative'} or {'key', 'reads', 'problem'}]} for a rule item as stored.
    `key` is where the condition stands ('start', 'when.0', 'when.1.2'); `reads` the variables it reads; positive and negative are values of every variable
    the item reads. A problem is cannot_fail (no negative keeps the others and changes the result), never_holds (it is never true) or too_many (more
    combinations than are tried)."""
    if item.get('then') is None:
        return {'status': 'skipped', 'conditions': []}
    model = _Model(item, vocabulary, states)
    if not model.atoms:
        return {'status': 'skipped', 'conditions': []}
    components = _components(model)
    where = {a: n for n, comp in enumerate(components) for a in comp}
    patterns = [_patterns(model, comp) for comp in components]
    out = []
    for target in range(len(model.atoms)):
        key, _ = model.atoms[target]
        entry = {'key': key, 'reads': model.vars[target]}
        if any(p is None for p in patterns):
            out.append({**entry, 'problem': 'too_many'})
            continue
        found = _flip(model, components, patterns, where, target)
        if isinstance(found, str):
            out.append({**entry, 'problem': found})
            continue
        positive, negative = found
        names = list(dict.fromkeys(v for vs in model.vars for v in vs))
        out.append({**entry, 'positive': {v: _num(positive[v]) for v in names}, 'negative': {v: _num(negative[v]) for v in names}})
    return {'status': 'failed' if any('problem' in c for c in out) else 'passed', 'conditions': out}


def _flip(model: _Model, components, patterns, where: dict, target: int):
    """(a positive world, a negative world) for one atom, or the problem's name."""
    home = where[target]
    comp, (_, found) = components[home], patterns[home]
    at = comp.index(target)
    if not any(p[at] for p in found):
        return 'never_holds'
    pairs = []   # (truths of the home component, positive assignment, negative assignment): only the target's truth differs
    for pattern, xs in found.items():
        if pattern[at]:
            other = pattern[:at] + (False,) + pattern[at + 1:]
            if other in found:
                pairs.append((pattern, *_closest(xs, found[other])))
    if not pairs:
        return 'cannot_fail'
    route: list = []
    model.path(model.tree, target, route)
    needs = [(m, group[0] == 'all') for group, i in route for j, m in enumerate(group[1]) if j != i]   # every sibling on the way up: true under all, false under any
    order = [home, *(n for n in range(len(components)) if n != home)]
    truth: list = [None] * len(model.atoms)
    chosen: dict[int, tuple] = {}
    steps = [0]

    def fits() -> bool:
        return all(model.decide(node, truth) in (None, need) for node, need in needs)

    def search(k: int) -> bool:
        if k == len(order):
            return True
        n = order[k]
        options = pairs if n == home else [(p, xs[0], None) for p, xs in patterns[n][1].items()]
        for option in options:
            steps[0] += 1
            if steps[0] > MAX_STEPS:
                return False
            for a, value in zip(components[n], option[0]):
                truth[a] = value
            if fits() and search(k + 1):
                chosen[n] = option
                return True
        for a in components[n]:
            truth[a] = None
        return False
    if not search(0):
        return 'too_many' if steps[0] > MAX_STEPS else 'cannot_fail'
    positive, negative = {}, {}
    for n, (_, x, y) in chosen.items():
        positive.update(x)
        negative.update(y if n == home else x)
    return positive, negative


def holds(item: dict, world: dict, vocabulary: dict, states: dict | None) -> bool:
    """Whether the item's result follows in this world (values of the variables use_check names)."""
    model = _Model(item, vocabulary, states)
    return model.decide(model.tree, [model.holds(c, world) for _, c in model.atoms]) is True


def why(problem: str) -> str:
    return {'cannot_fail': tr('找不到反例：把这一条变成不成立、其他条件不变时，结果仍然一样（它总是成立，或被别的条件蕴含，或另一条件单独就能决定）',
                              'No negative: making this one false while the others are held does not change the result (it always holds, another condition implies it, or another decides alone)'),
            'never_holds': tr('这一条从不成立：找不到正例', 'This one never holds: there is no positive'),
            'too_many': tr('组合太多，没有试完：不算通过', 'Too many combinations to try them all: not counted as passed')}[problem]


# --- in the workspace -------------------------------------------------------------------------------------------------------------------------------

def _basis_key(conn, content: dict, cache: dict) -> dict:
    """What a use check was run on: the item's words, the vocabulary's dataset version, the state map's meanings. A check run on anything else is stale."""
    _, _, dataset = rule_items._basis(conn, content, cache)
    states = content.get('states')
    meanings = element_row(conn, enum_id(states['type'], states['column'])) if states else None
    return {'content': fingerprint(json.dumps(content, ensure_ascii=False, sort_keys=True)), 'vocabulary': dataset['id'] if dataset else None,
            'states': fingerprint(meanings['content_json']) if meanings else None}


def _last(conn, element_id: str):
    return conn.execute('SELECT query, status, samples_json, checked_at FROM check_result WHERE element_id = ? AND check_type = ? ORDER BY id DESC LIMIT 1',
                        (element_id, CHECK_TYPE)).fetchone()


def record(conn, element_id: str, content: dict, cache: dict | None = None) -> None:
    """Inside the caller's transaction: the use check of the item as it reads now, kept in check_result."""
    cache = {} if cache is None else cache
    vocabulary, states, dataset = rule_items._basis(conn, content, cache)
    result = use_check(content, vocabulary, states) if vocabulary is not None else {'status': 'skipped', 'conditions': []}
    record_result(conn, element_id, dataset['id'] if dataset else None, CHECK_TYPE, json.dumps(_basis_key(conn, content, cache), sort_keys=True),
                  len(result['conditions']), sum('problem' in c for c in result['conditions']), None, result['conditions'], result['status'])


def stale(conn, row: dict, cache: dict | None = None) -> bool:
    """Whether the item has no use check on what it says now, on the vocabulary and state map as they are."""
    found = _last(conn, row['element_id'])
    return found is None or json.loads(found[0]) != _basis_key(conn, _content(row), {} if cache is None else cache)


def refresh(conn, row: dict) -> None:
    """Run the use check again when the one kept is stale (the vocabulary or the state map changed since), in a transaction of its own."""
    if not stale(conn, row):
        return
    conn.execute('BEGIN IMMEDIATE')
    try:
        record(conn, row['element_id'], _content(row))
        conn.execute('COMMIT')
    except BaseException:
        conn.execute('ROLLBACK')
        raise


def _says_at(content: dict, key: str, states: dict | None) -> str:
    if key == 'start':
        return tr(f'起始状态为 {content["start"]}', f'the start state is {content["start"]}')
    node = content['when']
    for part in key.split('.')[1:]:
        node = next(iter(node.values()))[int(part)]
    return rule_items._says_condition(node, states)


def check_view(conn, row: dict, cache: dict | None = None) -> dict:
    """The use check as a page reads it: {'status': passed | failed | skipped | stale | not_run, 'conditions' (each with what it says, and why for a problem),
    'checked_at'}."""
    cache = {} if cache is None else cache
    found = _last(conn, row['element_id'])
    if found is None:
        return {'status': 'not_run', 'conditions': [], 'checked_at': None}
    content = _content(row)
    _, states, _ = rule_items._basis(conn, content, cache)
    fresh = json.loads(found[0]) == _basis_key(conn, content, cache)
    conditions = json.loads(found[2]) if found[2] else []
    if fresh:
        conditions = [{**c, 'says': _says_at(content, c['key'], states), **({'why': why(c['problem'])} if 'problem' in c else {})} for c in conditions]
    return {'status': found[1] if fresh else 'stale', 'conditions': conditions if fresh else [], 'checked_at': found[3]}


def own_level(conn, element_id: str, cache: dict | None = None) -> str:
    """The level of one definition by itself: confirmed when it is (as every reader shows it: object_types.presented_row); a rule item waiting with a use check
    that passed on what it says now is validated by use; anything else (missing, waiting, needing another look, sent back) is drafted."""
    row = presented_row(conn, element_row(conn, element_id))
    if row is None:
        return 'drafted'
    if row['state'] == 'confirmed':
        return 'confirmed'
    if element_id.startswith(rule_items.RULE_PREFIX) and row['state'] in ('proposed', 'checked'):
        found = _last(conn, element_id)
        if found is not None and found[1] == 'passed' and json.loads(found[0]) == _basis_key(conn, _content(row), {} if cache is None else cache):
            return 'validated_by_use'
    return 'drafted'


def how_confirmed(conn, element_id: str) -> str:
    """two_person, self (a labelled self-confirmation) or unknown (no confirmation on file) for the last confirmation of a confirmed definition."""
    found = conn.execute('SELECT self_confirmed FROM confirmation WHERE element_id = ? ORDER BY id DESC LIMIT 1', (element_id,)).fetchone()
    return 'unknown' if found is None else 'self' if found[0] else 'two_person'


def _may_name(conn, user: dict | None, element_id: str) -> bool:
    if element_id.startswith(rule_items.RULE_PREFIX):
        return rule_items.visible(conn, element_row(conn, element_id), user)
    if element_id.startswith(('objtype:', 'enum:', 'relation:', 'objview:', 'derived:', 'document:')):
        from ontology_poc_generator.workspace_questions import _may_see   # here: workspace_questions reads much of the workspace at import
        return _may_see(conn, user, element_id)
    return rule_items._builder(user)


def level(conn, element_id: str, user: dict | None, cache: dict | None = None) -> dict:
    """{'level': the lowest over what it reads and itself, 'own': its own, 'how': for a confirmed level, two_person, self (any self-confirmation in what it rests
    on) or unknown, else None, 'held_by': the dependencies at the lowest level when that is below its own, only those this person may see}."""
    cache = {} if cache is None else cache
    levels = {node: own_level(conn, node, cache) for node in reads_now(conn, [element_id]) if not node.startswith('dataset:')}
    own = levels[element_id]
    low = min(levels.values(), key=LEVELS.index)
    how = None
    if low == 'confirmed':
        found = {how_confirmed(conn, node) for node in levels}
        how = 'self' if 'self' in found else 'unknown' if 'unknown' in found else 'two_person'
    held = sorted(n for n, lv in levels.items() if n != element_id and lv == low) if LEVELS.index(low) < LEVELS.index(own) else []
    return {'level': low, 'own': own, 'how': how, 'held_by': [n for n in held if _may_name(conn, user, n)]}


def twins(conn, row: dict, user: dict | None) -> list[str]:
    """The other drafts on the same clause that say exactly what this draft says (the ones this person may see): "look here first", never a level."""
    content = _content(row)
    if row['state'] == 'confirmed' or content.get('then') is None:
        return []
    said = {k: content[k] for k in ('kind', 'start', 'when', 'then', 'links')}
    out = []
    for (other,) in conn.execute("SELECT element_id FROM element_state WHERE element_id LIKE ? AND element_id != ? AND state != 'confirmed' ORDER BY element_id",
                                 (f'{rule_items.RULE_PREFIX}{content["anchor"]}-%', row['element_id'])).fetchall():
        found = element_row(conn, other)
        theirs = _content(found)
        if theirs.get('document') == content['document'] and theirs.get('then') is not None and {k: theirs.get(k) for k in said} == said and rule_items.visible(conn, found, user):
            out.append(other)
    return out
