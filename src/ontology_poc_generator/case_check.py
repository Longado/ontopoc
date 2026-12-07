"""Case check (Definition A, P0.6 and P0.7): a case set made elsewhere, held against the rule items of one requirement document, never lying about what holds
a verdict up.

The case set and the executed records are datasets (uploaded like any table), read through an artefact grammar (grammars.plain: a column mapping). A builder
whom no rule limits runs the check on one document; the run is stored with what it read (the column mappings too: each field reads its own column,
so observed can never be read from the steps), and read back as it was written. Each case gets a verdict with its
reasons, from these checks (CHECKS), each failing as one kind of defect (KINDS):
  version            the case names the version of the document's text the rule items stand on                                        wrong_version
  requirements       every requirement id names a rule item in a form, and the steps decide whether it holds                          requirement_not_exercised
  readable           every step and expected cell is in the grammar                                                                  unreadable
  values_seen        every step value was given in a passed executed record, and every expected value observed in one (a step does not
                     count for an expected value; a failed record counts for neither)                                                value_never_seen
  negatives_fail     a cited item that does not hold here has one condition that, changed alone to the use check's positive (rule_levels), makes it hold:
                     otherwise the case would pass whether or not that condition is built                                            negative_cannot_fail
  effects_asserted   every rule item the steps decide to hold (cited or not) has each of its results among the expected cells        effect_not_asserted
  purpose_terms      the purpose names the same terms and values as the steps and the expected cells: every term, value and state it names,
                     written exactly as the vocabulary and the state map write them, is in one of them. Names only: it does not read the
                     sentence, so "pump_run_cmd is not 0" names pump_run_cmd=0 (D25: no negation parsing)                            purpose_terms_differ
  no_default         no expected cell rests on a default                                                                              rests_on_default
Every expected cell is marked by where its value (and its time, if it has one) comes from: rule (a rule item that holds here gives it), evidence, shown as
"seen in a passed run" (no rule does, and a passed record observed it, within that time; a value only given as a step was never observed) or default
(neither); the weaker of the value and the time. A default is never counted as evidence, and says which part, the value or the time, has no support. The
number of defaults heads the result.

What a run scores, each with its denominator, so that a case set cannot look good by being small: the defects, by kind, over the cases; the omissions, the
required checks the confirmed rule items imply (one positive per item, one negative per condition whose use check found one) that no passing case covers;
and the values without justified support (a step value never seen in a passed record, an expected cell resting on a default) over all values.

Each verdict carries the level of what it rests on (rule_levels: the lowest over the items it read), so one resting on a drafted item says so, and one
resting on no item says "none" (rests on no confirmed item), never "confirmed". When any rule item of the document has been added, sent back, changed or
removed since the run (every verdict's effects check read every item, so any move can change any verdict), or the case set or records have a new version,
every verdict needs another look: it is shown as found then, never as a verdict, until the next run (the pattern of needed_questions; over-sending is safe, as
in D24). Nothing here asks a model.

Who sees it: builders and admins whom no type list, column rule or row rule limits (like the questions we need); anyone else is refused. A run that read a rule
item the reader cannot see now is not shown to them at all (fail closed). Through the routes this cannot happen today: only readers whom no rule limits get
this far, and they see every item; it is kept for when visibility gains another rule, and held by a unit test."""
from __future__ import annotations

import json
import re
import unicodedata

from ontology_poc_generator import document_answers, rule_items, rule_levels
from ontology_poc_generator.grammars import plain
from ontology_poc_generator.lang import tr
from ontology_poc_generator.object_types import _content, element_row
from ontology_poc_generator.workspace_store import _canonical, current_dataset, dataset_records, now_text

CHECKS = ('version', 'requirements', 'readable', 'values_seen', 'negatives_fail', 'effects_asserted', 'purpose_terms', 'no_default')
KINDS = {'version': 'wrong_version', 'requirements': 'requirement_not_exercised', 'readable': 'unreadable', 'values_seen': 'value_never_seen',
         'negatives_fail': 'negative_cannot_fail', 'effects_asserted': 'effect_not_asserted', 'purpose_terms': 'purpose_terms_differ', 'no_default': 'rests_on_default'}
SOURCES = ('rule', 'evidence', 'default')   # strongest first; evidence is shown as "seen in a passed run"
NO_LEVEL = 'none'   # a verdict that rests on no rule item: below drafted, never "confirmed"
VERDICTS = ('passes', 'fails', 'needs_look')
GRAMMARS = {plain.NAME: plain}
MAX_CASES = 500
MAX_RECORDS = 5000
MAX_RUNS = 50   # runs kept; older ones are dropped
_TABLE = '''CREATE TABLE IF NOT EXISTS case_check_run (
    id INTEGER PRIMARY KEY AUTOINCREMENT, document TEXT NOT NULL, cases TEXT NOT NULL, cases_version INTEGER NOT NULL, records TEXT NOT NULL,
    records_version INTEGER NOT NULL, grammar TEXT NOT NULL, run_by TEXT, run_by_user_id INTEGER, run_at TEXT NOT NULL, result_json TEXT NOT NULL)'''
_LEAD = re.compile(r'\s*(?:=|is|to|at|becomes|(?:goes|going|changes|changing|stays|staying|returns|returning)(?:\s+from\s+\S+)?\s+(?:to|at)|from\s+\S+\s+to)\s+'
                   r'|\s*=\s*', re.IGNORECASE)
