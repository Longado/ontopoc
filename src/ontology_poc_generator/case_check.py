"""Case check (Definition A, P0.6 and P0.7): a case set made elsewhere, held against the rule items of one requirement document, never lying about what holds
a verdict up.

The case set and the executed records are datasets (uploaded like any table), read through an artefact grammar (grammars.plain: a column mapping). A builder
whom no rule limits runs the check on one document; the run is stored with what it read (the column mappings too: each field reads its own column,
so observed can never be read from the steps), and read back as it was written. Each case gets a verdict with its
reasons, from these checks (CHECKS), each found as one kind (KINDS), at one of two severities (SEVERITIES): an error fails the case, a note is shown and never
fails it (the precision fix: on an independent case set, tests/test_check_precision.py, most flags of the first version were false alarms, and a checker that
cries wolf misleads as surely as one that hides a defect):
  version            the case names the version of the document's text the rule items stand on: error                                 wrong_version
  requirements       every requirement id names a rule item in a form, and the steps decide whether it holds; a case that expects what a
                     cited item gives (and no other rule gives) has steps that make it hold: error. Undecided because the steps never
                     mention a value it reads (left as the bench leaves it), or write a level where it reads a change (the most the
                     plain grammar can say of "no edge", D27): note                                                                   requirement_not_exercised
  readable           every step and expected cell is in the grammar (what cannot be read cannot be checked): error                  unreadable
  values_seen        an expected value no rule gives and no passed run of the case's context observed (below), where the walk leaves the
                     term at another value or the term is an input: error. A step value no passed run gave, or an expected value a rule
                     gives that no such run observed yet, is coverage: note (a boundary is new by design); so is one resting on the
                     case's reading where the walk does not go against it (the value the steps left, which no rule changes; one a cited
                     item left undecided may give; one of a term a latch governs; an output nothing in the case sets), unless a passed
                     run of that context with the case's setup (its start state, and the levels both give in the same class of
                     the confirmed rules' conditions: _shares) observed the term at another value: an error naming the run. With no
                     such run the reading cannot be checked: the case needs a look                                                  value_never_seen
  negatives_fail     a cited item that never holds here, in a case that does not expect what it gives, has one condition that, changed
                     alone at some step to the use check's positive (rule_levels), makes it hold: otherwise the case would pass whether
                     or not that condition is built: error. One that a change leaves undecided on what the case never says (leak_alarm,
                     a time held, a value before a change) cannot be told either way: a note naming it                            negative_cannot_fail
  positives_fail     every cited item that holds here can fail the case. The steps are walked again without it: an expected value it gives
                     that is still there, set by no rule (what the steps gave, or what the output rests at in the state the case starts
                     in: passed runs show it there, no rule giving it), was "already held before the trigger"; a case whose expected
                     values all come out the same without it passes whether or not it is built: a look (D37: the adjudicators split
                     on this class, so the case needs a look, with the reason, never fails on it)                               positive_cannot_fail
  effects_asserted   every result that stands at the end (what an event rule or a transition set, what a state rule that holds in the end
                     state sets) is among the expected cells: error when no case of the set asserts it where the item fired the same way
                     (the same top-level conditions held; in the same state, for an item the case cites that has a start state or a
                     scope: one with neither, R4.1, holds in any state), else a note naming the cases
                     that do (a case may test one thing when others cover the rest)                                                  effect_not_asserted
  order_checked      a cited item whose results follow in order ("ordered"), two or more of them asserted: the plain columns cannot state an
                     order (a "within" counts from the trigger), so the case cannot check it: note. Not an error (D27): a case-level error
                     is only what the author could fix in the case's own grammar. The order is a required check of the set instead, always
                     missing (why: no_order_grammar)                                                                                 order_not_checked
  agrees             no expected value goes against what the rules give at the end: error; a value two rules give differently, or one a
                     latch or an item the case cites and the steps leave undecided may give, is a conflict to look at: note; so is an
                     event that sets an output another rule set to another value (R9.2 reopening the valve a leak shut), naming both,
                     never settled silently by who wrote last (the question queue raises it)                                         contradicts_rule
  purpose_terms      the purpose names the same terms and values as the steps and the expected cells, written exactly as the vocabulary and
                     the state map write them. Names only: it does not read the sentence, so "pump_run_cmd is not 0" names
                     pump_run_cmd=0 (D25: no negation parsing): a note at most, "the purpose names X; the case uses Y"              purpose_terms_differ
  no_default         no expected cell rests on a default: error; a value a latch that holds names among its causes is a note (which cause
                     came first is the case's reading), and so is a value resting on the case's reading as in values_seen (a time never) rests_on_default
A limit, known and kept: a latch excuses any of its causes. Which cause came first is the case's reading, so a cause the steps never made is a note at most
("leak_sensor 0 to 1, first_fault=no_flow" passes); the check does not work out which cause the latch saw first.
The steps are walked one at a time (_Trace): a rule item is judged at the moment it can hold, the states and outputs the rules set are read by the next, and a
state rule's results are required only if it holds in the case's end state (the state the case asserts, else the one its steps reach), not its start.
Every expected cell is marked by where its value (and its time, if it has one) comes from: rule (a rule item that holds here gives it), evidence, shown as
"seen in a passed run" (no rule does, and a passed record of the case's own context observed it: the same trigger edges, and the same truth for every
condition of the items the case cites; a value only given as a step was never observed. A time counts only from a passed record with the case's trigger
edges, so a case with no edge has none) or default (neither); the weaker of the value and the time. A run of other steps is never evidence for a case: a
value observed only there is a default. A default is never counted as evidence, and says which part, the value or the time, has no support. The number of
defaults heads the result. A run on no executed records (only the case drafter's, for a set drafted from the clauses alone) has no evidence at all: every
value is rule or default, and it is kept with no records dataset. With no passed run at all, two checks cannot be made: what an output rests at before the
trigger (positives_fail learns it from the runs) and whether a run goes against a value the case reads (values_seen). A case whose verdict rests on either
is needs_runs, "needs a look", never passes, and is counted apart (review of 9d59915f: C15 and C46 passed with no runs); a positive it cannot show can fail
is not counted as covered. So is a case on a check of a class the adjudicators split on (D37: an error class whose errors on independent adjudicated sets
are not majority real reports its cases as needing a look, with the class's reason): positives_fail, with records too (C15 and C46).

What a run scores, each with its denominator, so that a case set cannot look good by being small: the errors and the notes, by kind, over the cases; the
omissions, the required checks the confirmed rule items imply (one positive per item, one negative per condition whose use check found one, and the order of an
item whose results follow in order, which no case in the plain columns can cover) that no case covers
with a correct expectation (a case covers a check it exercises whatever notes or other errors it carries, unless its error is on that very item);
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
from ontology_poc_generator.workspace_store import _canonical, current_dataset, dataset_origin, dataset_records, drafted_by_model, log_write, now_text, version_model_written

CHECKS = ('version', 'requirements', 'readable', 'values_seen', 'negatives_fail', 'positives_fail', 'effects_asserted', 'order_checked', 'agrees', 'purpose_terms',
          'no_default')
KINDS = {'version': 'wrong_version', 'requirements': 'requirement_not_exercised', 'readable': 'unreadable', 'values_seen': 'value_never_seen',
         'negatives_fail': 'negative_cannot_fail', 'positives_fail': 'positive_cannot_fail', 'effects_asserted': 'effect_not_asserted',
         'order_checked': 'order_not_checked', 'agrees': 'contradicts_rule', 'purpose_terms': 'purpose_terms_differ', 'no_default': 'rests_on_default'}
SEVERITIES = ('error', 'look', 'note')   # a case fails on an error; a look makes it need a look (D37); a note is shown and never fails it
SOURCES = ('rule', 'evidence', 'default')   # strongest first; evidence is shown as "seen in a passed run"
ANY_STATE = '*'   # where an effect is excused by another case: the same conditions held, in any state (an item the case does not cite)
NO_LEVEL = 'none'   # a verdict that rests on no rule item: below drafted, never "confirmed"
VERDICTS = ('passes', 'fails', 'needs_look', 'needs_runs')   # needs_runs: needs a look, each reason in no_runs (a check only a passed run could settle; D37)
GRAMMARS = {plain.NAME: plain}
MAX_CASES = 500
MAX_RECORDS = 5000
MAX_RUNS = 50   # runs kept; older ones are dropped
NO_RECORDS = ''   # the records column of a run on no executed records (the case drafter's, from the clauses alone): read back as records_dataset None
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


def _atom_truths(model, world: dict, still: frozenset = frozenset()) -> list:
    truths = []
    for n, atom in enumerate(model.atoms):
        edge = atom if atom['form'] == 'edge' else atom.get('after') if atom['form'] in ('derived', 'timer') else None
        if edge is not None and edge.get('term') in still:
            truths.append(False)
        elif any(world.get(v) is None for v in model.vars[n]):
            truths.append(None)
        else:
            truths.append(model.holds(atom, world))
    return truths


def _flip_truths(model, world: dict, still: frozenset) -> list:
    """_atom_truths, where an edge whose value now (or before) is said and is not the edge's is false whatever the other side: "start_cmd=0" cannot have
    changed from 0 to 1 (D07, a planted negative, stays one that cannot fail). Read only by negatives_fail."""
    truths = _atom_truths(model, world, still)
    for n, atom in enumerate(model.atoms):
        if truths[n] is None and atom['form'] == 'edge':
            now, before = world.get(atom['term']), world.get(atom['term'] + '@before')
            if (now is not None and not model._same(atom['term'], now, atom['to'])) or (before is not None and 'from' in atom and not model._same(atom['term'], before, atom['from'])):
                truths[n] = False
    return truths


def _truth(model, world: dict, still: frozenset = frozenset()):
    """The item's conditions over this world, three-valued: True, False, or None when the steps leave what decides it unsaid. An edge on a term in `still`
    (one nothing in the case gives or sets) did not happen, and no time has passed since it: those conditions are false, not unsaid."""
    return model.decide(model.tree, _atom_truths(model, world, still))


def _top(model, world: dict, still: frozenset = frozenset()) -> frozenset:
    """Which of an item's top-level conditions hold here: its start state ("start") and each member of its when-group ("when.N"). In an any-group, which
    branch fired (R11.1: a sensor fault, a leak or 9 bar)."""
    truths = _atom_truths(model, world, still)
    members = list(model.tree[1])
    named = []
    if model.conditions and model.conditions[0][0] == 'start':
        named.append(('start', members.pop(0)))
    if members:
        named += [(f'when.{i}', m) for i, m in enumerate(members[0][1])]
    return frozenset(key for key, node in named if model.decide(node, truths) is True)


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


def _guard_model(guard: dict, model):
    """A condition inside a result (the until of a hold, the when of a set_when) as a model of its own, over the same vocabulary and states."""
    when = guard if ('all' in guard or 'any' in guard) else {'all': [guard]}
    return rule_levels._Model({'kind': 'state', 'when': when, 'then': {'results': []}}, model.vocabulary, model.states)


class _Trace:
    """A case's steps walked one at a time, so that a rule item is judged at the moment it can hold, not only at the end (P0.7: the case's end state is not
    its start state, and an edge happens at its step). After each step, every item that starts to hold sets what it sets (a state reached, an output) and the
    items are read again, until nothing changes (at most SETTLE rounds): a start edge enters Priming, and R1.2 then reads Priming (R1.3 reads the start edge
    and the time since it, not Priming: the spec names no state for it). What a rule sets is
    known from then on, with the time it was set; a change a rule makes is marked for timers and durations (a timer counts from an output's edge), and is
    not an edge another event rule fires on (an event fires on a change a step makes).

    The simplifications, each on the side of saying "unsaid" rather than guessing: a value a step gives with nothing said before has an unknown value
    before it (an edge on it is unsaid); "x=v for N s" holds v for N s and moves the clock N s, as "wait N s" does; an edge counts at its own step (and
    in the rounds after it), not at later steps; a state rule takes effect when it starts to hold, and an event or a step can change the value after; two
    rules setting one term to two values in one round leave it unknown; a hold (hold_until) ends when its until holds, and the term then takes its other
    value only when its vocabulary has exactly two (an inference, used to read conditions, never shown as what a rule gives), from the next step on: the edge
    that released it is not read again with it (one reset clears the alarm; R8.2, reading the alarm at 0, needs another reset).

    A reference released (R9.2: "when the conditions above no longer hold") is true in the round the item named, having held, sees its conditions (its
    when-group, read through) stop holding: R9.1 takes hold in Priming, stays engaged in Fault while the pressure stays high, and is released at 6 bar."""

    SETTLE = 8

    def __init__(self, steps: list[dict], terms: _Terms, items: dict, models: dict):
        self.terms, self.items, self.models = terms, items, models
        self.state_term = terms.states['terms'][0] if len(terms.states['terms']) == 1 else None
        self.released: dict = {}   # item -> True in the round it is released, None when its conditions are unsaid then, else False
        self.engaged: set = set()   # the items a release names that held and whose conditions have not stopped holding since
        self.pending: list = []   # (term, value held): a hold released at this step; its other value is read from the next step on
        self.fired: dict = {}   # item -> {(its top-level conditions that hold, the state)} at each moment it starts to hold
        self.wrote: dict = {}   # item -> {(term, value)} it set
        self.undone: list = []   # (term, the value before, ((rule, its kind) that set it), the value now, the event that changed it): an event undoing a write
        self.named: dict = {}   # item a release names -> (the model of the whole item, the model of its when-group alone)
        for model in models.values():
            for atom in model.atoms:
                target = model.referred.get(atom['item']) if atom['form'] == 'released' else None
                if target is not None and atom['item'] not in self.named:
                    whole = rule_levels._Model(target, model.vocabulary, model.states, model.referred)
                    when = rule_levels._Model({'kind': 'state', 'when': target['when'], 'then': {'results': []}}, model.vocabulary, model.states,
                                              model.referred) if target.get('when') else None
                    self.named[atom['item']] = (whole, when)
        self.vals: dict = {}
        self.prov: dict = {}   # term -> [(item, within_ms, form)] for the rules that set its value now; [] when a step or an inference did
        self.by_rule: dict = {}   # term -> True when a rule set the value it has now
        self.held: dict = {}
        self.marks: list = []   # (term, from, to, clock) for every edge whose value before is known
        self.fresh: dict = {}   # term -> its value before (None: unknown) for an edge at this step
        self.holds: list = []   # (item, term, value, until model)
        self.clock = 0.0
        self.on: set = set()
        self.ever: set = set()   # the items that held at some moment
        self.frames: list = []   # the world at every round of every step: where a negative is looked for (before a transition too)
        for step in steps:
            self.fresh = {}
            self._release()
            if 'wait_ms' in step:
                self._pass(step['wait_ms'])
            else:
                term = step['term']
                value = terms.value(term, step['value'])
                before = terms.value(term, step['from']) if 'from' in step else self.vals.get(term)
                self._change(term, value, before, known='from' in step or term in self.vals)
                self.prov[term], self.by_rule[term] = [], False
                if 'held_ms' in step:
                    self.held[term] = 0.0
                    self._pass(step['held_ms'])
            self._settle()
        if self.pending:   # a hold the last step released: its other value stands at the end
            self.fresh = {}
            self._release()
            self._settle()
        self.truth = self._truths(self.world())   # at the end

    def _release(self):
        for term, value in self.pending:
            if self.vals.get(term) == value:
                others = [v for v in (self.terms.vocabulary.get(term) or {}).get('values') or [] if v != value]
                self._change(term, others[0] if len(others) == 1 else None, value, known=True, step=False)
                self.prov[term], self.by_rule[term] = [], False
        self.pending = []

    def _pass(self, ms: float):
        self.clock += ms
        for t in self.held:
            self.held[t] += ms

    def _change(self, term, value, before, known: bool, step: bool = True):
        """A step's change is an edge at this step; a rule's change is marked for timers and durations, and is not an edge an event fires on."""
        if known and before is not None and value is not None and before != value:
            self.marks.append((term, before, value, self.clock))
            if step:
                self.fresh[term] = before
            self.held[term] = 0.0
        elif not known or before is None:
            if step:
                self.fresh[term] = None
            self.held.pop(term, None)
        if not step:
            self.fresh.pop(term, None)
        self.vals[term] = value

    def _undoes(self, item_id: str, term: str, value: str):
        """An event that sets an output another rule set to another value, an event or a state rule that holds, undoes that rule's write: kept as a
        conflict to look at, never settled silently by who wrote last (R9.2 reopening a valve a leak shut). A release does not undo the item it names
        (R9.2 returns the valve R9.1 closed: that is what it is for), and a state an event leaves is a transition (R1.3's Fault after R1.1's Priming).
        A state rule counts only if it still holds at the end (judged with the case: _judge_one)."""
        now = self.vals.get(term)
        if now is None or now == value or not self.by_rule.get(term) or term == self.state_term:   # a state an event leaves is a transition, not a conflict
            return
        named = {a['item'] for a in self.models[item_id].atoms if a['form'] == 'released'}
        before = [(j, form) for j, _, form in self.prov.get(term, []) if j != item_id and j not in named and (form == 'event' or j in self.on)]
        if before:
            found = (term, now, tuple(dict.fromkeys(before)), value, item_id)
            if found not in self.undone:
                self.undone.append(found)

    def world(self) -> tuple[dict, dict, list]:
        values = dict(self.vals)
        for t, v in self.vals.items():
            values[t + '@before'] = self.fresh[t] if t in self.fresh else v
        values.update({f'released({i})': self.released.get(i, False) for i in self.named})
        return values, dict(self.held), [(t, a, b, self.clock - at) for t, a, b, at in self.marks]

    def still(self) -> frozenset:
        """The terms nothing in the case has given or set: an edge on one did not happen."""
        return frozenset(self.terms.vocabulary) - set(self.vals)

    def _truths(self, world) -> dict:
        still = self.still()
        return {i: _truth(m, _fill(m, *world), still) for i, m in self.models.items()}

    def _settle(self):
        for _ in range(self.SETTLE):
            still = self.still()
            for item, (whole, when) in self.named.items():   # released: it held, and its conditions stop holding now
                now = _truth(when, _fill(when, *self.world()), still) if when is not None and item in self.engaged else True
                self.released[item] = True if now is False else None if now is None else False
            world = self.world()
            truths = self._truths(world)
            self.frames.append(world)
            newly = [i for i, t in truths.items() if t is True and i not in self.on]
            self.on = {i for i, t in truths.items() if t is True}
            self.ever |= self.on
            for item, (whole, when) in self.named.items():
                holds = truths[item] if item in truths else _truth(whole, _fill(whole, *world), still)
                if holds is True:
                    self.engaged.add(item)
                elif self.released[item] is True:
                    self.engaged.discard(item)
            for item_id in newly:
                self.fired.setdefault(item_id, set()).add((_top(self.models[item_id], _fill(self.models[item_id], *world), still), self.vals.get(self.state_term)))
            writes: dict = {}   # term -> {value: [(item, within, form)]}, state rules first, an event's write replacing theirs
            for kind in ('state', 'event'):
                for item_id in newly:
                    content = self.items[item_id]['content']
                    if content.get('kind') != kind:
                        continue
                    for r in _results(content, self.models[item_id], world, world):
                        if kind == 'event':
                            self._undoes(item_id, r['term'], r['value'])
                        mine = writes.setdefault(r['term'], {})
                        if kind == 'event' and any(f != 'event' for vs in mine.values() for _, _, f in vs):
                            mine.clear()
                        mine.setdefault(r['value'], []).append((item_id, r.get('within_ms'), kind))
                        self.wrote.setdefault(item_id, set()).add((r['term'], r['value']))
                    for r in _then(content):
                        if r['form'] == 'hold_until':
                            self.holds.append((item_id, r['term'], str(r['to']), _guard_model(r['until'], self.models[item_id])))
            released = []
            for hold in self.holds:
                item_id, term, value, until = hold
                if _truth(until, _fill(until, *world)) is True:
                    released.append(hold)
                    if (term, value) not in self.pending:
                        self.pending.append((term, value))
            self.holds = [h for h in self.holds if h not in released]
            changed = False
            for term, by_value in writes.items():
                value = next(iter(by_value)) if len(by_value) == 1 else None   # two values in one round: unknown
                if self.vals.get(term) != value or term not in self.vals:
                    changed = True
                self._change(term, value, self.vals.get(term), known=term in self.vals, step=False)
                rules = [b for vs in by_value.values() for b in vs]
                self.prov[term] = rules if value is not None else []
                self.by_rule[term] = bool(rules) and value is not None
            if not changed and not newly:
                break


def _edge_terms(condition: dict, model) -> list[str]:
    """The terms of the edges a condition of the use check reads (a negative that makes one happen gives that term a value)."""
    return [v[:-len('@before')] for v in condition['reads'] if v.endswith('@before')] + \
           [a['after']['term'] for a in model.atoms if a['form'] in ('derived', 'timer') and f'since_ms({rule_levels._short(a["after"])})' in condition['reads']]


def _then(content: dict) -> list[dict]:
    then = content.get('then') or {}
    return then.get('results', []) if isinstance(then, dict) else then


def _values_of(content: dict, model) -> list[tuple[str, str]]:
    """The (term, value) pairs an item's results name, whatever its conditions: set, hold_until and set_when as written, reach as the state's code."""
    out = []
    state_term = model.state_var if model.state_var != '@state' else None
    codes = (model.states or {}).get('codes', {})
    for r in _then(content):
        if r['form'] in ('set', 'hold_until', 'set_when'):
            out.append((r['term'], str(r['to'])))
        elif r['form'] == 'reach' and state_term and r['state'] in codes:
            out.append((state_term, codes[r['state']]))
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
    evidence = any(r['outcome'] == 'passed' for r in records)   # no passed run: a check that learns from the runs cannot be made (needs_runs)
    seen: set[tuple[str, str]] = set()       # given or observed in a passed record: what a step value is held against
    runs: list[dict] = []   # each passed record: its trigger edges, the world its steps make, and what it observed (an expected value is held against these)
    for r in records:
        if r['outcome'] != 'passed':
            continue
        world = _world(r['steps'], terms)
        seen |= {(k[:-len('@before')] if k.endswith('@before') else k, v) for k, v in world[0].items()}
        run = {'id': r['id'], 'edges': _trigger(world), 'world': world, 'setup': _setup(r['steps'], terms), 'observed': set(), 'timed': {}}
        for cell in r['observed']:
            pair = (cell['term'], terms.value(cell['term'], cell['value']))
            seen.add(pair)
            run['observed'].add(pair)
            if 'within_ms' in cell:
                run['timed'][pair] = min(run['timed'].get(pair, cell['within_ms']), cell['within_ms'])
        runs.append(run)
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
    resting = _resting(records, terms, items, models)
    classes = _level_classes(items, models)
    found = [_judge_one(case, terms, items, models, checks_of, by_clause, seen, runs, version, resting, evidence, classes) for case in cases]
    asserted: dict[tuple, list[str]] = {}   # (item, term, value, where it fired) -> the cases that assert that result where it stands at the end
    for verdict, part in zip((f[0] for f in found), (f[1] for f in found)):
        for key in part['asserted']:
            asserted.setdefault(key, []).append(verdict['id'])
    verdicts, covered = [], set()
    for verdict, part in found:
        _finish(verdict, part, asserted, items)
        verdicts.append(verdict)
        covered |= {c for c in part['covers'] if c[0] not in part['erring'] and c[0] not in part['unsure']}   # unsure: its positive's failing is unknown
    required = []
    for item_id, item in items.items():
        if not item['confirmed'] or item_id not in models:
            continue
        required.append((item_id, 'positive'))
        required += [(item_id, c['key']) for c in checks_of[item_id]['conditions'] if 'negative' in c]
        then = item['content'].get('then')
        if isinstance(then, dict) and then.get('ordered'):
            required.append((item_id, 'order'))   # never covered: the plain columns cannot state an order
    omitted = [r for r in required if r not in covered]
    cells = [c for v in verdicts for c in v['cells']]
    defaults = [c for c in cells if c['source'] == 'default']
    unseen_steps = sum(len(next(ch for ch in v['checks'] if ch['check'] == 'values_seen')['facts'].get('steps', [])) for v in verdicts)
    step_values = sum(v['step_values'] for v in verdicts)
    return {'defaults': {'count': len(defaults), 'of': len(cells)},
            'cases': len(verdicts), 'passes': sum(v['verdict'] == 'passes' for v in verdicts), 'fails': sum(v['verdict'] == 'fails' for v in verdicts),
            'needs_runs': sum(v['verdict'] == 'needs_runs' for v in verdicts), 'evidence': evidence,
            **_tally(verdicts),
            'omissions': {'count': len(omitted), 'of': len(required), 'missing': [{'item': i, 'clause': items[i]['clause'], 'check': k,
                                                                                    **({'why': 'no_order_grammar'} if k == 'order' else {})} for i, k in omitted]},
            'unsupported': {'count': unseen_steps + len(defaults), 'of': step_values + len(cells)},
            'level': _lower(v['level'] for v in verdicts),
            'verdicts': verdicts}


def _resting(records: list[dict], terms: _Terms, items: dict, models: dict) -> dict:
    """{(state, output): (value, [runs])}: the value an output rests at in a state, as the passed runs show it there when no rule gives it and no step set
    it (the valve is 1 in Dosing: T09, T15). Only where every such run agrees."""
    state_term = terms.states['terms'][0] if len(terms.states['terms']) == 1 else None
    found: dict = {}
    for r in records:
        if r['outcome'] != 'passed' or state_term is None:
            continue
        trace = _Trace(r['steps'], terms, items, models)
        state = next((terms.value(c['term'], c['value']) for c in r['observed'] if c['term'] == state_term), trace.vals.get(state_term))
        if state is None:
            continue
        world = trace.world()
        ruled = {(t, trace.vals[t]) for t in trace.prov if trace.by_rule.get(t)}
        for item_id, truth in trace.truth.items():
            if truth is True:
                ruled |= {(x['term'], x['value']) for x in _results(items[item_id]['content'], models[item_id], world, world)}
        given = {s['term'] for s in r['steps'] if 'term' in s}
        for c in r['observed']:
            term, value = c['term'], terms.value(c['term'], c['value'])
            if (terms.vocabulary.get(term) or {}).get('kind') == 'output' and term not in given and (term, value) not in ruled:
                found.setdefault((state, term), {}).setdefault(value, []).append(r['id'])
    return {key: next(iter(by.items())) for key, by in found.items() if len(by) == 1}


def _trigger(world: tuple) -> frozenset:
    """The trigger edges steps make, (term, from, to), in no order: what a run must share with a case for what it observed to count for that case."""
    return frozenset((t, a, b) for t, a, b, _ in world[2])


def _setup(steps: list[dict], terms: _Terms) -> tuple:
    """(the start state, {term: value} for the levels the steps give, the last of each): the start state and the preconditions as the plain grammar writes
    them ("term=value", with or without "for N s", a level; "term=a->b" an edge, the trigger). The start state is the state term's first value (an edge's
    value before). What a run must share with a case to go against a value it expects (_shares)."""
    state_term = terms.states['terms'][0] if len(terms.states['terms']) == 1 else None
    start = next(((terms.value(s['term'], s['from']) if 'from' in s else terms.value(s['term'], s['value'])) for s in steps if s.get('term') == state_term), None)
    return start, {s['term']: terms.value(s['term'], s['value']) for s in steps if 'term' in s and 'from' not in s and s['term'] != state_term}


def _level_classes(items: dict, models: dict) -> dict:
    """{term: [(model, condition)]}: every condition on one term alone (a value, a value set, a threshold; inside a duration too) of the confirmed rule items.
    The truths of these over a level are its class: the values the rules tell apart (8.5 and 8.6 bar are both above R4.1's 8 and below R11.1's 9)."""
    out: dict = {}
    for item_id, model in models.items():
        if not items[item_id].get('confirmed'):
            continue
        for atom in model.atoms:
            for c in _walk(atom):
                if c.get('form') in ('value', 'value_set', 'threshold') and c.get('term'):
                    out.setdefault(c['term'], []).append((model, c))
    return out


def _shares(case_setup: tuple, run_setup: tuple, classes: dict) -> bool:
    """Whether a run has the case's setup (review of 99af8df8: exact matching let any added or nudged level escape the run). Its class, by the conditions the
    confirmed rule items put on one term alone (_level_classes): the same start state; every level both give with the same truth for each such condition (the
    same side of every threshold, in or out of every value set); and a level only one side gives makes none of them true (it can make no rule act). So
    tank_level=50 added to T15's steps still meets T15, and 8.6 bar for its 8.5 does; leak_sensor=0 in Flushing does not meet T22's leak_sensor=1 (R6.3),
    nor does a case that leaves dose_mode unsaid meet T24's dose_mode=6 (R2.3). A term no such condition reads is left out."""
    if case_setup[0] != run_setup[0]:
        return False
    for term in set(case_setup[1]) | set(run_setup[1]):
        a, b = case_setup[1].get(term), run_setup[1].get(term)
        truths = [[m.holds(c, {term: v}) for m, c in classes.get(term, [])] for v in (a, b) if v is not None]
        if (len(truths) == 2 and truths[0] != truths[1]) or (len(truths) == 1 and any(truths[0])):
            return False
    return True