_TOKEN = re.compile(r'[^\s,;:()]+')
_VERSION = re.compile(r'\s*v?\s*(\d+)\s*', re.IGNORECASE | re.ASCII)


class CaseCheckRefused(ValueError):
    """A case check request that cannot be served: str() says why, in the asker's language; `status` is the HTTP status."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def _refuse(zh: str, en: str, status: int = 400):
    raise CaseCheckRefused(tr(zh, en), status)


def _fold(text: str) -> str:
    return unicodedata.normalize('NFKC', str(text)).casefold().strip()


# --- values ---------------------------------------------------------------------------------------------------------------------------------------------

class _Terms:
    """The vocabulary and the state map, as cases and records name values: a state by any of its names, a number in any spelling."""

    def __init__(self, vocabulary: dict, states: dict | None):
        self.vocabulary, self.states = vocabulary, states or {'labels': {}, 'names': {}, 'codes': {}, 'terms': []}

    def is_state(self, term: str) -> bool:
        return term in self.states['terms']

    def value(self, term: str, value) -> str:
        """The value as it is compared: a state's code, a ranged term's number in its plain form, else the text trimmed."""
        text = str(value).strip()
        if self.is_state(term):
            label = self.states['names'].get(_fold(text))
            return self.states['codes'][label] if label else text
        info = self.vocabulary.get(term)
        if info and info['range'] is not None:
            try:
                x = float(text)
            except ValueError:
                return text
            return str(int(x)) if x.is_integer() else repr(x)
        return text

    def valid(self, term: str, value: str) -> bool:
        info = self.vocabulary.get(term)
        if info is None:
            return False
        if self.is_state(term):
            return value in self.states['labels']
        if info['values'] is not None:
            return value in info['values']
        if info['range'] is not None:
            try:
                return info['range'][0] <= float(value) <= info['range'][1]
            except ValueError:
                return False
        return True

    def shown(self, term: str, value: str) -> str:
        label = self.states['labels'].get(value) if self.is_state(term) else None
        return f'{term}={label}' if label else f'{term}={value}'


# --- the world a case's steps make ----------------------------------------------------------------------------------------------------------------------

def _world(steps: list[dict], terms: _Terms) -> tuple[dict, dict, list]:
    """(term -> value at the end, plus term@before for an edge; term -> how long it has held its value (ms); [(term, from, to, ms since)] for every edge)."""
    values, held, edges = {}, {}, []
    clock = 0.0
    marks = []
    for step in steps:
        if 'wait_ms' in step:
            clock += step['wait_ms']
            continue
        term = step['term']
        values[term] = terms.value(term, step['value'])
        held.pop(term, None)
        if 'from' in step:
            values[term + '@before'] = terms.value(term, step['from'])
            marks.append((term, values[term + '@before'], values[term], clock))
        if 'held_ms' in step:
            held[term] = step['held_ms']
    edges = [(t, a, b, clock - at) for t, a, b, at in marks]
    return values, held, edges


def _walk(c: dict):
    yield c
    for key in ('of', 'after'):
        if isinstance(c.get(key), dict):
            yield from _walk(c[key])


def _fill(model, values: dict, held: dict, edges: list) -> dict:
    """The world for one item's model: every variable it reads, None where the steps do not say."""
    world = {}
    for vs in model.vars:
        for v in vs:
            world[v] = values.get(v)
    for atom in model.atoms:
        for c in _walk(atom):
            if c['form'] == 'duration':
                own = [t for t in model._vars(c['of']) if not t.startswith(('held_ms(', 'since_ms(')) and not t.endswith('@before')]
                times = [held[t] for t in own if t in held]
                world[f'held_ms({rule_levels._short(c["of"])})'] = min(times) if times else None
            elif c['form'] in ('derived', 'timer') and c['after'].get('form') == 'edge':
                after = c['after']
                found = [since for t, a, b, since in edges if t == after['term'] and b == str(after['to']) and ('from' not in after or a == str(after['from']))]
                world[f'since_ms({rule_levels._short(after)})'] = found[-1] if found else None
    return world


def _truth(model, world: dict):
    """The item's conditions over this world, three-valued: True, False, or None when the steps leave what decides it unsaid."""
    truths = []
    for n, atom in enumerate(model.atoms):
        if any(world.get(v) is None for v in model.vars[n]):
            truths.append(None)
        else:
            truths.append(model.holds(atom, world))
    return model.decide(model.tree, truths)


def _results(item: dict, model, world: dict, steps: tuple) -> list[dict]:
    """What an item that holds sets: [{term, value, within_ms?}]: set and hold_until as written, reach as the state term's code, set_when when its own
    condition holds over the same steps. A latch (first_cause) and a forbidden transition set no one value."""
    then = item.get('then') or {}
    out = []
    state_term = model.state_var if model.state_var != '@state' else None
    codes = (model.states or {}).get('codes', {})
    for r in then.get('results', []):
        within = r.get('within')
        extra = {'within_ms': within['value'] * rule_levels.UNIT_MS[within['unit']]} if within else {}
        if r['form'] in ('set', 'hold_until'):
            out.append({'term': r['term'], 'value': str(r['to']), **extra})
        elif r['form'] == 'reach' and state_term and r['state'] in codes:
            out.append({'term': state_term, 'value': codes[r['state']], **extra})
        elif r['form'] == 'set_when':
            own = rule_levels._Model({'kind': 'state', 'when': {'all': [r['when']]}, 'then': then}, model.vocabulary, model.states)
            if _truth(own, _fill(own, *steps)) is True:
                out.append({'term': r['term'], 'value': str(r['to']), **extra})
    return out


# --- the purpose ----------------------------------------------------------------------------------------------------------------------------------------

def purpose_names(purpose: str, terms: _Terms) -> list[dict]:
    """What a purpose sentence names, in order: {term, value or None} for each vocabulary term written as it is (a value of that term right after it: "=",
    "is", "to", "goes from 0 to", ...), and {the state term, a code} for each state name written as the state map writes it (case kept: "Fault", not "fault")."""
    found = []
    taken = [False] * len(purpose)

    def take(start: int, end: int) -> bool:
        if any(taken[start:end]):
            return False
        taken[start:end] = [True] * (end - start)
        return True
    words = sorted(terms.vocabulary, key=len, reverse=True)
    for m in re.finditer(r'(?<![\w-])(' + '|'.join(re.escape(w) for w in words) + r')(?![\w-])', purpose) if words else ():
        if not take(m.start(), m.end()):
            continue
        value = None
        lead = _LEAD.match(purpose, m.end())
        token = _TOKEN.match(purpose, lead.end()) if lead else None
        if token:
            said = terms.value(m[1], token[0].rstrip('.'))
            if terms.valid(m[1], said) and take(token.start(), token.end()):
                value = said
        found.append((m.start(), m[1], value))
    if len(terms.states['terms']) == 1:
        spelled = {label: label for label in terms.states['codes']}
        for folded, label in terms.states['names'].items():
            if folded != label.casefold():
                spelled[folded[:1].upper() + folded[1:]] = label
        names = sorted(spelled, key=len, reverse=True)
        for m in re.finditer(r'(?<![\w-])(' + '|'.join(re.escape(n) for n in names) + r')(?![\w-])', purpose) if names else ():
            if take(m.start(), m.end()):
                found.append((m.start(), terms.states['terms'][0], terms.states['codes'][spelled[m[1]]]))
    return [{'term': term, 'value': value} for _, term, value in sorted(found, key=lambda f: f[0])]


# --- judging (pure) -------------------------------------------------------------------------------------------------------------------------------------

def _lower(levels) -> str:
    """The lowest level; NO_LEVEL when there is none (resting on nothing is not "confirmed")."""
    return min(levels, key=(NO_LEVEL, *rule_levels.LEVELS).index, default=NO_LEVEL)


def judge(cases: list[dict], records: list[dict], items: dict[str, dict], vocabulary: dict, states: dict | None, version: int | None) -> dict:
    """The verdicts on `cases` (as plain.read_case gives them) against `items` ({id: {'content': the rule item as stored, 'clause', 'level', 'confirmed':
    bool, 'referred': what its references read through to}}), with `records` (plain.read_record) as the evidence and `version` the version of the document's
    text the items stand on. Pure: the same input gives the same output."""
    terms = _Terms(vocabulary, states)
    seen: set[tuple[str, str]] = set()       # given or observed in a passed record: what a step value is held against
    observed: set[tuple[str, str]] = set()   # observed in a passed record: what an expected value is held against (a stimulus is not an outcome)
    timed: dict[tuple[str, str], float] = {}
    for r in records:
        if r['outcome'] != 'passed':
            continue
        values, _, _ = _world(r['steps'], terms)
        seen |= {(k[:-len('@before')] if k.endswith('@before') else k, v) for k, v in values.items()}
        for cell in r['observed']:
            pair = (cell['term'], terms.value(cell['term'], cell['value']))
            seen.add(pair)
            observed.add(pair)
            if 'within_ms' in cell:
                timed[pair] = min(timed.get(pair, cell['within_ms']), cell['within_ms'])
    models, checks_of = {}, {}
    for item_id, item in items.items():
        content = item['content']
        if content.get('then') is None:
            continue
        models[item_id] = rule_levels._Model(content, vocabulary, states, item['referred'])
        checks_of[item_id] = rule_levels.use_check(content, vocabulary, states, item['referred'])
    by_clause: dict[str, list[str]] = {}
    for item_id, item in items.items():
        if item['clause']:
            by_clause.setdefault(_fold(item['clause']), []).append(item_id)
    covered: set[tuple[str, str]] = set()
    verdicts = []
    for case in cases:
        verdict, covers = _judge_one(case, terms, items, models, checks_of, by_clause, seen, observed, timed, version)
        verdicts.append(verdict)
        if verdict['verdict'] == 'passes':
            covered |= covers
    required = []
    for item_id, item in items.items():
        if not item['confirmed'] or item_id not in models:
            continue
        required.append((item_id, 'positive'))
        required += [(item_id, c['key']) for c in checks_of[item_id]['conditions'] if 'negative' in c]
    omitted = [r for r in required if r not in covered]
    cells = [c for v in verdicts for c in v['cells']]
    defaults = [c for c in cells if c['source'] == 'default']
    unseen_steps = sum(len(next(ch for ch in v['checks'] if ch['check'] == 'values_seen')['facts'].get('steps', [])) for v in verdicts)
    step_values = sum(v['step_values'] for v in verdicts)
    defects: dict[str, int] = {}
    for v in verdicts:
        for ch in v['checks']:
            if not ch['ok']:
                defects[KINDS[ch['check']]] = defects.get(KINDS[ch['check']], 0) + 1
    return {'defaults': {'count': len(defaults), 'of': len(cells)},
            'cases': len(verdicts), 'passes': sum(v['verdict'] == 'passes' for v in verdicts), 'fails': sum(v['verdict'] == 'fails' for v in verdicts),
            'defects': {'count': sum(defects.values()), 'cases_with_defects': sum(v['verdict'] == 'fails' for v in verdicts), 'of_cases': len(verdicts),
                        'by_kind': {KINDS[c]: defects.get(KINDS[c], 0) for c in CHECKS}},
            'omissions': {'count': len(omitted), 'of': len(required), 'missing': [{'item': i, 'clause': items[i]['clause'], 'check': k} for i, k in omitted]},
            'unsupported': {'count': unseen_steps + len(defaults), 'of': step_values + len(cells)},
            'level': _lower(v['level'] for v in verdicts),
            'verdicts': verdicts}