def _context(world: tuple, cited: list, models: dict) -> tuple:
    """The value of every condition of the cited items (a release: those of the item it names too) over the world the steps make: True, False, or None
    where the steps leave it unsaid. What a run must share with a case, with its trigger, for what it observed to count as "seen in a passed run" for it."""
    out = []
    for i in cited:
        model = models.get(i)
        if model is None:
            continue
        read = [model]
        for atom in model.atoms:
            target = model.referred.get(atom['item']) if atom['form'] == 'released' else None
            if target is not None:
                read.append(rule_levels._Model(target, model.vocabulary, model.states, model.referred))
        out += [(i, n, tuple(_atom_truths(m, _fill(m, *world)))) for n, m in enumerate(read)]
    return tuple(out)


def _evidence(case_world: tuple, cited: list, models: dict, runs: list[dict], setup: tuple | None = None, classes: dict | None = None) -> tuple[dict, dict, dict, bool]:
    """What the passed runs observed that counts for this case: ({(term, value): [runs]} from runs with the case's trigger and the same values for the
    conditions of the items it cites; {(term, value): (the fastest it was observed, [runs])} from runs with its trigger: a reaction time needs the edge it
    is measured from, so a case with no edge has none; {(term, value): [runs]} from those of the first that also share the case's setup (`setup`,
    _setup, matched by _shares): the only runs that can go against a value the case expects; and whether any run shares it at all)."""
    edges, context = _trigger(case_world), _context(case_world, cited, models)
    observed: dict = {}
    timed: dict = {}
    shared: dict = {}
    met = False
    for run in runs:
        if run['edges'] != edges:
            continue
        if edges:
            for pair, ms in run['timed'].items():
                best = timed.get(pair)
                timed[pair] = (ms, [run['id']]) if best is None or ms < best[0] else (ms, best[1] + [run['id']]) if ms == best[0] else best
        if _context(run['world'], cited, models) == context:
            same = setup is not None and _shares(setup, run['setup'], classes or {})
            met = met or same
            for pair in run['observed']:
                observed.setdefault(pair, []).append(run['id'])
                if same:
                    shared.setdefault(pair, []).append(run['id'])
    return observed, timed, shared, met