def _judge_one(case, terms, items, models, checks_of, by_clause, seen, observed, timed, version):
    values, held, edges = _world(case['steps'], terms)
    cited, unknown = [], []
    for given in case['requirements']:
        rid = rule_items.resolve_id(given) if _fold(given).startswith(rule_items.RULE_PREFIX) else None
        found = [rid] if rid in items else by_clause.get(_fold(given), [])
        if not found:
            unknown.append(given)
        cited += [i for i in found if i not in cited]
    truth, worlds = {}, {}
    for item_id, model in models.items():
        worlds[item_id] = _fill(model, values, held, edges)
        truth[item_id] = _truth(model, worlds[item_id])
    checks = []
    # version
    named = case['version']
    said = _VERSION.fullmatch(named or '')
    checks.append({'check': 'version', 'ok': said is not None and version is not None and int(said[1]) == version,
                   'facts': {'case': named, 'document': version}})
    # requirements: every id names an item in a form, and the steps decide it
    no_form = [i for i in cited if i not in models]
    undecided = [i for i in cited if i in models and truth[i] is None]
    checks.append({'check': 'requirements', 'ok': bool(case['requirements']) and not unknown and not no_form and not undecided,
                   'facts': {'unknown': unknown, 'no_form': [items[i]['clause'] or i for i in no_form], 'undecided': [items[i]['clause'] or i for i in undecided],
                             'none': not case['requirements']}})
    checks.append({'check': 'readable', 'ok': not case['problems'], 'facts': {'parts': case['problems']}})
    # values seen in a passed record
    step_pairs = list(dict.fromkeys((k[:-len('@before')] if k.endswith('@before') else k, v) for k, v in values.items()))
    cell_pairs = [(c['term'], terms.value(c['term'], c['value'])) for c in case['expected']]
    unseen_steps = [p for p in step_pairs if p not in seen]
    unseen_cells = [p for p in dict.fromkeys(cell_pairs) if p not in observed]
    checks.append({'check': 'values_seen', 'ok': not unseen_steps and not unseen_cells,
                   'facts': {'steps': [terms.shown(*p) for p in unseen_steps], 'expected': [terms.shown(*p) for p in unseen_cells]}})
    # negatives that can fail
    covers = set()
    stuck = []
    for item_id in cited:
        if item_id not in models:
            continue
        if truth[item_id] is True:
            covers.add((item_id, 'positive'))
            continue
        if truth[item_id] is not False:
            continue
        isolates = []
        for c in checks_of[item_id]['conditions']:
            if 'positive' not in c:
                continue
            if _truth(models[item_id], {**worlds[item_id], **{v: c['positive'][v] for v in c['reads']}}) is True:
                isolates.append(c['key'])
        if isolates:
            covers |= {(item_id, k) for k in isolates}
        else:
            stuck.append(items[item_id]['clause'] or item_id)
    checks.append({'check': 'negatives_fail', 'ok': not stuck, 'facts': {'items': stuck}})
    # effects asserted, and where each expected cell comes from
    holding = [i for i in models if truth[i] is True]
    given: dict[tuple[str, str], list] = {}
    missing = []
    expected = {}
    for c in case['expected']:
        expected.setdefault(c['term'], set()).add(terms.value(c['term'], c['value']))
    asserting = []   # the items that hold here and set a value: what the expected cells are held against
    for item_id in holding:
        results = _results(items[item_id]['content'], models[item_id], worlds[item_id], (values, held, edges))
        if results:
            asserting.append(item_id)
        for r in results:
            given.setdefault((r['term'], r['value']), []).append((item_id, r.get('within_ms')))
            if r['value'] not in expected.get(r['term'], set()):
                missing.append({'item': items[item_id]['clause'] or item_id, 'cited': item_id in cited, 'value': terms.shown(r['term'], r['value'])})
    checks.append({'check': 'effects_asserted', 'ok': not missing, 'facts': {'missing': missing}})
    # the purpose
    case_pairs = set(step_pairs) | set(cell_pairs)
    case_terms = {t for t, _ in case_pairs}
    named_here = purpose_names(case['purpose'], terms)
    apart = [n for n in named_here if (n['value'] is None and n['term'] not in case_terms) or (n['value'] is not None and (n['term'], n['value']) not in case_pairs)]
    checks.append({'check': 'purpose_terms', 'ok': bool(named_here) and not apart,
                   'facts': {'apart': [terms.shown(n['term'], n['value']) if n['value'] is not None else n['term'] for n in apart], 'nothing_named': not named_here}})
    # sources of the expected cells
    cells, rests = [], set(cited)
    for c, pair in zip(case['expected'], cell_pairs):
        rules = given.get(pair, [])
        value_source = 'rule' if rules else 'evidence' if pair in observed else 'default'
        time_source = None
        if 'within_ms' not in c:
            source = value_source
            by = [i for i, _ in rules]
        else:
            timed_by = [i for i, w in rules if w is not None and w == c['within_ms']]
            time_source = 'rule' if timed_by else 'evidence' if pair in timed and timed[pair] <= c['within_ms'] else 'default'
            source = max(value_source, time_source, key=SOURCES.index)
            by = timed_by if source == 'rule' else [i for i, _ in rules]
        if source == 'rule':
            rests |= set(by)
        cells.append({'cell': c['text'], 'source': source, 'by': [items[i]['clause'] or i for i in by] if source == 'rule' else [],
                      'value_source': value_source, 'time_source': time_source, 'value_by': [items[i]['clause'] or i for i, _ in rules]})
    rests |= set(asserting)
    defaulted = [c['cell'] for c in cells if c['source'] == 'default']
    parts = [{'cell': c['cell'], 'value': c['value_source'], 'time': c['time_source'], 'value_by': c['value_by']} for c in cells if c['source'] == 'default']
    checks.append({'check': 'no_default', 'ok': not defaulted, 'facts': {'cells': defaulted, 'parts': parts}})
    for c in cells:
        del c['value_source'], c['time_source'], c['value_by']
    rests = sorted(i for i in rests if i in items)
    return ({'id': case['id'], 'purpose': case['purpose'], 'requirements': case['requirements'], 'version': case['version'],
             'verdict': 'passes' if all(ch['ok'] for ch in checks) else 'fails', 'checks': checks, 'cells': cells,
             'defaults': len(defaulted), 'step_values': len(step_pairs), 'rests_on': rests, 'level': _lower(items[i]['level'] for i in rests)}, covers)


# --- what a check says ----------------------------------------------------------------------------------------------------------------------------------

def _default_says(part: dict) -> str:
    """Which part of one expected cell has no support, the value, the time or both, and what the other part has."""
    nothing_value = tr('没有规则给出这个值，也没有在通过的执行记录里观察到过', 'no rule gives the value, and it was never seen in a passed run')
    nothing_time = tr('没有规则给出这个时间，也没有在通过的执行记录里这么快观察到过', 'no rule gives the time, and it was never seen in a passed run that fast')
    if part['time'] is None or (part['value'] == 'default' and part['time'] == 'default'):
        why = nothing_value if part['time'] is None else tr(f'{nothing_value}；时间也一样', f'{nothing_value}; nor the time')
    elif part['value'] == 'default':
        why = tr(f'{nothing_value}（时间有依据）', f'{nothing_value} (the time has support)')
    else:
        has = (tr(f'{_list(part["value_by"])} 给出这个值', f'{_list(part["value_by"])} gives the value') if part['value'] == 'rule'
               else tr('这个值在通过的执行记录里见过', 'the value was seen in a passed run'))
        why = tr(f'{has}；只有时间没有依据：{nothing_time}', f'{has}; only the time has no support: {nothing_time}')
    return tr(f'{part["cell"]}（{why}）', f'{part["cell"]} ({why})')


def _list(xs) -> str:
    return ', '.join(str(x) for x in xs)


def says(check: dict) -> str:
    """One sentence for a check, in the reader's language, from the facts stored with it."""
    f, ok, name = check['facts'], check['ok'], check['check']
    if name == 'version':
        if ok:
            return tr(f'写给第 {f["document"]} 版：和规则条目依据的版本一致', f'Written for version {f["document"]}, the version the rule items stand on')
        if f['case'] is None:
            return tr('没写是给文档哪一版写的', 'It does not say which version of the document it was written for')
        return tr(f'写给第 {f["case"]} 版，规则条目依据的是第 {f["document"]} 版', f'Written for version {f["case"]}; the rule items stand on version {f["document"]}')
    if name == 'requirements':
        if ok:
            return tr('引用的每条需求都有规则条目，步骤也定得了它成立不成立', 'Every requirement it cites has a rule item, and the steps decide whether it holds')
        parts = []
        if f['none']:
            parts.append(tr('没有引用需求', 'it cites no requirement'))
        if f['unknown']:
            parts.append(tr(f'没有这些需求的规则条目：{_list(f["unknown"])}', f'no rule item for {_list(f["unknown"])}'))
        if f['no_form']:
            parts.append(tr(f'这些没写成目录里的形式：{_list(f["no_form"])}', f'in no form of the catalogue: {_list(f["no_form"])}'))
        if f['undecided']:
            parts.append(tr(f'步骤没给全，定不了这些成立不成立：{_list(f["undecided"])}', f'the steps leave unsaid whether these hold: {_list(f["undecided"])}'))
        text = tr('；'.join(parts), '; '.join(parts))
        return text[:1].upper() + text[1:]
    if name == 'readable':
        return tr('每一格都读得懂', 'Every cell reads in the grammar') if ok else tr(f'读不懂：{_list(p["text"] for p in f["parts"])}', f'Cannot be read: {_list(p["text"] for p in f["parts"])}')
    if name == 'values_seen':
        if ok:
            return tr('每个步骤值都在通过的执行记录里给过，每个预期值都在通过的执行记录里观察到过', 'Every step value was given, and every expected value observed, in a passed run')
        parts = []
        if f['steps']:
            parts.append(tr(f'这些步骤值没有在任何通过的执行记录里给过：{_list(f["steps"])}', f'never given in a passed run: {_list(f["steps"])} (steps)'))
        if f['expected']:
            parts.append(tr(f'这些预期值没有在任何通过的执行记录里观察到过（只在步骤里给过不算）：{_list(f["expected"])}',
                            f'never observed in a passed run: {_list(f["expected"])} (expected; given only as a step does not count)'))
        text = tr('；'.join(parts), '; '.join(parts))
        return text[:1].upper() + text[1:]
    if name == 'negatives_fail':
        if ok:
            return tr('每个反例都只让一个条件不成立，能失败', 'Each negative makes one condition false alone, so it can fail')
        return tr(f'{_list(f["items"])} 在这里不成立，但只改其中任何一个条件都不会让它成立：这个用例无论那个条件做没做都会通过',
                  f'{_list(f["items"])} does not hold here, and no one of its conditions changed alone makes it hold: the case passes whether or not that condition is built')
    if name == 'effects_asserted':
        if ok:
            return tr('这里成立的每条规则的结果都断言了', 'Every result of every rule item that holds here is asserted')
        lines = [tr(f'{m["item"]}{"" if m["cited"] else "（另一条需求）"} 给出 {m["value"]}', f'{m["item"]}{"" if m["cited"] else " (another requirement)"} gives {m["value"]}') for m in f['missing']]
        return tr(f'这些结果在这里也成立，用例没有断言：{"；".join(lines)}', f'These also follow here and the case does not assert them: {"; ".join(lines)}')
    if name == 'purpose_terms':
        if ok:
            return tr('目的和步骤、预期写的是同样的项和值（只比对名字，不读句子：“不是 0”也算写了 0）',
                      'The purpose names the same terms and values as the steps and the expected cells (names only, the sentence is not read: "is not 0" still names 0)')
        if f['nothing_named']:
            return tr('目的里没有写词表里的任何项或状态，没法比对', 'The purpose names no term or state of the vocabulary, so there is nothing to compare')
        return tr(f'目的写了 {_list(f["apart"])}，步骤和预期里都没有这个项或值', f'The purpose names {_list(f["apart"])}, a term or value neither the steps nor the expected cells name')
    if name == 'no_default':
        if ok:
            return tr('没有一格靠默认值', 'No expected cell rests on a default')
        return tr(f'靠默认值：{"；".join(_default_says(p) for p in f["parts"])}', f'Resting on a default: {"; ".join(_default_says(p) for p in f["parts"])}')
    raise AssertionError(name)