def _met(trace: _Trace, cell: dict, pair: tuple, start, resting: dict | None) -> bool:
    """Whether the walk gives an expected cell: the value the rules or the steps left (with a time a rule gives, for a timed cell), or, where nothing set the
    output, the value it rests at in the state the case starts in."""
    term, value = pair
    now = trace.vals.get(term)
    if now is None:
        rests_at = (resting or {}).get((start, term)) if term not in trace.vals else None
        return rests_at is not None and rests_at[0] == value and 'within_ms' not in cell
    if now != value:
        return False
    return 'within_ms' not in cell or any(within is not None and within <= cell['within_ms'] for _, within, _ in trace.prov.get(term, []))


def severity(check: dict) -> str | None:
    """'error' (the case fails on it), 'note' (shown, never failing the case) or None. A run kept before severities were stored has only ok: a check
    that failed then is read as an error."""
    if 'severity' in check:
        return check['severity']
    return None if check['ok'] else 'error'


def _tally(verdicts: list[dict]) -> dict:
    """The errors and the notes, by kind, over the verdicts given (each kind counted once per case)."""
    out = {}
    for level, name in (('error', 'errors'), ('note', 'notes')):
        by_kind = {KINDS[c]: sum(any(ch['check'] == c and severity(ch) == level for ch in v['checks']) for v in verdicts) for c in CHECKS}
        out[name] = {'count': sum(by_kind.values()), 'cases': sum(any(severity(ch) == level for ch in v['checks']) for v in verdicts),
                     'of_cases': len(verdicts), 'by_kind': by_kind}
    return out