# --- in the workspace -----------------------------------------------------------------------------------------------------------------------------------

def _limited(conn, user: dict | None) -> bool:
    from ontology_poc_generator.auth_http import limited_anywhere   # here: the gate is not needed by the rest of this module
    return limited_anywhere(conn, user)


def _may(conn, user: dict | None) -> None:
    if not rule_items._builder(user):
        _refuse('核对用例要搭建者或管理员', 'Checking cases needs a builder or an admin', 403)
    if _limited(conn, user):
        _refuse('核对用例要看全部的类型和行：有类型名单、列规则或行规则限制你，所以不给你看', 'Checking cases reads every type and every row: a type list, a column rule or a row rule limits you, so it is not shown to you', 403)


def _table(conn) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'case_check_run'").fetchone() is not None


def _items(conn, user: dict | None, document: str) -> dict[str, dict]:
    """The rule items on this document this person may see, as judge() reads them, in the document's order."""
    rows = [element_row(conn, e) for (e,) in conn.execute("SELECT element_id FROM element_state WHERE element_id LIKE 'reqrule:%' ORDER BY element_id").fetchall()]
    rows = sorted((r for r in rows if _content(r)['document'] == document and rule_items.visible(conn, r, user)), key=rule_items._order)
    cache: dict = {}
    out = {}
    for row in rows:
        content = _content(row)
        out[row['element_id']] = {'content': content, 'clause': content.get('clause'), 'level': rule_levels.level(conn, row['element_id'], user, cache)['level'],
                                  'confirmed': row['state'] == 'confirmed', 'referred': rule_levels._referred(conn, content),
                                  'state': row['state'], 'version': row['version']}
    return out


def _dataset(conn, name, what: tuple[str, str]) -> dict:
    found = current_dataset(conn, name) if isinstance(name, str) and name.strip() else None
    if found is None:
        _refuse(f'没有叫“{name}”的数据集（{what[0]}）', f'There is no dataset "{name}" ({what[1]})', 404)
    return found


def _read_rows(conn, dataset: dict, read, columns: dict, most: int, what: tuple[str, str]) -> list[dict]:
    rows = dataset_records(conn, dataset)
    if len(rows) > most:
        _refuse(f'{what[0]}最多 {most} 行，这一份有 {len(rows)} 行', f'The {what[1]} hold at most {most} rows; this one has {len(rows)}')
    missing = [c for c in columns.values() if rows and c not in rows[0]]
    if missing:
        _refuse(f'{what[0]}没有这些列：{"、".join(missing)}（用 columns 指明哪一列是什么）', f'The {what[1]} have no column {", ".join(missing)} (name the columns with a column mapping)')
    return [read(r, columns) for r in rows]