def _check(name: str, errors: bool, notes: bool, facts: dict, look: bool = False) -> dict:
    return {'check': name, 'ok': not errors, 'severity': 'error' if errors else 'look' if look else 'note' if notes else None, 'facts': facts}


def _judge_one(case, terms, items, models, checks_of, by_clause, seen, runs, version, resting=None, evidence=True, classes=None):
    """One case's verdict, before the effects it leaves out are held against the rest of the set (_finish). With no `evidence` (no passed run at all), what
    only a run could settle is listed in the verdict's no_runs, and the case needs a look rather than passing: an expected value a cited item gives on an
    output that, without the item, nothing sets (what it rests at before the trigger is learnt from the runs: positives_fail), and a value that rests on the
    case's reading (only a run that observed another value turns it into an error: values_seen)."""
    trace = _Trace(case['steps'], terms, items, models)
    cited, unknown = [], []
    for given in case['requirements']:
        rid = rule_items.resolve_id(given) if _fold(given).startswith(rule_items.RULE_PREFIX) else None
        found = [rid] if rid in items else by_clause.get(_fold(given), [])
        if not found:
            unknown.append(given)
        cited += [i for i in found if i not in cited]
    # seen in a passed run of this case's trigger and conditions; `shared`: of those, the runs from the case's start state and preconditions too
    setup = _setup(case['steps'], terms)
    observed, timed, shared, met = _evidence(_world(case['steps'], terms), cited, models, runs, setup, classes)
    state_term = terms.states['terms'][0] if len(terms.states['terms']) == 1 else None
    expected: dict[str, list[str]] = {}
    for c in case['expected']:
        expected.setdefault(c['term'], []).append(terms.value(c['term'], c['value']))
    step_given = {s['term']: terms.value(s['term'], s['value']) for s in case['steps'] if 'term' in s}   # the last value each step term was given
    # the end: the state the case asserts it ends in (else the one the steps reach), every other value as the steps and the rules left it
    values, held, edges = trace.world()
    end_values = {**values, **{k + '@before': v for k, v in values.items() if not k.endswith('@before')}}
    if state_term and state_term in expected:
        end_values[state_term] = end_values[state_term + '@before'] = expected[state_term][-1]
    end_values.update({k: False for k in end_values if k.startswith('released(')})   # a release is a moment, over at the end like an edge
    end = (end_values, held, edges)
    still = trace.still()
    at_end = {i: _truth(m, _fill(m, *end), still) for i, m in models.items()}
    # what the rules give at the end: what they set and still stands, and what every state rule that holds at the end sets
    given: dict[tuple[str, str], list] = {}   # (term, value) -> [(item, within)]: where an expected cell's value comes from
    required: dict[str, dict[str, list]] = {}   # term -> {value: [items]}: what the case is to assert
    for term, by in trace.prov.items():
        value = trace.vals.get(term)
        if value is None or not trace.by_rule.get(term):
            continue
        for item_id, within, kind in by:
            given.setdefault((term, value), []).append((item_id, within))
            reach = term == state_term
            if kind == 'event' or reach or at_end.get(item_id) is True:   # a state rule's output stands only while the rule holds
                required.setdefault(term, {}).setdefault(value, []).append(item_id)
    for item_id, truth in at_end.items():
        if truth is not True or items[item_id]['content'].get('kind') != 'state':
            continue
        for r in _results(items[item_id]['content'], models[item_id], end, end):
            given.setdefault((r['term'], r['value']), []).append((item_id, r.get('within_ms')))
            required.setdefault(r['term'], {}).setdefault(r['value'], [])
            if item_id not in required[r['term']][r['value']]:
                required[r['term']][r['value']].append(item_id)
    latched: dict[tuple[str, str], list[str]] = {}   # a latch (first_cause) that holds names these values of its term: which comes first is the case's reading
    for item_id, truth in at_end.items():
        if truth is True:
            for r in _then(items[item_id]['content']):
                if r['form'] == 'first_cause':
                    for v in r['of']:
                        latched.setdefault((r['term'], str(v)), []).append(item_id)
    doubted: dict[tuple[str, str], list[str]] = {}   # what an item the steps leave undecided at the end could give: a value against a rule is then not certain
    for item_id, truth in trace.truth.items():   # only an item the case cites: any other undecided item could give almost any value
        if truth is None and item_id not in trace.ever and item_id in cited:
            for pair in _values_of(items[item_id]['content'], models[item_id]):
                doubted.setdefault(pair, []).append(item_id)
    undoings = []   # an event that undid another rule's write, and the value it undid still stands at the end: that rule gives the value it wrote too
    for term, before, writers, after, item_id in trace.undone:
        by = [j for j, form in writers if form == 'event' or at_end.get(j) is True]   # a state rule's write stands only while it holds
        if by and trace.vals.get(term) == after:
            undoings.append({'term': term, 'before': before, 'by': by, 'after': after, 'item': item_id})
            for j in by:
                if all(k != j for k, _ in given.get((term, before), [])):
                    given.setdefault((term, before), []).append((j, None))
    checks, erring = [], set()
    # version
    named = case['version']
    said = _VERSION.fullmatch(named or '')
    good = said is not None and version is not None and int(said[1]) == version
    checks.append(_check('version', not good, False, {'case': named, 'document': version}))
    # requirements: every id names an item in a form, and the steps decide it; a case that expects what a cited item gives has steps that make it hold
    no_form = [i for i in cited if i not in models]
    undecided, unheld = [], []
    for i in cited:
        if i not in models or i in trace.ever:
            continue
        if trace.truth[i] is None:
            model = models[i]
            world = _fill(model, *trace.world())
            unsaid = list(dict.fromkeys(v for n in range(len(model.atoms)) for v in model.vars[n] if world.get(v) is None))
            # a note, whatever is unsaid: a value the steps never mention rests on what the bench leaves it at, and a level written where the item reads a
            # change ("start_cmd=0 for 5 s", nothing before it) is as much as the plain grammar can say of "no edge" (D26: TC-R1.1-03, Q AI-002 clean). An
            # error is only what the author could fix in the case's own grammar (D27)
            undecided.append({'item': items[i]['clause'] or i, 'unsaid': unsaid})
            continue
        claims = [(t, v) for t, v in _values_of(items[i]['content'], models[i])
                  if v in expected.get(t, []) and step_given.get(t) != v and not any(j != i for j, _ in given.get((t, v), []))]   # another rule gives it: no claim on i
        if claims:
            unheld.append({'item': items[i]['clause'] or i, 'value': terms.shown(*claims[0])})
            erring.add(i)
    checks.append(_check('requirements', not case['requirements'] or unknown or no_form or unheld, bool(undecided),
                         {'unknown': unknown, 'no_form': [items[i]['clause'] or i for i in no_form], 'undecided': undecided, 'unheld': unheld,
                          'none': not case['requirements']}))
    checks.append(_check('readable', bool(case['problems']), False, {'parts': case['problems']}))
    # values seen in a passed record: a step value never seen is coverage, not a defect (a boundary is new by design); an expected value never observed is an
    # error only when no rule gives it either
    step_pairs = list(dict.fromkeys((k[:-len('@before')] if k.endswith('@before') else k, v) for k, v in _world(case['steps'], terms)[0].items()))
    cell_pairs = [(c['term'], terms.value(c['term'], c['value'])) for c in case['expected']]
    unseen_steps = [p for p in step_pairs if p not in seen]
    unseen_cells = [p for p in dict.fromkeys(cell_pairs) if p not in observed]
    ruled = [p for p in unseen_cells if p in given or p in latched]
    # a value no rule gives and no passed run of this case's trigger and conditions observed rests on the case's reading, a note, when the walk does not go
    # against it: the value the walk leaves, set by no rule (the steps gave it and nothing changes it, or a hold released to the other of two values); one a
    # cited item the steps leave undecided may give; one of a term a latch that holds governs (the walk follows neither which cause came first nor when the
    # latch clears); or one of a term nothing in the case gives or sets (it rests on where the bench starts it). Only of a state or an output: an input is
    # what a case gives, never what it can expect. Otherwise (the walk leaves the term at another value, or the term is an input) an error
    latch_terms = {r['term'] for i, t in at_end.items() if t is True for r in _then(items[i]['content']) if r['form'] == 'first_cause'}
    read = {p: 'kept' if trace.vals.get(p[0]) == p[1] and not trace.by_rule.get(p[0]) else 'undecided' if p in doubted else 'latch' if p[0] in latch_terms
            else 'unset' if p[0] not in trace.vals else None for p in cell_pairs
            if p not in given and p not in latched and (terms.is_state(p[0]) or (terms.vocabulary.get(p[0]) or {}).get('kind') == 'output')}
    read = {p: why for p, why in read.items() if why}
    # a passed run with these steps (the case's trigger, the cited items' conditions, and its start state and preconditions: _setup) that observed the term
    # at another value goes against the reading: an error naming the run, never a note (T25 saw the valve at 1 after a reset from Fault: a case expecting 0
    # there is wrong, or the run is). A run from another start state is no evidence against it (D26: T15 in Dosing against a case in Standby)
    against = {p: [(q[1], runs) for q, runs in shared.items() if q[0] == p[0] and q[1] != p[1]] for p in unseen_cells}
    against = {p: other for p, other in against.items() if other}
    read = {p: why for p, why in read.items() if p not in against}
    bare = [p for p in unseen_cells if p not in ruled and p not in read]
    readings = [{'value': terms.shown(*p), 'why': read[p], 'by': [items[i]['clause'] or i for i in doubted.get(p, [])] if read[p] == 'undecided' else []}
                for p in unseen_cells if p in read]
    # no run to go against the reading: with no passed run at all, or none with this case's setup (review of 99af8df8: the check cannot be made, so the case
    # needs a look, never passes)
    no_runs = [] if evidence and met else [{'check': 'values_seen', 'cell': r['value'], 'why': r['why'], **({'setup': True} if evidence else {})} for r in readings]
    checks.append(_check('values_seen', bool(bare), bool(unseen_steps or ruled or readings),
                         {'steps': [terms.shown(*p) for p in unseen_steps], 'expected': [terms.shown(*p) for p in bare],
                          'expected_given': [terms.shown(*p) for p in ruled], 'expected_read': readings,
                          'against': [{'value': terms.shown(*p), 'observed': terms.shown(p[0], v), 'runs': runs[:3]} for p in bare if p in against
                                      for v, runs in against[p]]}))
    # negatives that can fail: a cited item that never holds, in a case that does not expect what it gives; one condition changed alone, at some step, makes it
    # hold. Any item whose result term the case asserts with another value covers the negatives it isolates.
    covers = set()
    stuck, unsure_negatives = [], []
    for item_id, model in models.items():
        if item_id in trace.ever:
            if item_id in cited:
                covers.add((item_id, 'positive'))
            continue
        if trace.truth[item_id] is not False or item_id in erring:
            continue
        results = _values_of(items[item_id]['content'], model)
        contrasted = any(t in expected and v not in expected[t] for t, v in results)
        if item_id not in cited and not contrasted:
            continue
        isolates, unsaid = [], None   # unsaid: the fewest terms left unsaid where a condition changed alone leaves the item undecided
        for c in checks_of[item_id]['conditions']:
            if 'positive' not in c:
                continue
            flipped = {v: c['positive'][v] for v in c['reads']}
            at_last = {**_fill(model, *trace.world()), **flipped}   # the terms the case has given or set by its end
            for frame in trace.frames:
                world = {**_fill(model, *frame), **flipped}
                truths = _flip_truths(model, world, still - set(_edge_terms(c, model)))
                truth = model.decide(model.tree, truths)
                if truth is True:
                    isolates.append(c['key'])
                    break
                left = list(dict.fromkeys(v for n, t in enumerate(truths) if t is None for v in model.vars[n] if world.get(v) is None))
                # undecided only on what the case never says: not a term a later step gives (D06's flow sensor), but a value before a change, a time held,
                # or a term nothing in the case gives or sets
                if truth is None and not any(at_last.get(v) is not None for v in left if v in model.vocabulary):
                    unsaid = left if unsaid is None or len(left) < len(unsaid) else unsaid
        covers |= {(item_id, k) for k in isolates}
        if item_id in cited and not isolates:
            if unsaid is not None:
                # undecided is not "cannot fail": changed alone, a condition leaves the item resting on a term the steps never give (leak_alarm, which only
                # R5.1 sets; how long the run command has been 0). A note naming it (D26: TC-R8.2-06, J AI-039 clean); only a negative every change
                # leaves false is an error
                unsure_negatives.append({'item': items[item_id]['clause'] or item_id, 'unsaid': unsaid})
                continue
            stuck.append(items[item_id]['clause'] or item_id)
            erring.add(item_id)
    checks.append(_check('negatives_fail', bool(stuck), bool(unsure_negatives), {'items': stuck, 'undecided': unsure_negatives}))
    # positives that can fail: a cited item that holds here must be able to fail the case. The steps are walked again without it: an expected value it
    # gives that is then still there, set by no rule (the value it held before: what the steps gave, or what the output rests at in the state the case starts
    # in, passed runs showing it there with no rule giving it), cannot fail; nor can a case where another rule changed back everything the item set (R9.2
    # reopening the valve R9.1 closed) and every expected value comes out the same without it
    start = setup[0]
    held_here = [i for i in cited if i in models and (i in trace.ever or at_end.get(i) is True)]
    unfailing, idle, unsure = [], [], set()
    if held_here:
        now = [_met(trace, c, p, start, resting) for c, p in zip(case['expected'], cell_pairs)]
        for i in held_here:
            without = _Trace(case['steps'], terms, items, {k: m for k, m in models.items() if k != i})
            then = [_met(without, c, p, start, resting) for c, p in zip(case['expected'], cell_pairs)]
            undone = trace.wrote.get(i) and all(trace.vals.get(t) != v and trace.by_rule.get(t) for t, v in trace.wrote[i])
            if undone and all(now) and all(then):
                idle.append(items[i]['clause'] or i)
                no_runs.append({'check': 'positives_fail', 'why': 'undone', 'item': items[i]['clause'] or i})
                unsure.add(i)
                continue
            for c, p, a, b in zip(case['expected'], cell_pairs, now, then):
                if a and b and not without.by_rule.get(p[0]) and any(j == i for j, _ in given.get(p, [])):
                    rests_at = (resting or {}).get((start, p[0])) if p[0] not in without.vals else None
                    unfailing.append({'cell': c['text'], 'item': items[i]['clause'] or i, 'state': terms.shown(state_term, start) if rests_at else None,
                                      'runs': rests_at[1][:3] if rests_at else []})
                    no_runs.append({'check': 'positives_fail', 'why': 'may_not_fail', 'cell': c['text'], 'value': terms.shown(*p),
                                    'item': items[i]['clause'] or i, **unfailing[-1]})
                    unsure.add(i)
                elif (a and not b and not evidence and p[0] not in without.vals and 'within_ms' not in c and start is not None
                      and (terms.vocabulary.get(p[0]) or {}).get('kind') == 'output' and any(j == i for j, _ in given.get(p, []))):
                    # without the item nothing sets the output: whether it already rests at this value in the start state only a passed run can show
                    no_runs.append({'check': 'positives_fail', 'cell': c['text'], 'item': items[i]['clause'] or i, 'state': terms.shown(state_term, start)})
                    unsure.add(i)
    # D37: the adjudicators split on this class (D26: 15 real against 13 and 16 clean), so it is never an error: the case needs a look, with the reason
    # (no_runs), counted apart from passes and fails. The author can still fix it in the case's own grammar (D27)
    checks.append(_check('positives_fail', False, False, {'cells': unfailing, 'items': idle}, look=bool(unfailing or idle)))
    # effects asserted, and values that agree with the rules
    missing, conflicts, contradicts = [], [], []
    # an event that undid another rule's write here: a conflict to look at, naming both, whatever the case asserts; the value it undid is not a contradiction
    # (never last-writer-wins in silence). One the rules' own conflict below already names, both rules on both values (a stop in Dosing: R2.2 still gives
    # the run command 1 at the end, R10.1 gives 0), is not said twice.
    for u in undoings:
        held = required.get(u['term'], {})
        if u['item'] in held.get(u['after'], []) and all(j in held.get(u['before'], []) for j in u['by']):
            continue
        conflicts.append({'term': u['term'], 'gives': [{'value': terms.shown(u['term'], u['before']), 'items': [items[i]['clause'] or i for i in u['by']]},
                                                       {'value': terms.shown(u['term'], u['after']), 'items': [items[u['item']]['clause'] or u['item']], 'undoes': True}],
                          'asserted': terms.shown(u['term'], expected[u['term']][-1]) if u['term'] in expected else None})
    holds_here = set(trace.ever) | {i for i, t in at_end.items() if t is True}
    for term, by_value in required.items():
        values_now = list(by_value)
        shown_values = [{'value': terms.shown(term, v), 'items': [items[i]['clause'] or i for i in by_value[v]]} for v in values_now]
        if term not in expected:
            if len(values_now) == 1:
                missing.append({'term': term, 'value': values_now[0], 'shown': terms.shown(term, values_now[0]), 'items': by_value[values_now[0]],
                                'cited': any(i in cited for i in by_value[values_now[0]])})
            else:
                conflicts.append({'term': term, 'gives': shown_values, 'asserted': None})
            continue
        for w in dict.fromkeys(expected[term]):
            if w in by_value:
                if len(values_now) > 1:
                    conflicts.append({'term': term, 'gives': shown_values, 'asserted': terms.shown(term, w)})
            elif (term, w) in doubted:
                conflicts.append({'term': term, 'gives': shown_values + [{'value': terms.shown(term, w), 'items': [items[i]['clause'] or i for i in doubted[(term, w)]],
                                                                          'undecided': True}], 'asserted': terms.shown(term, w)})
            elif any((u['term'], u['before']) == (term, w) for u in undoings):   # the value an event undid: the conflict above names both
                continue
            elif (term, w) in latched:
                conflicts.append({'term': term, 'gives': shown_values + [{'value': terms.shown(term, w), 'items': [items[i]['clause'] or i for i in latched[(term, w)]],
                                                                          'latch': True}], 'asserted': terms.shown(term, w)})
            else:
                contradicts.append({'cell': terms.shown(term, w), 'gives': shown_values})
                erring |= {i for v in values_now for i in by_value[v]}
    # results in order (R5.1: "in that order"): a case that asserts two or more of them cannot check their order, which the plain columns cannot state (a
    # "within" counts from the trigger, for each alike): a note, never an error (D27); the order is an omission of the set
    unordered = []
    for i in cited:
        then = items[i]['content'].get('then')
        if i not in models or not (isinstance(then, dict) and then.get('ordered')) or not (i in trace.ever or at_end.get(i) is True):
            continue
        pairs = [p for p in _values_of(items[i]['content'], models[i]) if p[1] in expected.get(p[0], [])]
        if len(pairs) > 1:
            unordered.append({'item': items[i]['clause'] or i, 'cells': [terms.shown(*p) for p in pairs]})
    checks.append(_check('order_checked', False, bool(unordered), {'items': unordered}))
    checks.append(_check('agrees', bool(contradicts), bool(conflicts), {'contradicts': contradicts, 'conflicts': conflicts}))
    # the purpose: names only (D25), a note at most
    case_pairs = set(step_pairs) | set(cell_pairs)
    case_terms = {t for t, _ in case_pairs}
    named_here = purpose_names(case['purpose'], terms)
    apart = []
    for n in named_here:
        if (n['value'] is None and n['term'] not in case_terms) or (n['value'] is not None and (n['term'], n['value']) not in case_pairs):
            uses = sorted({terms.shown(t, v) for t, v in case_pairs if t == n['term']})
            apart.append({'named': terms.shown(n['term'], n['value']) if n['value'] is not None else n['term'], 'case': uses})
    checks.append(_check('purpose_terms', False, bool(apart) or not named_here, {'apart': apart, 'nothing_named': not named_here}))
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
            time_source = 'rule' if timed_by else 'evidence' if pair in timed and timed[pair][0] <= c['within_ms'] else 'default'
            source = max(value_source, time_source, key=SOURCES.index)
            by = timed_by if source == 'rule' else [i for i, _ in rules]
        if source == 'rule':
            rests |= set(by)
        by = list(dict.fromkeys(by))
        cells.append({'cell': c['text'], 'source': source, 'by': [items[i]['clause'] or i for i in by] if source == 'rule' else [],
                      'value_source': value_source, 'time_source': time_source, 'value_by': list(dict.fromkeys(items[i]['clause'] or i for i, _ in rules)),
                      'latch': [items[i]['clause'] or i for i in latched.get(pair, [])], 'read': read.get(pair) if 'within_ms' not in c else None,
                      'read_by': [items[i]['clause'] or i for i in doubted.get(pair, [])] if read.get(pair) == 'undecided' else []})
    rests |= {i for i in holds_here if any(i in vs for by_value in required.values() for vs in by_value.values())}
    parts = [{'cell': c['cell'], 'value': c['value_source'], 'time': c['time_source'], 'value_by': c['value_by']} for c in cells if c['source'] == 'default']
    # a default invents what no rule or run gives; a value a latch that holds names among its causes is a note: which cause came first is the case's reading
    named_by_latch = [{'cell': c['cell'], 'by': c['latch']} for c in cells if c['source'] == 'default' and c['latch'] and c['time_source'] in (None, 'rule', 'evidence')]
    # and so is a value, with no time, that rests on the case's reading where the walk does not go against it (see values_seen)
    noted = {n['cell'] for n in named_by_latch}
    reading = [{'cell': c['cell'], 'why': c['read'], 'by': c['read_by']} for c in cells if c['source'] == 'default' and c['read'] and c['cell'] not in noted]
    invented = [p for p in parts if p['cell'] not in noted | {r['cell'] for r in reading}]
    checks.append(_check('no_default', bool(invented), bool(named_by_latch or reading),
                         {'cells': [p['cell'] for p in invented], 'parts': invented, 'named': named_by_latch, 'read': reading}))
    for c in cells:
        del c['value_source'], c['time_source'], c['value_by'], c['latch'], c['read'], c['read_by']
    where: dict = {}   # item -> where it fired here: (its top-level conditions that held, the state), at each moment it started to hold, else at the end

    def fired(i):
        if i not in where:
            where[i] = set(trace.fired.get(i, ()))
            if not where[i] and at_end.get(i) is True:
                where[i].add((_top(models[i], _fill(models[i], *end), still), end_values.get(state_term)))
        return where[i]
    for m in missing:
        m['where'] = {i: sorted(fired(i), key=repr) for i in m['items']}
    asserted_here = {(i, t, v, conditions, state) for t, by_value in required.items() for v, ids in by_value.items() if v in expected.get(t, []) for i in ids
                     for conditions, state in fired(i) for state in (state, ANY_STATE)}
    for t, by_value in required.items():   # what a case asserts where it stands covers that item's positive too
        for v, ids in by_value.items():
            if v in expected.get(t, []):
                covers |= {(i, 'positive') for i in ids if i in trace.ever or at_end.get(i) is True}
    rests = sorted(i for i in rests if i in items)
    verdict = {'id': case['id'], 'purpose': case['purpose'], 'requirements': case['requirements'], 'version': case['version'], 'checks': checks, 'cells': cells,
               'defaults': len(parts), 'step_values': len(step_pairs), 'rests_on': rests, 'level': _lower(items[i]['level'] for i in rests), 'no_runs': no_runs}
    return verdict, {'missing': missing, 'asserted': asserted_here, 'covers': covers, 'erring': erring, 'cited': cited, 'unsure': unsure}


def _guarded(content: dict) -> bool:
    """Whether an item is guarded by the state it holds in: it names a start state, or one of its conditions is a scope."""
    if content.get('start'):
        return True
    stack = [content.get('when')]
    while stack:
        c = stack.pop()
        if isinstance(c, dict):
            if c.get('form') == 'scope':
                return True
            stack += [c.get(k) for k in ('of', 'after')] + list(c.get('all') or []) + list(c.get('any') or [])
    return False


def _finish(verdict: dict, part: dict, asserted: dict, items: dict) -> None:
    """The effects a case leaves out, held against the set: one another case asserts, where it stands there too and where the item fired the same way (the
    same top-level conditions held; for an item the case cites that has a start state or a scope, in the same state too: a case that cites it claims it where
    it starts; an item with neither holds in any state, so the state it fired in does not set it apart: TC-072, R4.1), is a note naming that case (a case may
    test one thing when others cover the rest); one no case asserts so is an error. Then the verdict: fails on an error; needs_runs (needs a look: no run
    evidence) when a check only a passed run could settle was not made (no_runs); passes otherwise (notes never fail a case)."""
    missing, elsewhere = [], []
    for m in part['missing']:
        by = sorted({c for i in m['items'] for conditions, state in m['where'][i]
                     for c in asserted.get((i, m['term'], m['value'], conditions, state if i in part['cited'] and _guarded(items[i]['content']) else ANY_STATE), [])
                     if c != verdict['id']})
        entry = {'items': [items[i]['clause'] or i for i in m['items']], 'cited': m['cited'], 'value': m['shown']}
        if by:
            elsewhere.append({**entry, 'by': by[:3], 'more': max(len(by) - 3, 0)})
        else:
            missing.append(entry)
            part['erring'] |= set(m['items'])
    verdict['checks'].insert(CHECKS.index('effects_asserted'), _check('effects_asserted', bool(missing), bool(elsewhere), {'missing': missing, 'elsewhere': elsewhere}))
    verdict['verdict'] = 'fails' if any(severity(c) == 'error' for c in verdict['checks']) else 'needs_runs' if verdict['no_runs'] else 'passes'