def run(conn, user: dict | None, payload: dict, who: str | None) -> dict:
    """POST /api/workspace/case-check {document, cases, records, grammar?, columns?, record_columns?}: the cases of dataset `cases` held against the rule items
    on `document`, with dataset `records` as the executed records; stored with what it read, read back, and returned as GET returns it."""
    _may(conn, user)
    extra = sorted(set(payload) - {'document', 'cases', 'records', 'grammar', 'columns', 'record_columns', 'who'})
    if extra:
        _refuse(f'没有这些字段：{"、".join(extra)}', f'No field {", ".join(extra)}')
    grammar = GRAMMARS.get(payload.get('grammar', plain.NAME))
    if grammar is None:
        _refuse(f'没有“{payload.get("grammar")}”这种用例格式；有：{"、".join(GRAMMARS)}', f'There is no grammar "{payload.get("grammar")}"; there is {", ".join(GRAMMARS)}')
    try:
        columns = grammar.columns_of(payload.get('columns'), grammar.COLUMNS)
        record_columns = grammar.columns_of(payload.get('record_columns'), grammar.RECORD_COLUMNS)
    except plain.SharedColumn as exc:   # e.g. observed read from the steps column: every stimulus would count as seen in a passed run
        _refuse(f'{"、".join(exc.fields)} 读的是同一列“{exc.column}”：每个字段要读自己的一列（否则给进去的步骤值会被当成观察到的结果）',
                f'{" and ".join(exc.fields)} read the same column "{exc.column}": each field reads its own column (otherwise the values given as steps would count as observed)')
    except ValueError as exc:
        _refuse(f'列的对应写成 {{字段: 列名}}，字段只能是这些：{"、".join(grammar.COLUMNS)}（记录：{"、".join(grammar.RECORD_COLUMNS)}）。不认得：{exc}',
                f'A column mapping is {{field: column}}, with the fields {", ".join(grammar.COLUMNS)} (records: {", ".join(grammar.RECORD_COLUMNS)}). Not known: {exc}')
    document = payload.get('document')
    doc = element_row(conn, document) if isinstance(document, str) and document.startswith(document_answers.DOCUMENT_PREFIX) else None
    if not document_answers.may_read(conn, user, doc):
        _refuse('没有这份文档', 'There is no such document', 404)
    cases_set = _dataset(conn, payload.get('cases'), ('用例', 'cases'))
    records_set = _dataset(conn, payload.get('records'), ('执行记录', 'executed records'))
    cases = _read_rows(conn, cases_set, grammar.read_case, columns, MAX_CASES, ('用例', 'cases'))
    records = _read_rows(conn, records_set, grammar.read_record, record_columns, MAX_RECORDS, ('执行记录', 'executed records'))
    ids: dict = {}
    for case in cases:   # a case id is read as an object key is (workspace_store._canonical): 7 and 7.0 are one case, 007 is another
        ids.setdefault(_canonical(case['id']), []).append(case['id'])
    repeated = [spellings for key, spellings in ids.items() if key in (None, '') or len(spellings) > 1]
    if repeated:
        shown = '; '.join(' / '.join(s or '(empty)' for s in spellings) for spellings in repeated[:5])
        _refuse(f'用例编号要唯一且不空：{shown}', f'Case ids must be unique and not empty: {shown}', 409)
    items = _items(conn, user, doc['element_id'])
    if not items:
        _refuse(f'《{_content(doc)["name"]}》上还没有规则条目', f'"{_content(doc)["name"]}" has no rule items yet', 409)
    bases = {(i['content']['vocabulary'], json.dumps(i['content'].get('states'), sort_keys=True)) for i in items.values()}
    if len(bases) > 1:
        _refuse('这份文档上的规则条目用了不止一张词表或状态表：一次只能对一张核对', 'The rule items on this document use more than one vocabulary or state map: a check reads one', 409)
    vocabulary, states, _ = rule_items._basis(conn, next(iter(items.values()))['content'], {})
    if vocabulary is None:
        _refuse('规则条目的词表现在读不了', 'The vocabulary of the rule items cannot be read now', 409)
    version = document_answers.version_number(conn, doc['element_id'], _content(doc).get('sha256'))
    result = judge(cases, records, items, vocabulary, states, version)
    result['basis'] = {i: [v['version'], v['state']] for i, v in items.items()}
    result['document_version'] = version
    result['columns'], result['record_columns'] = columns, record_columns   # what the cases and the records were read with, shown with the run
    stored = json.dumps(result, ensure_ascii=False, sort_keys=True)
    if not _table(conn):
        conn.execute(_TABLE)
    conn.execute('BEGIN IMMEDIATE')
    try:
        made = conn.execute('INSERT INTO case_check_run(document, cases, cases_version, records, records_version, grammar, run_by, run_by_user_id, run_at, result_json) '
                            'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)', (doc['element_id'], cases_set['name'], cases_set['version'], records_set['name'], records_set['version'],
                                                                      grammar.NAME, who, (user or {}).get('id'), now_text(), stored)).lastrowid
        back = conn.execute('SELECT result_json FROM case_check_run WHERE id = ?', (made,)).fetchone()
        if back is None or back[0] != stored or json.loads(back[0]) != json.loads(stored):
            raise CaseCheckRefused(tr('核对结果读回来和写进去的不一样，没有保存', 'The check did not read back as written, so it was not kept'), 500)
        conn.execute('DELETE FROM case_check_run WHERE id NOT IN (SELECT id FROM case_check_run ORDER BY id DESC LIMIT ?)', (MAX_RUNS,))
        conn.execute('COMMIT')
    except BaseException:
        conn.execute('ROLLBACK')
        raise
    return latest(conn, user, doc['element_id'])


def _moved(conn, basis: dict) -> dict[str, str]:
    """{item id: how it moved since the run: removed, sent_back, changed} for every item of the run that is not as it was."""
    out = {}
    for item_id, (version, state) in basis.items():
        row = element_row(conn, item_id)
        if row is None:
            out[item_id] = 'removed'
        elif row['version'] != version or row['state'] != state:
            out[item_id] = 'sent_back' if row['state'] == 'needs_look' else 'changed'
    return out