# --- what a check says ----------------------------------------------------------------------------------------------------------------------------------

def _default_says(part: dict) -> str:
    """Which part of one expected cell has no support, the value, the time or both, and what the other part has."""
    nothing_value = tr('没有规则给出这个值，触发和条件与它相同的通过的执行记录里也没有观察到过',
                       'no rule gives the value, and it was never seen in a passed run with this case\'s trigger and conditions')
    nothing_time = tr('没有规则给出这个时间，触发与它相同的通过的执行记录里也没有这么快观察到过',
                      'no rule gives the time, and it was never seen in a passed run that fast (with this case\'s trigger)')
    if part['time'] is None or (part['value'] == 'default' and part['time'] == 'default'):
        why = nothing_value if part['time'] is None else tr(f'{nothing_value}；时间也一样', f'{nothing_value}; nor the time')
    elif part['value'] == 'default':
        why = tr(f'{nothing_value}（时间有依据）', f'{nothing_value} (the time has support)')
    else:
        has = (tr(f'{_list(part["value_by"])} 给出这个值', f'{_list(part["value_by"])} gives the value') if part['value'] == 'rule'
               else tr('这个值在触发和条件与它相同的通过的执行记录里见过', 'the value was seen in a passed run with this case\'s trigger and conditions'))
        why = tr(f'{has}；只有时间没有依据：{nothing_time}', f'{has}; only the time has no support: {nothing_time}')
    return tr(f'{part["cell"]}（{why}）', f'{part["cell"]} ({why})')


def _read_says(r: dict) -> str:
    """One expected value resting on the case's reading, with why the walk does not go against it."""
    why = {'kept': tr('步骤给的值，没有规则改它', 'as the steps leave it; no rule changes it'),
           'undecided': tr(f'{_list(r["by"])} 可能给出它，但步骤没给全，定不了成立不成立', f'{_list(r["by"])} may give it, but the steps leave unsaid whether it holds'),
           'latch': tr('锁存管着这一项：哪个原因先出现、什么时候清掉，是用例自己的理解', 'a latch governs it: which cause came first, and when it clears, is the case\'s reading'),
           'unset': tr('用例里没有任何东西给它值：靠试验台起始的值', 'nothing in the case sets it: it rests on where the bench starts it')}[r['why']]
    return tr(f'{r["value"]}（{why}）', f'{r["value"]} ({why})')


def _list(xs) -> str:
    return ', '.join(str(x) for x in xs)


def _unsaid(var: str) -> str:
    """A variable the steps leave unsaid, in words: a term, its value before a change, how long a condition has held, how long since an edge."""
    if var.endswith('@before'):
        return tr(f'{var[:-7]} 变化之前的值', f'{var[:-7]} before it changes')
    for head, zh, en in (('held_ms(', '{} 持续了多久', 'how long {} has held'), ('since_ms(', '{} 之后过了多久', 'how long since {}'), ('holds(', '{} 成立不成立', 'whether {} holds')):
        if var.startswith(head) and var.endswith(')'):
            inner = var[len(head):-1]
            return tr(zh.format(inner), en.format(inner))
    return var


def _joined(parts: list[str]) -> str:
    text = tr('；'.join(parts), '; '.join(parts))
    return text[:1].upper() + text[1:]


def _gives(g: dict) -> str:
    if g.get('undecided'):
        return tr(f'{_list(g["items"])} 可能给出 {g["value"]}，但步骤没给全，定不了它成立不成立', f'{_list(g["items"])} may give {g["value"]}, but the steps leave unsaid whether it holds')
    if g.get('latch'):
        return tr(f'{_list(g["items"])} 锁存最先出现的原因（{g["value"]} 是其中之一）', f'{_list(g["items"])} latches the first cause ({g["value"]} is one)')
    if g.get('undoes'):
        return tr(f'之后 {_list(g["items"])} 把它改成 {g["value"]}，推翻了前面的规则', f'then {_list(g["items"])} sets {g["value"]}, undoing it')
    return tr(f'{_list(g["items"])} 给出 {g["value"]}', f'{_list(g["items"])} {_verb(g["items"])} {g["value"]}')


def _verb(items) -> str:
    return 'gives' if len(items) == 1 else 'give'


def says(check: dict) -> str:
    """One sentence for a check, in the reader's language, from the facts stored with it: what is wrong (an error), then what is shown only (a note)."""
    f, name, level = check['facts'], check['check'], severity(check)
    ok = level is None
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
            parts.append(tr(f'这些没写成目录里的形式，核对不了：{_list(f["no_form"])}（在需求写清楚之前，这个用例应标为受阻）',
                            f'in no form of the catalogue, so it cannot be checked: {_list(f["no_form"])} (the case is blocked until the requirement is written out)'))
        for u in f['undecided']:
            if isinstance(u, str):   # a run kept before the unsaid parts were stored
                parts.append(tr(f'步骤没给全，定不了 {u} 成立不成立', f'the steps leave unsaid whether {u} holds'))
            else:
                parts.append(tr(f'步骤没给全，定不了 {u["item"]} 成立不成立（没说：{_list(_unsaid(v) for v in u["unsaid"])}）',
                                f'the steps leave unsaid whether {u["item"]} holds (unsaid: {_list(_unsaid(v) for v in u["unsaid"])})'))
        for u in f.get('unheld', []):
            parts.append(tr(f'用例预期 {u["item"]} 给出的 {u["value"]}，但步骤从来没有让 {u["item"]} 成立', f'the case expects what {u["item"]} gives ({u["value"]}), but its steps never make {u["item"]} hold'))
        return _joined(parts)
    if name == 'readable':
        return tr('每一格都读得懂', 'Every cell reads in the grammar') if ok else tr(f'读不懂，核对不了：{_list(p["text"] for p in f["parts"])}', f'Cannot be read, so it cannot be checked: {_list(p["text"] for p in f["parts"])}')
    if name == 'values_seen':
        if ok and level is None:
            return tr('每个步骤值都在通过的执行记录里给过，每个预期值都在触发和条件与它相同的通过的执行记录里观察到过',
                      'Every step value was given in a passed run, and every expected value observed in a passed run with this case\'s trigger and conditions')
        parts = []
        if f['expected']:
            parts.append(tr(f'这些预期值没有规则给出，触发和条件与它相同的通过的执行记录里也没有观察到过（只在步骤里给过不算）：{_list(f["expected"])}',
                            f'no rule gives these, and no passed run with this case\'s trigger and conditions observed them: {_list(f["expected"])} (expected; given only as a step does not count)'))
        for a in f.get('against', []):
            parts.append(tr(f'{a["value"]}：步骤相同的通过的执行记录观察到的是 {a["observed"]}（{_list(a["runs"])}）',
                            f'{a["value"]}: a passed run with these steps observed {a["observed"]} ({_list(a["runs"])})'))
        if f.get('expected_given'):
            parts.append(tr(f'规则给出、但触发和条件与它相同的通过的执行记录里还没有观察到过（覆盖情况，不是缺陷）：{_list(f["expected_given"])}',
                            f'a rule gives these, not yet observed in a passed run with this case\'s trigger and conditions (coverage, not a defect): {_list(f["expected_given"])}'))
        if f.get('expected_read'):
            parts.append(tr(f'没有规则给出、触发和条件与它相同的通过的执行记录里也没观察到过，靠的是用例自己的理解（提示，不是缺陷）：{"；".join(_read_says(r) for r in f["expected_read"])}',
                            f'no rule gives these and no passed run with this case\'s trigger and conditions observed them; they rest on the case\'s reading (a note, not a defect): {"; ".join(_read_says(r) for r in f["expected_read"])}'))
        if f['steps']:
            parts.append(tr(f'这些步骤值还没有在通过的执行记录里给过（覆盖情况，不是缺陷：边界值本来就是新的）：{_list(f["steps"])}',
                            f'not yet given in a passed run: {_list(f["steps"])} (steps; coverage, not a defect: a boundary value is new by design)'))
        return _joined(parts)
    if name == 'negatives_fail':
        if level is None:
            return tr('每个反例都只让一个条件不成立，能失败', 'Each negative makes one condition false alone, so it can fail')
        parts = []
        if f['items']:
            parts.append(tr(f'{_list(f["items"])} 在这里不成立，但只改其中任何一个条件都不会让它成立：这个用例无论那个条件做没做都会通过',
                            f'{_list(f["items"])} does not hold here, and no one of its conditions changed alone makes it hold: the case passes whether or not that condition is built'))
        for u in f.get('undecided', []):
            parts.append(tr(f'看不出 {u["item"]} 的反例能不能失败：只改它的一个条件，它还要看步骤没给的值（没说：{_list(_unsaid(v) for v in u["unsaid"])}）（提示，不是缺陷）',
                            f'cannot tell whether this negative of {u["item"]} can fail: with one of its conditions changed alone, it still reads what the steps leave unsaid ({_list(_unsaid(v) for v in u["unsaid"])}) (a note, not a defect)'))
        return _joined(parts)
    if name == 'positives_fail':
        if ok:
            return tr('引用的每条在这里成立的规则，少了它用例就会失败', 'Without any cited rule item that holds here, the case would fail')
        parts = []
        for c in f['cells']:
            where_zh = f'：{c["state"]} 里本来就是这个值（{_list(c["runs"])}）' if c['state'] else ''
            where_en = f': it is that in {c["state"]} already ({_list(c["runs"])})' if c['state'] else ''
            parts.append(tr(f'预期的值在触发之前就已经是这样，这个用例不会失败：{c["cell"]}（{c["item"]} 给出）不靠 {c["item"]} 也是这个值{where_zh}',
                            f'expected value already held before the trigger; this case cannot fail: {c["cell"]} ({c["item"]}) is that without {c["item"]}{where_en}'))
        if f['items']:
            parts.append(tr(f'{_list(f["items"])} 在这里成立，但它给出的值后来都被别的规则改回去了，少了它每个预期值都不变：这个用例做没做它都会通过',
                            f'{_list(f["items"])} {"holds" if len(f["items"]) == 1 else "hold"} here, but other rules change back what it sets, and every expected value comes out the same without it: the case passes whether or not it is built'))
        return _joined(parts)
    if name == 'order_checked':
        if level is None:
            return tr('没有断言要按顺序出现的几个结果', 'No results that follow in order are asserted')
        lines = [tr(f'这个用例核对不了 {i["item"]} 各结果的先后顺序（{_list(i["cells"])}）：普通的列写不出顺序',
                    f'this case cannot check the order of {i["item"]}\'s results ({_list(i["cells"])}): the plain columns cannot state an order') for i in f['items']]
        return _joined(lines)
    if name == 'effects_asserted':
        if ok and level is None:
            return tr('这里成立的每条规则的结果都断言了', 'Every result of every rule item that holds here is asserted')
        parts = []
        if f['missing']:
            lines = []
            for m in f['missing']:
                named = m.get('items') or [m['item']]   # a run kept before several items could give one value names one
                lines.append(tr(f'{_list(named)}{"" if m["cited"] else "（另一条需求）"} 给出 {m["value"]}', f'{_list(named)}{"" if m["cited"] else " (another requirement)"} {_verb(named)} {m["value"]}'))
            parts.append(tr(f'这些结果在这里也成立，用例没有断言，这套用例里也没有别的用例断言：{"；".join(lines)}',
                            f'these also follow here, the case does not assert them, and no other case in the set does: {"; ".join(lines)}'))
        if f.get('elsewhere'):
            lines = []
            for m in f['elsewhere']:
                more_zh = f' 等 {m["more"] + len(m["by"])} 个用例' if m['more'] else ''
                more_en = f' and {m["more"]} more' if m['more'] else ''
                lines.append(tr(f'{_list(m["items"])} 给出 {m["value"]}（{_list(m["by"])}{more_zh} 断言了）', f'{_list(m["items"])} {_verb(m["items"])} {m["value"]} (asserted in {_list(m["by"])}{more_en})'))
            parts.append(tr(f'这些结果在这里也成立，由别的用例断言：{"；".join(lines)}', f'these also follow here and other cases assert them: {"; ".join(lines)}'))
        return _joined(parts)
    if name == 'agrees':
        if ok and level is None:
            return tr('预期值和这里成立的规则给出的值一致', 'The expected values agree with what the rules that hold here give')
        parts = []
        for c in f['contradicts']:
            parts.append(tr(f'预期 {c["cell"]}，但{"、".join(_gives(g) for g in c["gives"])}', f'it expects {c["cell"]}, but {"; ".join(_gives(g) for g in c["gives"])}'))
        for c in f['conflicts']:
            asserted = (tr(f'用例断言了 {c["asserted"]}', f'the case asserts {c["asserted"]}') if c['asserted'] else tr('用例两个都没断言', 'the case asserts neither'))
            parts.append(tr(f'要看一下的冲突：{"、".join(_gives(g) for g in c["gives"])}；{asserted}', f'a conflict to look at: {"; ".join(_gives(g) for g in c["gives"])}; {asserted}'))
        return _joined(parts)
    if name == 'purpose_terms':
        if ok and level is None:
            return tr('目的和步骤、预期写的是同样的项和值（只比对名字，不读句子：“不是 0”也算写了 0）',
                      'The purpose names the same terms and values as the steps and the expected cells (names only, the sentence is not read: "is not 0" still names 0)')
        if f['nothing_named']:
            return tr('目的里没有写词表里的任何项或状态，没法比对名字（只比对名字，不读句子）', 'The purpose names no term or state of the vocabulary, so there are no names to compare (names only, the sentence is not read)')
        lines = []
        for a in f['apart']:
            if isinstance(a, str):   # a run kept before what the case uses was stored
                lines.append(tr(f'目的写了 {a}，步骤和预期里都没有', f'the purpose names {a}, which neither the steps nor the expected cells name'))
            elif a['case']:
                lines.append(tr(f'目的写的是 {a["named"]}；用例用的是 {_list(a["case"])}', f'the purpose names {a["named"]}; the case uses {_list(a["case"])}'))
            else:
                lines.append(tr(f'目的写的是 {a["named"]}；用例没有写这个项', f'the purpose names {a["named"]}; the case does not name that term'))
        return _joined(lines + [tr('只比对名字，不读句子', 'names only, the sentence is not read')])
    if name == 'no_default':
        if ok and level is None:
            return tr('没有一格靠默认值', 'No expected cell rests on a default')
        parts = []
        if f['parts']:
            parts.append(tr(f'靠默认值：{"；".join(_default_says(p) for p in f["parts"])}', f'resting on a default: {"; ".join(_default_says(p) for p in f["parts"])}'))
        for n in f.get('named', []):
            parts.append(tr(f'{n["cell"]} 没有规则直接给出，但 {_list(n["by"])} 把它列为要锁存的原因之一：哪个先出现是用例自己的理解，要请需求负责人确认',
                            f'{n["cell"]}: no rule gives it as such, but {_list(n["by"])} names it among the causes it latches; which came first is the case\'s reading, for the spec owner to confirm'))
        if f.get('read'):
            parts.append(tr(f'靠默认值，但核对的推演不反对它，是用例自己的理解：{"；".join(_read_says({"value": r["cell"], "why": r["why"], "by": r.get("by", [])}) for r in f["read"])}',
                            f'resting on a default the walk does not go against, the case\'s reading: {"; ".join(_read_says({"value": r["cell"], "why": r["why"], "by": r.get("by", [])}) for r in f["read"])}'))
        return _joined(parts)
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