def _added(conn, document: str, basis: dict) -> list[str]:
    """The rule items on `document` now that the run did not read, every one whoever may see it. The reason that sends the verdicts back names each by its
    clause (its id when it has none); only readers whom no rule limits get this far (_may), and they see every item."""
    rows = (element_row(conn, e) for (e,) in conn.execute("SELECT element_id FROM element_state WHERE element_id LIKE 'reqrule:%' ORDER BY element_id").fetchall())
    return [r['element_id'] for r in rows if r is not None and r['element_id'] not in basis and _content(r).get('document') == document]


def _moved_says(how: str, named: str) -> str:
    return {'removed': tr(f'{named} 已经不在了', f'{named} was removed'), 'sent_back': tr(f'{named} 被退回，要再看一遍', f'{named} was sent back for another look'),
            'changed': tr(f'{named} 改过了', f'{named} has changed'), 'added': tr(f'{named} 是新加的', f'{named} was added')}[how]


def latest(conn, user: dict | None, document=None) -> dict:
    """GET /api/workspace/case-check[?document=<id>]: the last run (on that document), as it was found, with each verdict whose basis moved shown as needing
    another look; {'run': None} when there is none this person may see."""
    _may(conn, user)
    if not _table(conn):
        return {'run': None, 'checks': list(CHECKS), 'kinds': KINDS, 'grammars': list(GRAMMARS)}
    where, args = ('WHERE document = ?', (document,)) if document else ('', ())
    found = conn.execute(f'SELECT id, document, cases, cases_version, records, records_version, grammar, run_by, run_at, result_json FROM case_check_run {where} '
                         'ORDER BY id DESC LIMIT 1', args).fetchone()
    empty = {'run': None, 'checks': list(CHECKS), 'kinds': KINDS, 'grammars': list(GRAMMARS)}
    if found is None:
        return empty
    run_id, doc_id, cases_name, cases_version, records_name, records_version, grammar, run_by, run_at, stored = found
    doc = element_row(conn, doc_id)
    result = json.loads(stored)
    basis = result.pop('basis')
    if doc is not None and not document_answers.may_read(conn, user, doc):
        return empty
    for item_id in basis:   # fail closed: one item the run read that this person cannot see now, and the run is not theirs to see
        row = element_row(conn, item_id)
        if row is not None and not rule_items.visible(conn, row, user):
            return empty
    moved = _moved(conn, basis)
    added = _added(conn, doc_id, basis)
    clauses = {i: (_content(element_row(conn, i)).get('clause') if element_row(conn, i) else None) or i for i in [*basis, *added]}
    # any item of the document added, removed, sent back or changed sends every verdict back: a verdict's effects check read every item, not only those it rests on
    any_moved = [_moved_says(moved[i], clauses[i]) for i in basis if i in moved] + [_moved_says('added', clauses[i]) for i in added]
    items_moved = tr(f'这份文档的规则条目在这次核对后有变动（{"；".join(any_moved)}），任何一条都可能改变这个结论',
                     f'The rule items of the document changed since this run ({"; ".join(any_moved)}), and any of them can change this verdict') if any_moved else None
    sets_moved = []
    for name, version in ((cases_name, cases_version), (records_name, records_version)):
        now = current_dataset(conn, name)
        if now is None or now['version'] != version:
            sets_moved.append(name)
    verdicts = []
    for v in result.pop('verdicts'):
        why = [_moved_says(moved[i], clauses[i]) for i in v['rests_on'] if i in moved]
        why += [items_moved] if items_moved and not why else []
        why += [tr(f'数据集“{n}”换了版本', f'The dataset "{n}" has a new version') for n in sets_moved]
        checks = [{**c, 'kind': KINDS[c['check']], 'says': says(c)} for c in v['checks']]
        shown = {**v, 'checks': checks, 'found_then': v['verdict'], 'rests_on': [{'id': i, 'clause': clauses.get(i, i)} for i in v['rests_on']],
                 'drafted': v['level'] in ('drafted', NO_LEVEL)}
        if why:
            shown.update(verdict='needs_look', why=why)
        verdicts.append(shown)
    live = [v for v in verdicts if v['verdict'] != 'needs_look']
    by_kind = {KINDS[c]: sum(any(ch['check'] == c and not ch['ok'] for ch in v['checks']) for v in live) for c in CHECKS}
    result['defects'] = {**result['defects'], 'count': sum(by_kind.values()), 'cases_with_defects': sum(v['verdict'] == 'fails' for v in live), 'by_kind': by_kind}
    result.update(passes=sum(v['verdict'] == 'passes' for v in verdicts), fails=sum(v['verdict'] == 'fails' for v in verdicts),
                  needs_look=sum(v['verdict'] == 'needs_look' for v in verdicts))
    for m in result['omissions']['missing']:
        m['clause'] = m['clause'] or m['item']
    head = {'defaults': result.pop('defaults')}   # the number of defaults comes first
    return {'run': {**head, **result, 'id': run_id, 'document': doc_id, 'document_name': _content(doc)['name'] if doc else None, 'cases_dataset': cases_name,
                    'cases_version': cases_version, 'records_dataset': records_name, 'records_version': records_version, 'grammar': grammar, 'run_by': run_by,
                    'run_at': run_at, 'moved': bool(any_moved or sets_moved), 'verdicts': verdicts},
            'checks': list(CHECKS), 'kinds': KINDS, 'grammars': list(GRAMMARS)}