def run(conn, user: dict | None, payload: dict, who: str | None, records_optional: bool = False, confirmed_only: bool = False) -> dict:
    """POST /api/workspace/case-check {document, cases, records, grammar?, columns?, record_columns?}: the cases of dataset `cases` held against the rule items
    on `document`, with dataset `records` as the executed records; stored with what it read, read back, and returned as GET returns it.
    `records_optional` (the case drafter only, for a set drafted from the clauses alone; the route always names the records): with no `records` in the
    payload, the check runs on no run at all, so no value is ever seen in a passed run; it is kept with no records dataset (records_dataset None).
    `confirmed_only` (the case drafter's: drafting rests on confirmed material, D21): only the confirmed rule items are held against the cases."""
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
    alone = records_optional and payload.get('records') is None   # no executed records: no run is evidence for any value
    records_set = None if alone else _dataset(conn, payload.get('records'), ('执行记录', 'executed records'))
    cases = _read_rows(conn, cases_set, grammar.read_case, columns, MAX_CASES, ('用例', 'cases'))
    records = [] if alone else _read_rows(conn, records_set, grammar.read_record, record_columns, MAX_RECORDS, ('执行记录', 'executed records'))
    if alone:
        record_columns = None
    ids: dict = {}
    for case in cases:   # a case id is read as an object key is (workspace_store._canonical): 7 and 7.0 are one case, 007 is another
        ids.setdefault(_canonical(case['id']), []).append(case['id'])
    repeated = [spellings for key, spellings in ids.items() if key in (None, '') or len(spellings) > 1]
    if repeated:
        shown = '; '.join(' / '.join(s or '(empty)' for s in spellings) for spellings in repeated[:5])
        _refuse(f'用例编号要唯一且不空：{shown}', f'Case ids must be unique and not empty: {shown}', 409)
    items = _items(conn, user, doc['element_id'])
    if confirmed_only:
        items = {i: v for i, v in items.items() if v['confirmed']}
    if not items:
        _refuse(f'《{_content(doc)["name"]}》上还没有{"确认过的" if confirmed_only else ""}规则条目', f'"{_content(doc)["name"]}" has no {"confirmed " if confirmed_only else ""}rule items yet', 409)
    bases = {(i['content']['vocabulary'], json.dumps(i['content'].get('states'), sort_keys=True)) for i in items.values()}
    if len(bases) > 1:
        _refuse('这份文档上的规则条目用了不止一张词表或状态表：一次只能对一张核对', 'The rule items on this document use more than one vocabulary or state map: a check reads one', 409)
    vocabulary, states, _ = rule_items._basis(conn, next(iter(items.values()))['content'], {})
    if vocabulary is None:
        _refuse('规则条目的词表现在读不了', 'The vocabulary of the rule items cannot be read now', 409)
    version = document_answers.version_number(conn, doc['element_id'], _content(doc).get('sha256'))
    result = judge(cases, records, items, vocabulary, states, version)
    result['basis'] = {i: [v['version'], v['state']] for i, v in items.items()}
    if confirmed_only:
        result['confirmed_only'] = True   # read back: an item proposed since is not one the run would have read; one confirmed since is
    result['document_version'] = version
    result['columns'], result['record_columns'] = columns, record_columns   # what the cases and the records were read with, shown with the run
    # fields that each read the other's usual column (steps and observed swapped): allowed, as each reads its own column, but shown with a warning
    result['crossed'] = {'columns': plain.crossed(columns, grammar.COLUMNS), 'record_columns': plain.crossed(record_columns, grammar.RECORD_COLUMNS) if record_columns else []}
    stored = json.dumps(result, ensure_ascii=False, sort_keys=True)
    if not _table(conn):
        conn.execute(_TABLE)
    outer = conn.in_transaction   # a caller that writes more with the run (the case drafter's set) holds the transaction: the run is kept or taken back with it
    if not outer:
        conn.execute('BEGIN IMMEDIATE')
    try:
        made = conn.execute('INSERT INTO case_check_run(document, cases, cases_version, records, records_version, grammar, run_by, run_by_user_id, run_at, result_json) '
                            'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)', (doc['element_id'], cases_set['name'], cases_set['version'], records_set['name'] if records_set else NO_RECORDS,
                                                                      records_set['version'] if records_set else 0, grammar.NAME, who, (user or {}).get('id'), now_text(), stored)).lastrowid
        back = conn.execute('SELECT result_json FROM case_check_run WHERE id = ?', (made,)).fetchone()
        if back is None or back[0] != stored or json.loads(back[0]) != json.loads(stored):
            raise CaseCheckRefused(tr('核对结果读回来和写进去的不一样，没有保存', 'The check did not read back as written, so it was not kept'), 500)
        log_write(conn, who or tr('本机', 'This machine'), f'case_check:{doc["element_id"]}', 'case_check_run',   # which sets it checked, not what it found
                  {'run': made, 'cases': cases_set['name'], 'cases_version': cases_set['version'], 'records': records_set['name'] if records_set else None,
                   'records_version': records_set['version'] if records_set else None})
        conn.execute('DELETE FROM case_check_run WHERE id NOT IN (SELECT id FROM case_check_run ORDER BY id DESC LIMIT ?)', (MAX_RUNS,))
        if not outer:
            conn.execute('COMMIT')
    except BaseException:
        if not outer:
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


def _added(conn, document: str, basis: dict, confirmed_only: bool = False) -> list[str]:
    """The rule items on `document` now that the run did not read, every one whoever may see it (for a run on confirmed items only, the confirmed ones). The
    reason that sends the verdicts back names each by its clause (its id when it has none); only readers whom no rule limits get this far (_may), and they
    see every item."""
    rows = (element_row(conn, e) for (e,) in conn.execute("SELECT element_id FROM element_state WHERE element_id LIKE 'reqrule:%' ORDER BY element_id").fetchall())
    return [r['element_id'] for r in rows if r is not None and r['element_id'] not in basis and _content(r).get('document') == document
            and (not confirmed_only or r['state'] == 'confirmed')]


def _no_runs_says(n: dict) -> str:
    """Why a case needs a look, in one sentence: what a check that needed a passed run could not settle, or (D37) a positive the adjudicators split on."""
    if n.get('why') == 'may_not_fail':
        term, _, value = n['value'].partition('=')
        where_zh = f'在 {n["state"]} 里本来就是 {value}' if n['state'] else f'在触发之前就已经是 {value}'
        where_en = f'already rests at {value} in {n["state"]}' if n['state'] else f'is already {value} before the trigger'
        runs = f'；{_list(n["runs"])}' if n['runs'] else ''
        return tr(f'这个用例可能不会失败：{term} {where_zh}（{n["item"]}{runs}）', f'this case may not be able to fail: {term} {where_en} ({n["item"]}{runs.replace("；", "; ")})')
    if n.get('why') == 'undone':
        return tr(f'这个用例可能不会失败：{n["item"]} 给出的值后来都被别的规则改回去了，少了它每个预期值都不变',
                  f'this case may not be able to fail: other rules change back what {n["item"]} sets, and every expected value comes out the same without it')
    if n['check'] == 'positives_fail':
        return tr(f'没有运行证据：{n["cell"]} 由 {n["item"]} 给出，但没有通过的运行说明它在 {n["state"]} 里触发之前是什么值，所以不知道没有 {n["item"]} 时这条用例会不会失败',
                  f'no run evidence: {n["item"]} gives {n["cell"]}, but no passed run shows what it is in {n["state"]} before the trigger, so whether the case '
                  f'could fail without {n["item"]} is unknown')
    if n.get('setup'):
        return tr(f'没有这个设置的通过的运行：{n["cell"]} 靠用例自己的读法；起始状态、前提、触发和条件都和它相同的通过的运行一个也没有，没法说明它不对',
                  f'no passed run with this setup: {n["cell"]} rests on the case\'s reading, and no passed run with its start state, preconditions, trigger and '
                  f'conditions could show it wrong')
    return tr(f'没有运行证据：{n["cell"]} 靠用例自己的读法，没有通过的运行能说明它不对', f'no run evidence: {n["cell"]} rests on the case\'s reading, and no passed run '
              f'could show it wrong')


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
    added = _added(conn, doc_id, basis, result.pop('confirmed_only', False))
    clauses = {i: (_content(element_row(conn, i)).get('clause') if element_row(conn, i) else None) or i for i in [*basis, *added]}
    # any item of the document added, removed, sent back or changed sends every verdict back: a verdict's effects check read every item, not only those it rests on
    any_moved = [_moved_says(moved[i], clauses[i]) for i in basis if i in moved] + [_moved_says('added', clauses[i]) for i in added]
    items_moved = tr(f'这份文档的规则条目在这次核对后有变动（{"；".join(any_moved)}），任何一条都可能改变这个结论',
                     f'The rule items of the document changed since this run ({"; ".join(any_moved)}), and any of them can change this verdict') if any_moved else None
    sets_moved = []
    for name, version in ((cases_name, cases_version), (records_name, records_version)):
        if name == NO_RECORDS:
            continue   # a run on no executed records: nothing there can move
        now = current_dataset(conn, name)
        if now is None or now['version'] != version:
            sets_moved.append(name)
    verdicts = []
    for v in result.pop('verdicts'):
        why = [_moved_says(moved[i], clauses[i]) for i in v['rests_on'] if i in moved]
        why += [items_moved] if items_moved and not why else []
        why += [tr(f'数据集“{n}”换了版本', f'The dataset "{n}" has a new version') for n in sets_moved]
        checks = [{**c, 'kind': KINDS[c['check']], 'severity': severity(c), 'says': says(c)} for c in v['checks']]
        shown = {**v, 'checks': checks, 'found_then': v['verdict'], 'rests_on': [{'id': i, 'clause': clauses.get(i, i)} for i in v['rests_on']],
                 'drafted': v['level'] in ('drafted', NO_LEVEL), 'no_runs': [{**n, 'says': _no_runs_says(n)} for n in v.get('no_runs', [])]}
        if why:
            shown.update(verdict='needs_look', why=why)
        verdicts.append(shown)
    live = [v for v in verdicts if v['verdict'] != 'needs_look']
    result.pop('defects', None)   # a run kept before errors and notes were told apart
    result.update({k: {**t, 'of_cases': len(verdicts)} for k, t in _tally(live).items()})   # a verdict that needs another look is counted in neither
    result.update(passes=sum(v['verdict'] == 'passes' for v in verdicts), fails=sum(v['verdict'] == 'fails' for v in verdicts),
                  needs_look=sum(v['verdict'] == 'needs_look' for v in verdicts), needs_runs=sum(v['verdict'] == 'needs_runs' for v in verdicts),
                  evidence=result.get('evidence', True))   # a run kept before evidence was told had records
    for m in result['omissions']['missing']:
        m['clause'] = m['clause'] or m['item']
        if m.get('why') == 'no_order_grammar':
            m['says'] = tr(f'{m["clause"]} 各结果的先后顺序：普通的列写不出顺序，要用能给每个输出写时间或先后的用例格式',
                           f'the order of {m["clause"]}\'s results: the plain columns cannot state an order; it needs a grammar with per-output timing or sequence')
    head = {'defaults': result.pop('defaults')}   # the number of defaults comes first
    if drafted_by_model(dataset_origin(conn, cases_name, cases_version)):
        head['drafted_by_model'] = True   # the cases are the case drafter's: each purpose is the model's words (model_text.LABELS)
    elif version_model_written(conn, cases_name, cases_version):
        head['model_written'] = True   # a person's version of them that still holds the model's words (workspace_store.carry_model_marks): labelled the same way
    return {'run': {**head, **result, 'id': run_id, 'document': doc_id, 'document_name': _content(doc)['name'] if doc else None, 'cases_dataset': cases_name,
                    'cases_version': cases_version, 'records_dataset': records_name if records_name != NO_RECORDS else None,
                    'records_version': records_version if records_name != NO_RECORDS else None, 'grammar': grammar, 'run_by': run_by,
                    'run_at': run_at, 'moved': bool(any_moved or sets_moved), 'verdicts': verdicts},
            'checks': list(CHECKS), 'kinds': KINDS, 'grammars': list(GRAMMARS)}
