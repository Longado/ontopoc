"""Rule items: requirement rules written in a closed catalogue of condition forms, each citing one clause of a confirmed document (Definition A, P0.3).

A rule item says: from a start state (optional), when a group of conditions holds, these results follow, in order or not. Every condition and every result
is one form of CATALOGUE, with its fields; nothing else is accepted, and nobody writes an expression. No model is asked anywhere here: a person or an API
caller proposes items, code checks them, a second person confirms them.

- The vocabulary is an object type whose dataset has a `term` column (and optionally `kind`: state, input or output; `values`: a|b|c or lo..hi; `unit`).
  Every term an item names must be in it; one that is not is refused with up to three near matches. A threshold written into a term's name ("tank level
  below 15 %") is refused: it is written as fields (term, op, value, unit).
- The state map is the code meanings of one column (enum:<type>:<column>), confirmed once. Start states, reached states and forbidden transitions are its
  names (either spelling: a meaning's other names count); a condition on a term of kind `state` may name a state and is stored as its code.
- A sentence that fits no form becomes a question: a condition or result in a form the catalogue does not hold (or a proposal that says `no_form`) is stored
  with no structure at all, only the question; it cannot be confirmed. A term one character away from another term of the vocabulary carries a question
  too, which whoever confirms the item answers (`answered`).
- A condition may name another item: "the conditions of R4.1 hold" (refers_to), or the moment the item named, having held, stops holding (released: an
  edge of a reference, so it makes an event rule; "when the conditions above no longer hold").
- Typed links to other items: "verifies", and "uses" to reach a named state.
- No item reads itself, directly or through others (loop_of): a write that would close a loop of references or links is refused, naming the loop (D-2: only to
  someone who may see every item on it). A loop already stored (an older workspace, a restore) holds its items back from confirmation, naming itself, until an
  edit takes one of them out of it; nothing is confirmed by that edit alone.
- A sentence that can be read more than one way may be proposed as 2-4 written readings; it says nothing until a person picks one (choose), and that
  person is recorded as the picked reading's proposer, so while two-person confirmation is on they do not also confirm it (D22.5). API only.
- Every item carries its level (rule_levels): drafted, validated by use (its use check, run when it is put forward, passed) or confirmed (by whom, when,
  two-person or a labelled self-confirmation, and who started it: own or system, when the confirmer said); the lowest over what it reads.

An item is a tracked definition (workspace_store.TRACKED): reqrule:<anchor>-<suffix>, where the anchor is a hash of the document's id and the cited clause
with its number and spacing taken out, never an index. It cites its clause through document_answers.check_quote and reads (element_dep) its document, the
vocabulary type, the state map and the items it refers or links to; so the two-person rule, the changed-since rule and the send-back chain apply as they do to
every definition, and a document sent back, replaced or removed moves its confirmed items to needs another look (document_moved).

Who sees an item: a person who may read its document and see its vocabulary and state-map types and every item it reads, as far as no row or column rule
limits them there, and everything else it reads however deep (rule_levels.nameable); a viewer only confirmed items. Anyone else is told there is no such item."""
from __future__ import annotations

import collections
import difflib
import hashlib
import json
import math
import re
import unicodedata

from ontology_poc_generator import document_answers, reader_rows, rule_levels
from ontology_poc_generator.lang import tr
from ontology_poc_generator.object_types import (
    TypeRefused, _confirmers, _content, _flag, _flag_readers, _visible, element_row, enum_id, held_note, limited_on, one_telling, type_id, write_confirmation)
from ontology_poc_generator.workspace_store import CLAUSE_NUMBER, SelfConfirmation, StaleElement, _quote, current_dataset, element_state_writes

RULE_PREFIX = 'reqrule:'
CONDITION_FORMS = ('value', 'value_set', 'edge', 'duration', 'scope', 'threshold', 'relation', 'derived', 'not', 'refers_to', 'timer', 'released')
RESULT_FORMS = ('set', 'reach', 'set_when', 'first_cause', 'forbidden', 'hold_until')
CATALOGUE = CONDITION_FORMS + RESULT_FORMS + ('ordered',)   # 'ordered': the results follow one another in the order written
EDGE_LIKE = ('edge', 'derived', 'timer', 'released')   # what makes a rule an event rule
REFERENCES = ('refers_to', 'released')   # the forms that name another item: its conditions hold; it held and its conditions stop holding
LINK_KINDS = ('verifies', 'uses')
KINDS = ('event', 'state')
OPS = {'gt': '>', 'ge': '>=', 'lt': '<', 'le': '<='}
TIME_UNITS = {'ms': ('毫秒', 'ms'), 's': ('秒', 's'), 'min': ('分钟', 'min')}
RULE_FIELDS = ('kind', 'start', 'when', 'then', 'links', 'no_form')
PAYLOAD_FIELDS = ('document', 'passage', 'quote', 'suffix', 'vocabulary', 'states', *RULE_FIELDS, 'readings', 'who')
READING_FIELDS = ('kind', 'start', 'when', 'then', 'links')
MAX_MEMBERS, MAX_RESULTS, MAX_LINKS, MAX_VALUES, MAX_TEXT, MAX_TERM, MAX_ITEMS = 20, 10, 10, 50, 200, 80, 5000
MIN_READINGS, MAX_READINGS = 2, 4   # a sentence written more than one way: a person picks one (choose)
STARTED = ('own', 'system')   # who started a confirmation: the person on their own, or a prompt or notice from the system
MIN_QUOTE = 10   # letters or digits: a rule item's quote anchors one clause, so it is longer than an answer's (document_answers.MIN_QUOTE)
DEPTH = 2   # a group may hold groups, which hold conditions only

# (required fields, optional fields) of each form, besides 'form'
FIELDS = {
    'value': ({'term', 'equals'}, set()), 'value_set': ({'term', 'one_of'}, set()), 'edge': ({'term', 'to'}, {'from'}),
    'duration': ({'of'}, {'at_least', 'at_most'}), 'scope': ({'term', 'one_of'}, set()), 'threshold': ({'term', 'op', 'value'}, {'unit'}),
    'relation': ({'left', 'op', 'right'}, {'offset'}), 'derived': ({'after', 'at_least'}, set()), 'not': ({'of'}, set()), 'refers_to': ({'item'}, {'said'}),
    'timer': ({'after', 'at_least'}, set()), 'released': ({'item'}, {'said'}),
    'set': ({'term', 'to'}, {'within'}), 'reach': ({'state'}, {'within'}), 'set_when': ({'term', 'to', 'when'}, {'within'}),
    'first_cause': ({'term', 'of'}, {'until'}), 'forbidden': ({'from', 'to'}, set()), 'hold_until': ({'term', 'to', 'until'}, set()),
}
_ID = re.compile(r'reqrule:[0-9a-f]{12}-[a-z0-9]{1,8}', re.ASCII)
_SUFFIX = re.compile(r'[a-z0-9]{1,8}', re.ASCII)
_RANGE = re.compile(r'\s*(-?\d+(?:\.\d+)?)\s*\.\.\s*(-?\d+(?:\.\d+)?)\s*', re.ASCII)
_NUMBER = re.compile(r'-?\d+(?:\.\d+)?', re.ASCII)
_CLAUSE_END = re.compile(r'[。！？!?]|\.(?=\s|$)')
_CLAUSE_LABEL = re.compile(rf'({CLAUSE_NUMBER})\s+', re.ASCII)   # "R4.1 ", "4.1.2 ": a clause's own number (workspace_store.CLAUSE_NUMBER)
_THRESHOLD_IN_NAME = re.compile(
    r'[<>=≤≥]|\d\s*(%|‰|bar|l/h|°|pct)|(?<![A-Za-z])(above|below|over|under|exceeds?|greater|less|more|than|gt|ge|lt|le|pct|max|min|limit)[\s_\-]*\d'
    r'|(超过|低于|高于|大于|小于|不足|不低于|不高于)\s*\d|\d\s*(以上|以下)', re.IGNORECASE)


class RuleItemRefused(ValueError):
    """A rule item request that cannot be served: str() says why, in the asker's language; `status` is the HTTP status; `near`, for a term not in the
    vocabulary, its near matches (up to three)."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status
        self.near: list[str] = []


def _refuse(zh: str, en: str, status: int = 400):
    raise RuleItemRefused(tr(zh, en), status)


ECHO_KEPT = 300   # characters of a given value a refusal repeats


def shown(value) -> str:
    """A given value as a refusal repeats it: at most ECHO_KEPT characters, then how many more there were."""
    text = str(value)
    if len(text) <= ECHO_KEPT:
        return text
    return text[:ECHO_KEPT] + tr(f'…（另有 {len(text) - ECHO_KEPT} 字）', f'…({len(text) - ECHO_KEPT} more)')


def _fold(text: str) -> str:
    return unicodedata.normalize('NFKC', text).casefold().strip()


# --- ids and clauses ----------------------------------------------------------------------------------------------------------------------------------

def resolve_id(given) -> str | None:
    """The one reading of a rule item id, for every route and every reference: NFKC, trimmed, case folded, the prefix added when it was left out. None for
    anything that is not the shape of an id; whether the item exists is the caller's question."""
    if not isinstance(given, str):
        return None
    text = _fold(given)
    if not text.startswith(RULE_PREFIX):
        text = RULE_PREFIX + text
    return text if _ID.fullmatch(text) else None


def clause_of(text: str, quote: str) -> tuple[str, str | None]:
    """(the clause of `text` that holds `quote`, its own number or None). A clause ends after 。！？!? or after a full stop followed by a space or the end; a
    full stop inside a number ("4.1", "2.5 s") ends nothing."""
    at = text.index(quote)
    end = at + len(quote)
    ends = [m.end() for m in _CLAUSE_END.finditer(text)]
    start = max([e for e in ends if e <= at], default=0)
    stop = min([e for e in ends if e >= end], default=len(text))
    clause = text[start:stop].strip()
    found = _CLAUSE_LABEL.match(clause)
    return clause, found.group(1) if found else None


def anchor(document_id: str, clause: str) -> str:
    """The clause's anchor: its document and its words, with its own number, case and spacing taken out (a renumbered clause keeps its anchor)."""
    text = unicodedata.normalize('NFKC', clause).strip()
    found = _CLAUSE_LABEL.match(text)
    if found:
        text = text[found.end():]
    text = re.sub(r'\s+', ' ', text).casefold().strip()
    return hashlib.sha256(f'{document_id}\n{text}'.encode()).hexdigest()[:12]


def item_id(document_id: str, clause: str, suffix: str) -> str:
    return f'{RULE_PREFIX}{anchor(document_id, clause)}-{suffix}'


# --- the vocabulary and the state map ----------------------------------------------------------------------------------------------------------------

def read_vocabulary(rows) -> dict[str, dict]:
    """{term: {'kind', 'values' (a list, or None), 'range' ((low, high), or None), 'unit'}} from rows with a `term` column."""
    out = {}
    for row in rows:
        term = (row.get('term') or '').strip()
        if not term:
            continue
        raw = (row.get('values') or '').strip()
        bounds = _RANGE.fullmatch(raw)
        out[term] = {'kind': (row.get('kind') or '').strip().lower() or None,
                     'values': None if bounds or not raw else [v.strip() for v in raw.split('|') if v.strip()],
                     'range': (float(bounds[1]), float(bounds[2])) if bounds else None, 'unit': (row.get('unit') or '').strip() or None}
    return out


def read_states(values, vocabulary: dict | None = None) -> dict:
    """The state map from the meanings of a state column ([{value, label, other_names?}]): {'labels': {code: name}, 'names': {folded name or other name: name},
    'codes': {name: code}, 'terms': the vocabulary's terms of kind state (whose values are its codes)}."""
    labels, names = {}, {}
    for entry in values or []:
        labels[entry['value']] = entry['label']
        for name in (entry['label'], *(entry.get('other_names') or [])):
            names[_fold(name)] = entry['label']
    return {'labels': labels, 'names': names, 'codes': {label: code for code, label in labels.items()},
            'terms': sorted(t for t, info in (vocabulary or {}).items() if info['kind'] == 'state')}


def _one_apart(a: str, b: str) -> bool:
    a, b = a.casefold(), b.casefold()
    if a == b or abs(len(a) - len(b)) > 1:
        return False
    if len(a) == len(b):
        return sum(x != y for x, y in zip(a, b)) == 1
    short, long_ = (a, b) if len(a) < len(b) else (b, a)
    return any(long_[:i] + long_[i + 1:] == short for i in range(len(long_)))


def near_misses(vocabulary: dict, terms=None) -> list[tuple[str, str]]:
    """Pairs of vocabulary terms one character apart (each pair sorted), only those with one of `terms` in them when given."""
    names = sorted(vocabulary)
    wanted = names if terms is None else sorted(terms)
    pairs = {tuple(sorted((t, o))) for t in wanted for o in names if o != t and _one_apart(t, o)}
    return sorted(pairs)


# --- the validator -------------------------------------------------------------------------------------------------------------------------------------

def _unknown_forms(node, out: set) -> set:
    """The form names in a proposal's conditions and results that the catalogue does not hold."""
    if isinstance(node, dict):
        form = node.get('form')
        if isinstance(form, str) and form not in CONDITION_FORMS + RESULT_FORMS:
            out.add(form)
        for value in node.values():
            _unknown_forms(value, out)
    elif isinstance(node, list):
        for value in node:
            _unknown_forms(value, out)
    return out


def _number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


class _Check:
    def __init__(self, vocabulary: dict, states: dict | None, targets, self_id: str | None, self_label: str | None = None):
        self.vocabulary, self.states, self.targets, self.self_id, self.self_label = vocabulary, states, targets, self_id, self_label
        self.terms: set[str] = set()
        self.edges = 0

    # fields
    def fields(self, node, form: str, where: str) -> None:
        required, optional = FIELDS[form]
        given = set(node) - {'form'}
        missing, extra = sorted(required - given), sorted(given - required - optional)
        if missing:
            _refuse(f'{where}（{form}）少了 {"、".join(missing)}', f'{where} ({form}) is missing {", ".join(missing)}')   # the catalogue's own names
        if extra:
            _refuse(f'{where}（{form}）没有 {shown("、".join(map(str, extra)))} 这些字段', f'{where} ({form}) has no field {shown(", ".join(map(str, extra)))}')

    def term(self, name, where: str) -> str:
        if not isinstance(name, str) or not name.strip() or len(name) > MAX_TERM:
            _refuse(f'{where}要写一个词表里的词（term），最多 {MAX_TERM} 个字', f'{where} needs a term of the vocabulary, at most {MAX_TERM} characters')
        if _THRESHOLD_IN_NAME.search(_fold(name)):   # folded first: a fullwidth "＜" or "１５" is the same threshold
            _refuse(f'“{name}”把阈值写进了词名：阈值要写成字段（term、op、value、unit），例如 term 为 tank_level、op 为 lt、value 为 15',
                    f'"{name}" has a threshold written into the term name: write the threshold as fields (term, op, value, unit), for example term tank_level, op lt, value 15')
        if name not in self.vocabulary:
            close = [t for t in sorted(self.vocabulary) if _one_apart(name, t)]
            close += [t for t in difflib.get_close_matches(name, list(self.vocabulary), n=3, cutoff=0.6) if t not in close]
            close = close[:3]
            quoted_zh, quoted_en = '、'.join(f'“{c}”' for c in close), ', '.join(f'"{c}"' for c in close)
            hint = tr(f'；最接近的是 {quoted_zh}', f'; the closest are {quoted_en}') if close else ''
            refused = RuleItemRefused(tr(f'“{name}”不在词表里{hint}', f'"{name}" is not in the vocabulary{hint}'))
            refused.near = close   # the same near matches, as a list, for a caller that lists them (rule_drafter)
            raise refused
        self.terms.add(name)
        return name

    def value(self, term: str, given, where: str) -> str:
        if not isinstance(given, str) or not given.strip() or len(given) > MAX_TERM:
            _refuse(f'{where}：取值要照词表写成文字（不是数字），最多 {MAX_TERM} 个字', f'{where}: a value is written as text, as the vocabulary lists it, at most {MAX_TERM} characters')
        info = self.vocabulary[term]
        if info['kind'] == 'state' and self.states and given not in self.states['labels'] and _fold(given) in self.states['names']:
            given = self.states['codes'][self.states['names'][_fold(given)]]   # a state named: its code
        if info['values'] is not None and given not in info['values']:
            listed = ', '.join(info['values'][:12])
            _refuse(f'{where}：“{given}”不是“{term}”的取值（{listed}）', f'{where}: "{given}" is not a value of "{term}" ({listed})')
        if info['range'] is not None and (not _NUMBER.fullmatch(given) or not info['range'][0] <= float(given) <= info['range'][1]):
            _refuse(f'{where}：“{given}”不在“{term}”的范围 {info["range"][0]:g}..{info["range"][1]:g} 里', f'{where}: "{given}" is outside the range of "{term}" ({info["range"][0]:g}..{info["range"][1]:g})')
        return given

    def values(self, term: str, given, where: str, least: int, field: str = 'one_of') -> list[str]:
        """The values of the list field `field` (one_of of a value set or a scope, of of a first cause)."""
        if not isinstance(given, list) or not least <= len(given) <= MAX_VALUES:
            _refuse(f'{where}：{field} 要写 {least} 到 {MAX_VALUES} 个取值', f'{where}: {field} needs {least} to {MAX_VALUES} values')
        out = [self.value(term, v, where) for v in given]
        if len(set(out)) != len(out):
            _refuse(f'{where}：{field} 里有重复的取值', f'{where}: {field} repeats a value')
        return out

    def state(self, name, where: str) -> str:
        if self.states is None:
            _refuse(f'{where}写了状态，但没有给状态表（states）', f'{where} names a state, but no state map (states) was given')
        if not isinstance(name, str) or _fold(name) not in self.states['names']:
            close = difflib.get_close_matches(name if isinstance(name, str) else '', sorted(self.states['codes']), n=3, cutoff=0.6)
            hint = tr(f'；最接近的是 {"、".join(close)}', f'; the closest are {", ".join(close)}') if close else ''
            _refuse(f'{where}：“{shown(name)}”不是状态表里的状态{hint}', f'{where}: "{shown(name)}" is not a state of the state map{hint}')
        return self.states['names'][_fold(name)]

    def time(self, given, where: str) -> dict:
        if not (isinstance(given, dict) and set(given) == {'value', 'unit'} and _number(given['value']) and given['value'] > 0):
            _refuse(f'{where}：时间写成 {{value, unit}}，value 大于 0', f'{where}: a time is written as {{value, unit}}, value above 0')
        if not isinstance(given['unit'], str) or given['unit'] not in TIME_UNITS:
            _refuse(f'{where}：时间单位“{shown(given["unit"])}”不认识（{"、".join(TIME_UNITS)}）', f'{where}: the time unit "{shown(given["unit"])}" is not known ({", ".join(TIME_UNITS)})')
        return {'value': given['value'], 'unit': given['unit']}

    def ranged(self, name, where: str) -> str:
        term = self.term(name, where)
        if self.vocabulary[term]['range'] is None:
            _refuse(f'{where}：“{term}”是一列取值，不是一个范围：请写成值或取值集合', f'{where}: "{term}" has a value list, not a range: write it as a value or a value set')
        return term

    def item(self, given) -> str:
        found = resolve_id(given)
        if found is None or found not in self.targets:
            _refuse(f'没有“{shown(given)}”这条规则条目', f'There is no rule item "{shown(given)}"')
        if found == self.self_id:
            raise RuleItemRefused(_loop_words([self.self_label or found] * 2, closing=True), 409)
        return found

    def output(self, name, where: str) -> str:
        term = self.term(name, where)
        if self.vocabulary[term]['kind'] == 'input':
            _refuse(f'{where}：结果只能置输出或状态，“{term}”是输入（input）', f'{where}: a result sets an output or a state; "{term}" is an input')
        return term

    # conditions and groups
    def group(self, node, depth: int, where: str, inner: bool = False) -> dict:
        if not (isinstance(node, dict) and len(node) == 1 and next(iter(node)) in ('all', 'any')):
            _refuse(f'{where}要写成 {{"all": [...]}} 或 {{"any": [...]}}', f'{where} is written as {{"all": [...]}} or {{"any": [...]}}')
        how, members = next(iter(node.items()))
        least = 2 if how == 'any' else 1
        if not isinstance(members, list) or not least <= len(members) <= MAX_MEMBERS:
            _refuse(f'{where}：“{how}”组要有 {least} 到 {MAX_MEMBERS} 项', f'{where}: an "{how}" group holds {least} to {MAX_MEMBERS} members')
        out = []
        for member in members:
            if isinstance(member, dict) and ('all' in member or 'any' in member):
                if depth >= DEPTH:
                    _refuse(f'{where}：组最多套两层；更深的请拆成两条规则条目', f'{where}: groups nest two levels at most; write deeper ones as two rule items')
                out.append(self.group(member, depth + 1, where, inner))
            else:
                out.append(self.condition(member, where, top=depth == 1 and how == 'all' and not inner, inner=inner))
        return {how: out}

    def condition(self, node, where: str, top: bool = False, inner: bool = False) -> dict:
        if not isinstance(node, dict) or not isinstance(node.get('form'), str):
            _refuse(f'{where}：每个条件要写明形式（form）', f'{where}: each condition names its form')
        form = node['form']
        if form in RESULT_FORMS:
            _refuse(f'{where}：“{shown(form)}”是结果的形式，不是条件', f'{where}: "{shown(form)}" is a form of result, not of condition')
        self.fields(node, form, where)
        out = {'form': form}
        if form == 'value':
            term = self.term(node['term'], where)
            out.update(term=term, equals=self.value(term, node['equals'], where))
        elif form in ('value_set', 'scope'):
            term = self.term(node['term'], where)
            if form == 'value_set' and isinstance(node['one_of'], list) and len(node['one_of']) == 1:
                _refuse(f'{where}：只有一个取值，请写成值（value）', f'{where}: a single value is written as a value, not a value set')
            if form == 'scope' and not top:
                _refuse(f'{where}：适用范围（scope）只能写在最外层的“all”组里', f'{where}: a scope stands only in the outermost "all" group')
            out.update(term=term, one_of=self.values(term, node['one_of'], where, 2 if form == 'value_set' else 1))
        elif form == 'edge':
            term = self.term(node['term'], where)
            out['term'] = term
            if 'from' in node:
                out['from'] = self.value(term, node['from'], where)
            out['to'] = self.value(term, node['to'], where)
            if out.get('from') == out['to']:
                _refuse(f'{where}：边沿的前后取值不能一样', f'{where}: an edge changes from one value to another')
            if not inner:
                self.edges += 1
        elif form == 'threshold':
            term = self.ranged(node['term'], where)
            if not isinstance(node['op'], str) or node['op'] not in OPS:   # a list or a dict from a model is refused, not looked up
                _refuse(f'{where}：op 只能是 {"、".join(OPS)}', f'{where}: op is one of {", ".join(OPS)}')
            low, high = self.vocabulary[term]['range']
            if not _number(node['value']) or not low <= node['value'] <= high:
                _refuse(f'{where}：阈值 {shown(node["value"])} 不在“{term}”的范围 {low:g}..{high:g} 里，或不是数', f'{where}: the threshold {shown(node["value"])} is not a number in the range of "{term}" ({low:g}..{high:g})')
            out.update(term=term, op=node['op'], value=node['value'])
            if 'unit' in node:
                if node['unit'] != self.vocabulary[term]['unit']:
                    _refuse(f'{where}：单位“{shown(node["unit"])}”不是“{term}”的单位', f'{where}: the unit "{shown(node["unit"])}" is not the unit of "{term}"')
                out['unit'] = node['unit']
        elif form == 'relation':
            left, right = self.ranged(node['left'], where), self.ranged(node['right'], where)
            if left == right or not isinstance(node['op'], str) or node['op'] not in OPS:
                _refuse(f'{where}：两边是两个不同的量，op 只能是 {"、".join(OPS)}', f'{where}: two different quantities, and op is one of {", ".join(OPS)}')
            if self.vocabulary[left]['unit'] != self.vocabulary[right]['unit']:
                _refuse(f'{where}：“{left}”和“{right}”的单位不同', f'{where}: "{left}" and "{right}" have different units')
            out.update(left=left, op=node['op'], right=right)
            if 'offset' in node:
                if not _number(node['offset']):
                    _refuse(f'{where}：offset 要是一个数', f'{where}: offset is a number')
                out['offset'] = node['offset']
        elif form == 'duration':
            if ('at_least' in node) == ('at_most' in node):
                _refuse(f'{where}：持续时间写 at_least 或 at_most 其中一个', f'{where}: a duration has one of at_least or at_most')
            of = node['of']
            if not isinstance(of, dict) or of.get('form') in ('duration', 'scope', 'not', *REFERENCES, *EDGE_LIKE) or 'all' in of or 'any' in of:
                _refuse(f'{where}：持续的是一个值、取值集合、阈值或量之间的关系', f'{where}: what lasts is a value, a value set, a threshold or a relation between quantities')
            bound = 'at_least' if 'at_least' in node else 'at_most'
            out.update({'of': self.condition(of, where, inner=True), bound: self.time(node[bound], where)})
        elif form in ('derived', 'timer'):
            after = node['after']
            if not isinstance(after, dict) or after.get('form') != 'edge':
                _refuse(f'{where}：{form} 从一个边沿（edge）开始计时', f'{where}: a {form} condition counts from an edge')
            edge = self.condition(after, where, inner=True)
            output = self.vocabulary[edge['term']]['kind'] == 'output'
            if form == 'timer' and not output:
                _refuse(f'{where}：计时器从一个输出（output）的边沿开始；“{edge["term"]}”不是输出（请用 derived）', f'{where}: a timer starts from the edge of an output; "{edge["term"]}" is not an output (use derived)')
            if form == 'derived' and output:
                _refuse(f'{where}：从输出“{edge["term"]}”的边沿开始的是计时器（timer）', f'{where}: counting from the edge of the output "{edge["term"]}" is a timer')
            out.update(after=edge, at_least=self.time(node['at_least'], where))
            if not inner:
                self.edges += 1
        elif form == 'not':
            of = node['of']
            if not isinstance(of, dict) or of.get('form') in ('not', 'scope') or 'all' in of or 'any' in of:
                _refuse(f'{where}：否定的是一个条件（不是组，不是否定，不是适用范围）', f'{where}: what is negated is one condition (not a group, a negation or a scope)')
            if of.get('form') in EDGE_LIKE:   # an edge is a moment, not a condition that holds: "it did not just change" is written as the value it holds
                _refuse(f'{where}：边沿（edge、derived、timer、released）是一个瞬间，不能否定：请写成它保持的值',
                        f'{where}: an edge (edge, derived, timer, released) is a moment and cannot be negated: write the value it holds instead')
            out['of'] = self.condition(of, where, inner=True)
        elif form in REFERENCES:   # released: the moment the item named, having held, stops holding (an edge of a reference)
            out['item'] = self.item(node['item'])
            if 'said' in node:
                if not isinstance(node['said'], str) or not node['said'].strip() or len(node['said']) > 60:
                    _refuse(f'{where}：said 是原文怎么指的（例如“R4.1”或“上面的条件”），最多 60 个字', f'{where}: said is how the text points to it ("R4.1", "the conditions above"), at most 60 characters')
                out['said'] = node['said']
            if form == 'released' and not inner:
                self.edges += 1
        else:   # the catalogue's condition forms are all above: a new one must be written here, never invented by a proposal
            raise AssertionError(form)
        return out

    def guard(self, node, where: str) -> dict:
        """A condition inside a result (set_when, the until of a latch or a hold): one condition or a group."""
        if isinstance(node, dict) and ('all' in node or 'any' in node):
            return self.group(node, 2, where, inner=True)
        return self.condition(node, where, inner=True)

    def result(self, node, where: str) -> dict:
        if not isinstance(node, dict) or not isinstance(node.get('form'), str):
            _refuse(f'{where}：每个结果要写明形式（form）', f'{where}: each result names its form')
        form = node['form']
        if form in CONDITION_FORMS:
            _refuse(f'{where}：“{shown(form)}”是条件的形式，不是结果', f'{where}: "{shown(form)}" is a form of condition, not of result')
        self.fields(node, form, where)
        out = {'form': form}
        if form in ('set', 'set_when', 'hold_until'):
            term = self.output(node['term'], where)
            out.update(term=term, to=self.value(term, node['to'], where))
            if form == 'set_when':
                out['when'] = self.guard(node['when'], where)
            if form == 'hold_until':
                out['until'] = self.guard(node['until'], where)
        elif form == 'reach':
            out['state'] = self.state(node['state'], where)
        elif form == 'first_cause':
            term = self.output(node['term'], where)
            out.update(term=term, of=self.values(term, node['of'], where, 2, 'of'))
            if 'until' in node:
                out['until'] = self.guard(node['until'], where)
        elif form == 'forbidden':
            out.update({'from': self.state(node['from'], where), 'to': self.state(node['to'], where)})
            if out['from'] == out['to']:
                _refuse(f'{where}：禁止的转换要从一个状态到另一个状态', f'{where}: a forbidden transition goes from one state to another')
        else:
            raise AssertionError(form)
        if 'within' in node:
            out['within'] = self.time(node['within'], where)
        return out

    def link(self, node, where: str) -> dict:
        if not isinstance(node, dict) or node.get('kind') not in LINK_KINDS:
            _refuse(f'{where}：链接的种类只能是 {"、".join(LINK_KINDS)}（写的是“{shown(node.get("kind") if isinstance(node, dict) else node)}”）',
                    f'{where}: a link is of kind {", ".join(LINK_KINDS)} (given "{shown(node.get("kind") if isinstance(node, dict) else node)}")')
        allowed = {'kind', 'to', 'state'} if node['kind'] == 'uses' else {'kind', 'to'}
        if set(node) != allowed:
            _refuse(f'{where}：“uses”链接写 to 和它用来到达的状态（state）；“verifies”链接只写 to',
                    f'{where}: a "uses" link has to and the state it uses the item to reach; a "verifies" link has to only')
        out = {'kind': node['kind'], 'to': self.item(node['to'])}
        if node['kind'] == 'uses':
            out['state'] = self.state(node['state'], where)
        return out


def validate(proposal: dict, vocabulary: dict, states: dict | None = None, targets=frozenset(), self_id: str | None = None, self_label: str | None = None) -> dict:
    """The rule item as stored: {'kind', 'start', 'when', 'then': {'ordered', 'results'}, 'links', 'questions'}, or RuleItemRefused saying what is wrong.
    `vocabulary` (read_vocabulary) and `states` (read_states) are what its terms and states are checked against; `targets` holds the ids of the items it may
    refer or link to; `self_id` is its own id, which it may not refer or link to (409, naming it by `self_label`, its clause). A proposal with a form outside the
    catalogue, or one that says `no_form`, comes back as a question with no structure."""
    if not isinstance(proposal, dict):
        _refuse('规则条目要写成一个 JSON 对象', 'A rule item is a JSON object')
    unknown = sorted(_unknown_forms([proposal.get('when'), proposal.get('then')], set()))
    if unknown or 'no_form' in proposal:
        note = proposal.get('no_form')
        if note is not None and (not isinstance(note, str) or not note.strip() or len(note) > MAX_TEXT):
            _refuse(f'no_form 写一句为什么写不进目录，最多 {MAX_TEXT} 个字', f'no_form says in one sentence why it fits no form, at most {MAX_TEXT} characters')
        return {'kind': None, 'start': None, 'when': None, 'then': None, 'links': [],
                'questions': [{'key': 'no_form', 'kind': 'no_form', 'forms': unknown, 'note': note}]}
    check = _Check(vocabulary, states, targets, self_id, self_label)
    kind = proposal.get('kind')
    if kind not in KINDS:
        _refuse('kind 要写 event（事件规则）或 state（状态规则）', 'kind is event or state')
    start = check.state(proposal['start'], tr('起始状态', 'The start state')) if proposal.get('start') is not None else None
    when = check.group(proposal['when'], 1, tr('条件', 'The condition')) if proposal.get('when') is not None else None
    then = proposal.get('then')
    ordered = isinstance(then, dict) and then.get('ordered') is True
    if isinstance(then, dict):
        if set(then) != {'ordered', 'results'} or not isinstance(then['ordered'], bool):
            _refuse('then 写成结果的列表，或 {ordered, results}', 'then is a list of results, or {ordered, results}')
        then = then['results']
    if not isinstance(then, list) or not (2 if ordered else 1) <= len(then) <= MAX_RESULTS:
        _refuse(f'then 要有 1 到 {MAX_RESULTS} 个结果；有先后的至少 2 个', f'then holds 1 to {MAX_RESULTS} results; ordered results are 2 or more')
    results = [check.result(r, tr('结果', 'A result')) for r in then]
    links = proposal.get('links') or []
    if not isinstance(links, list) or len(links) > MAX_LINKS:
        _refuse(f'links 最多 {MAX_LINKS} 个', f'links hold at most {MAX_LINKS}')
    links = [check.link(link, tr('链接', 'A link')) for link in links]
    if len({json.dumps(link, sort_keys=True) for link in links}) != len(links):
        _refuse('同一个链接写了两次', 'The same link is written twice')
    if kind == 'event' and not check.edges:
        _refuse('事件规则（event）要有一个边沿（edge、derived、timer 或 released）条件；没有的是状态规则（state）',
                'An event rule has an edge condition (edge, derived, timer or released); one without is a state rule')
    if kind == 'state' and check.edges:
        _refuse('有边沿（edge、derived、timer 或 released）条件的是事件规则（event），不是状态规则（state）', 'A rule with an edge condition (edge, derived, timer or released) is an event rule')
    questions = [{'key': f'near:{a}|{b}', 'kind': 'near_miss', 'terms': [a, b]} for a, b in near_misses(vocabulary, check.terms)]
    return {'kind': kind, 'start': start, 'when': when, 'then': {'ordered': ordered, 'results': results}, 'links': links, 'questions': questions}


def forms_used(item: dict) -> list[str]:
    """The catalogue forms an item is written in, sorted."""
    found: set[str] = set()

    def walk(node):
        if isinstance(node, dict):
            if isinstance(node.get('form'), str):
                found.add(node['form'])
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)
    walk([item.get('when'), item.get('then')])
    then = item.get('then')
    if isinstance(then, dict) and then.get('ordered') is True:   # then may be a plain list of results, as a proposal writes it
        found.add('ordered')
    return sorted(found & set(CATALOGUE))


def targets_of(item: dict) -> list[str]:
    """The items an item refers or links to."""
    found: list[str] = []

    def walk(node):
        if isinstance(node, dict):
            if node.get('form') in REFERENCES:
                found.append(node['item'])
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)
    walk([item.get('when'), item.get('then')])
    found += [t for reading in item.get('readings') or [] for t in targets_of(reading)]   # written readings, chosen or not: the item shows them all
    return sorted(set(found) | {link['to'] for link in item.get('links') or []})


def loop_of(conn, element_id: str, targets) -> list[str] | None:
    """The shortest loop `element_id` is on when it reads `targets`: [element_id, what it reads, ..., element_id], following what every other rule item reads as
    stored (targets_of: references, releases, links and written readings); None when there is none. Breadth first, each item read once, so a loop that does
    not pass through `element_id` ends the walk as well."""
    targets = sorted({t for t in targets if isinstance(t, str)})
    if element_id in targets:
        return [element_id, element_id]
    came: dict[str, str | None] = {t: None for t in targets}
    queue = collections.deque(targets)
    while queue:
        node = queue.popleft()
        found = conn.execute('SELECT content_json FROM element_state WHERE element_id = ?', (node,)).fetchone() if node.startswith(RULE_PREFIX) else None
        if found is None or not found[0]:
            continue
        for nxt in targets_of(json.loads(found[0])):
            if nxt == element_id:
                path = [node]
                while came[path[-1]] is not None:
                    path.append(came[path[-1]])
                return [element_id, *reversed(path), element_id]
            if nxt not in came:
                came[nxt] = node
                queue.append(nxt)
    return None


def _loop_words(names: list[str] | None, closing: bool) -> str:
    """What a loop of references is told as: `names` its items' names, first and last the same (None: one of them is kept from the reader, so none is named);
    `closing` for a write that would close it, else for a loop already stored."""
    if names is None:
        if closing:
            return tr('这样会和你看不到的规则条目连成一个引用环：规则不能依赖自己', "This would close a loop of references through rule items you cannot see: a rule can't depend on itself")
        return tr('它和你看不到的规则条目连成了一个引用环：规则不能依赖自己，环上的条目都确认不了，要等其中一条改掉',
                  "It is in a loop of references through rule items you cannot see: a rule can't depend on itself, so none of them can be confirmed until one is edited out of the loop")
    chain = ' → '.join(names)
    if closing:
        if len(names) == 2:
            return tr(f'{chain}：规则不能依赖自己；请改为指向定义本身', f"{chain}: a rule can't depend on itself; point it at the definition instead")
        return tr(f'{chain}：规则不能依赖自己；请把其中一条改为指向定义本身', f"{chain}: a rule can't depend on itself; point one of them at the definition instead")
    return tr(f'{chain}：规则不能依赖自己，这个环上的规则条目都确认不了；请改其中一条，让它不再引用环里的条目（例如改为指向定义本身）',
              f"{chain}: a rule can't depend on itself, so the items of this loop cannot be confirmed; edit one of them so it no longer refers into the loop (point it at the definition instead)")


def loop_note(conn, user: dict | None, loop: list[str], closing: bool = False, own: str | None = None) -> str:
    """A loop (loop_of) told to this person: each item named by its clause (or its id) when they may see every item on it, else none of them (D-2). `own`
    (closing): the clause of the item being written, which its writer names themselves."""
    names = []
    for n, element_id in enumerate(loop):
        if closing and n in (0, len(loop) - 1):
            names.append(own or element_id)
            continue
        row = element_row(conn, element_id)
        if not visible(conn, row, user):
            return _loop_words(None, closing)
        names.append(_content(row).get('clause') or element_id)
    return _loop_words(names, closing)


# --- what an item says -------------------------------------------------------------------------------------------------------------------------------

def _num(value) -> str:
    return str(int(value)) if float(value).is_integer() and abs(value) < 1e15 else repr(value)


def _time(t: dict) -> str:
    return tr(f'{_num(t["value"])} {TIME_UNITS[t["unit"]][0]}', f'{_num(t["value"])} {TIME_UNITS[t["unit"]][1]}')


def _said_value(term: str, value: str, states: dict | None) -> str:
    label = states['labels'].get(value) if states and term in states.get('terms', ()) else None
    return f'{value} ({label})' if label else value


def _list(values) -> str:
    return tr('、'.join(values), ', '.join(values))


def _says_condition(c: dict, states: dict | None) -> str:
    form = c['form']
    if form == 'value':
        v = _said_value(c['term'], c['equals'], states)
        return tr(f'{c["term"]} 为 {v}', f'{c["term"]} is {v}')
    if form == 'value_set':
        return tr(f'{c["term"]} 为 {_list(c["one_of"])} 之一', f'{c["term"]} is one of {_list(c["one_of"])}')
    if form == 'scope':
        return tr(f'仅限 {c["term"]} 为 {_list(c["one_of"])} 之一', f'only where {c["term"]} is one of {_list(c["one_of"])}')
    if form == 'edge':
        to = _said_value(c['term'], c['to'], states)
        if 'from' in c:
            was = _said_value(c['term'], c['from'], states)
            return tr(f'{c["term"]} 从 {was} 变为 {to}', f'{c["term"]} changes from {was} to {to}')
        return tr(f'{c["term"]} 变为 {to}', f'{c["term"]} changes to {to}')
    if form == 'threshold':
        return f'{c["term"]} {OPS[c["op"]]} {_num(c["value"])}{" " + c["unit"] if c.get("unit") else ""}'
    if form == 'relation':
        offset = c.get('offset') or 0
        return f'{c["left"]} {OPS[c["op"]]} {c["right"]}{f" - {_num(-offset)}" if offset < 0 else f" + {_num(offset)}" if offset > 0 else ""}'
    if form == 'duration':
        of, t = _says_condition(c['of'], states), _time(c.get('at_least') or c.get('at_most'))
        return (tr(f'{of}，持续至少 {t}', f'{of} for at least {t}') if 'at_least' in c else tr(f'{of}，持续至多 {t}', f'{of} for at most {t}'))
    if form == 'derived':
        return tr(f'{_says_condition(c["after"], states)} 之后至少 {_time(c["at_least"])}', f'at least {_time(c["at_least"])} after {_says_condition(c["after"], states)}')
    if form == 'timer':
        return tr(f'输出 {_says_condition(c["after"], states)} 之后至少 {_time(c["at_least"])}', f'at least {_time(c["at_least"])} after the output {_says_condition(c["after"], states)}')
    if form == 'not':
        return tr(f'并非（{_says_condition(c["of"], states)}）', f'not ({_says_condition(c["of"], states)})')
    if form == 'refers_to':
        named = c.get('said') or c['item']
        return tr(f'{named} 的条件成立', f'the conditions of {named} hold')
    if form == 'released':
        if c.get('said'):
            return tr(f'{c["said"]} 不再成立', f'{c["said"]} stop holding')
        return tr(f'{c["item"]} 成立过、其条件不再成立', f'the conditions of {c["item"]}, having held, stop holding')
    raise AssertionError(form)


def _says_group(g: dict, states: dict | None, nested: bool = False) -> str:
    how, members = next(iter(g.items()))
    parts = [_says_group(m, states, True) if 'all' in m or 'any' in m else _says_condition(m, states) for m in members]
    joined = (tr(' 且 ', ' and ') if how == 'all' else tr(' 或 ', ' or ')).join(parts)
    return tr(f'（{joined}）', f'({joined})') if nested and len(parts) > 1 else joined


def _says_guard(node: dict, states: dict | None) -> str:
    return _says_group(node, states) if 'all' in node or 'any' in node else _says_condition(node, states)


def _says_result(r: dict, states: dict | None) -> str:
    form = r['form']
    if form == 'set':
        said = tr(f'把 {r["term"]} 置为 {_said_value(r["term"], r["to"], states)}', f'set {r["term"]} to {_said_value(r["term"], r["to"], states)}')
    elif form == 'reach':
        said = tr(f'进入 {r["state"]}', f'enter {r["state"]}')
    elif form == 'set_when':
        said = tr(f'若 {_says_guard(r["when"], states)}，把 {r["term"]} 置为 {r["to"]}', f'if {_says_guard(r["when"], states)}, set {r["term"]} to {r["to"]}')
    elif form == 'first_cause':
        until = tr(f'，直到 {_says_guard(r["until"], states)}', f', until {_says_guard(r["until"], states)}') if 'until' in r else ''
        said = tr(f'把 {_list(r["of"])} 中最先发生的一个锁存在 {r["term"]}{until}', f'latch in {r["term"]} the first of {_list(r["of"])} to occur{until}')
    elif form == 'forbidden':
        said = tr(f'不得从 {r["from"]} 直接进入 {r["to"]}', f'never go directly from {r["from"]} to {r["to"]}')
    elif form == 'hold_until':
        said = tr(f'把 {r["term"]} 保持为 {r["to"]}，直到 {_says_guard(r["until"], states)}', f'hold {r["term"]} at {r["to"]} until {_says_guard(r["until"], states)}')
    else:
        raise AssertionError(form)
    return said + (tr(f'，在 {_time(r["within"])} 内', f' within {_time(r["within"])}') if 'within' in r else '')


def question_says(q: dict) -> str:
    if q['kind'] == 'reading':
        return tr('这句话写成了几种读法：由一个人选一种（被选的读法记在选的人名下）。', 'This sentence is written in more than one reading: a person picks one (the reading picked is put forward in their name).')
    if q['kind'] == 'no_form':
        forms = tr(f'（{"、".join(q["forms"])}）', f' ({", ".join(q["forms"])})') if q.get('forms') else ''
        return tr(f'这句话写不进目录里的任何形式{forms}：要由人决定怎么读，不新造形式。', f'This sentence fits no form of the catalogue{forms}: a person decides how to read it; no form is invented.')
    a, b = q['terms']
    return tr(f'词表里的“{a}”和“{b}”只差一个字符：确认这一条用的是哪一个。', f'The vocabulary has "{a}" and "{b}", one character apart: confirm which one this item means.')


def says(item: dict, states: dict | None = None) -> str:
    """The item in one sentence, in the asker's language. A value of a term of kind state is followed by its state's name when the state map is given."""
    if item.get('then') is None:
        return ' '.join(question_says(q) for q in item.get('questions') or [] if q['kind'] in ('no_form', 'reading'))
    results = [_says_result(r, states) for r in item['then']['results']]
    done = tr('依次：' + '；然后 '.join(results), 'in this order, ' + '; then '.join(results)) if item['then']['ordered'] else tr('；', '; ').join(results)
    lead = ''
    if item.get('start'):
        lead += tr(f'从 {item["start"]} 起，', f'From {item["start"]}, ')
    if item.get('when'):
        lead += tr(f'当 {_says_group(item["when"], states)} 时：', f'{"when" if lead else "When"} {_says_group(item["when"], states)}: ')
    if not lead:
        done = done[:1].upper() + done[1:]
    kind = tr('事件规则' if item['kind'] == 'event' else '状态规则', 'Event rule' if item['kind'] == 'event' else 'State rule')
    return tr(f'{kind}。{lead}{done}。', f'{kind}. {lead}{done}.')


# --- in the workspace -------------------------------------------------------------------------------------------------------------------------------

def _builder(user: dict | None) -> bool:
    return user is None or user.get('role') in ('builder', 'admin')


def _types_of(content: dict) -> list[str]:
    return [type_id(content['vocabulary']), *([type_id(content['states']['type'])] if content.get('states') else [])]


def reads(content: dict) -> list[str]:
    """What an item reads (element_dep): its document, its vocabulary type, its state map and the items it refers or links to."""
    states = content.get('states')
    return sorted({content['document'], type_id(content['vocabulary']), *([enum_id(states['type'], states['column'])] if states else []), *targets_of(content)})


def visible(conn, row: dict | None, user: dict | None, seen: frozenset = frozenset()) -> bool:
    """Whether this person may see the item: its document (a builder also one since removed), its vocabulary and state-map types with no row or column rule
    limiting them there, and every item it reads; a viewer, only a confirmed one."""
    if row is None or not row['element_id'].startswith(RULE_PREFIX):
        return False
    content = _content(row)
    doc = element_row(conn, content['document'])
    if not (document_answers.may_read(conn, user, doc) or (doc is None and _builder(user))):
        return False
    if user is not None and user.get('role') == 'viewer' and row['state'] != 'confirmed':
        return False
    for t in _types_of(content):
        found = element_row(conn, t)
        if found is None or not _visible(conn, found, user):
            return False
    if limited_on(conn, row, user):
        return False
    if not rule_levels.nameable(conn, row['element_id'], user):   # anything else it reads, however deep, that is kept from them: fail closed
        return False
    return all(t in seen or visible(conn, element_row(conn, t), user, seen | {row['element_id']}) for t in targets_of(content))


class _Visible:
    """The ids of the items this person may see, asked one at a time (what an item may refer or link to)."""

    def __init__(self, conn, user):
        self.conn, self.user = conn, user

    def __contains__(self, element_id) -> bool:
        return isinstance(element_id, str) and visible(self.conn, element_row(self.conn, element_id), self.user)


def _type_row(conn, english, user: dict | None, what: tuple[str, str]) -> dict:
    row = element_row(conn, type_id(english)) if isinstance(english, str) and english else None
    if row is None or not _visible(conn, row, user):
        _refuse(f'没有“{english}”这个{what[0]}对象类型', f'There is no object type "{english}" for the {what[1]}')
    return row


def _vocabulary_of(conn, english, user: dict | None, whole: bool = False) -> tuple[dict, dict | None, dict]:
    """(the vocabulary type's row, its current dataset, the vocabulary read from it): the terms of the rows `user` may read (every row for None). A term only
    rows a rule keeps from them hold is not in their vocabulary, so it is refused, and never named as a near match, as a term no row holds."""
    row = _type_row(conn, english, user, ('词表', 'vocabulary'))
    dataset = current_dataset(conn, _content(row)['dataset'])
    if dataset is None:
        records = []
    elif whole:   # an item's standing on the team's data (_basis): every row, whoever's request it is in
        records = [r for _, r in reader_rows.everything(conn, dataset, 'integrity')]
    else:   # the rows `user` reads (reader_rows)
        records = [r for _, r in reader_rows.rows(conn, dataset, reader_rows.reader_of(conn, user))]
    if dataset is None or (dataset['rows_stored'] and 'term' not in [c[1] for c in conn.execute(f'PRAGMA main.table_info({_quote(dataset["table_name"])})')]):
        _refuse(f'词表“{english}”的数据要有 term 这一列', f'The data of the vocabulary "{english}" needs a term column')
    return row, dataset, read_vocabulary(records)


def _states_of(conn, ref, vocabulary: dict, user: dict | None) -> tuple[dict | None, dict | None]:
    """(the state map's row, the state map) for {type, column}, or (None, None) when none is named."""
    if ref is None:
        return None, None
    if not (isinstance(ref, dict) and set(ref) == {'type', 'column'} and all(isinstance(v, str) for v in ref.values())):
        _refuse('states 写成 {type, column}：哪个对象类型的哪一列的含义是状态表', 'states is {type, column}: the type and column whose code meanings are the state map')
    _type_row(conn, ref['type'], user, ('状态表', 'state map'))
    row = element_row(conn, enum_id(ref['type'], ref['column']))
    if row is None or not row['content_json']:
        _refuse(f'“{ref["type"]}”的“{ref["column"]}”还没有含义，不能当状态表', f'"{ref["column"]}" of "{ref["type"]}" has no meanings yet, so it is no state map')
    return row, read_states(_content(row)['values'], vocabulary)


def _cited(conn, user: dict | None, document, passage, quote) -> tuple[dict, dict]:
    """(the document's row, the passage) after code found the quote word for word in that passage of a confirmed document this person may read."""
    row = element_row(conn, document) if isinstance(document, str) and document.startswith(document_answers.DOCUMENT_PREFIX) else None
    if not document_answers.may_read(conn, user, row):
        _refuse('引用的文档没有：没有这份文档', 'The cited document is not there: there is no such document')
    name = _content(row)['name']
    if row['state'] != 'confirmed':
        _refuse(f'《{name}》还没有确认：只能引用确认过的文档', f'"{name}" is not confirmed: only a confirmed document can be cited', 409)
    found = next((p for p in document_answers._passages(conn, document) if p['id'] == passage), None) if isinstance(passage, str) else None
    if found is None:
        _refuse(f'《{name}》里没有“{passage}”这个段落', f'"{name}" has no passage "{passage}"')
    problem = document_answers.check_quote(quote, found['text'])[0] if isinstance(quote, str) else 'short'
    if problem == 'short' or (problem is None and sum(ch.isalnum() for ch in quote) < MIN_QUOTE):
        _refuse(f'引用太短，定不了是哪一条款：至少要有 {MIN_QUOTE} 个字母、汉字或数字', f'The quote is too short to anchor a clause: it needs at least {MIN_QUOTE} letters or digits')
    if problem == 'missing':
        _refuse(f'引用在《{name}》{found["where"]}的原文里找不到：要一字不差', f'The quote is not in "{name}", {found["where"]}: it must be word for word')
    return row, found


def _set_reads(conn, element_id: str, depends_on: list[str]) -> None:
    conn.execute('DELETE FROM element_dep WHERE element_id = ?', (element_id,))
    conn.executemany('INSERT OR IGNORE INTO element_dep(element_id, depends_on) VALUES (?, ?)', [(element_id, d) for d in depends_on])


def _readings(given, vocabulary: dict, states: dict | None, targets, self_id: str, self_label: str | None = None) -> dict:
    """An item written as 2-4 readings of its sentence ([{kind, start?, when?, then, links?}]), each checked like a proposal and in a form of the catalogue,
    no two the same: stored with no reading in force and a question, until a person picks one (choose)."""
    if not isinstance(given, list) or not MIN_READINGS <= len(given) <= MAX_READINGS:
        _refuse(f'readings 写 {MIN_READINGS} 到 {MAX_READINGS} 种读法', f'readings holds {MIN_READINGS} to {MAX_READINGS} readings')
    out = []
    for n, reading in enumerate(given, 1):
        if not isinstance(reading, dict) or set(reading) - set(READING_FIELDS):
            _refuse(f'第 {n} 种读法只写 {"、".join(READING_FIELDS)}', f'Reading {n} has only {", ".join(READING_FIELDS)}')
        read = validate(reading, vocabulary, states, targets, self_id, self_label)
        if read['then'] is None:
            _refuse(f'第 {n} 种读法要写成目录里的形式（{"、".join(read["questions"][0]["forms"]) or "no_form"}）', f'Reading {n} is written in forms of the catalogue ({", ".join(read["questions"][0]["forms"]) or "no_form"})')
        out.append(read)
    if len({json.dumps({k: r[k] for k in READING_FIELDS}, sort_keys=True) for r in out}) != len(out):
        _refuse('有两种读法是一样的', 'Two of the readings are the same')
    return {'kind': None, 'start': None, 'when': None, 'then': None, 'links': [], 'questions': [{'key': 'reading', 'kind': 'reading'}], 'readings': out}


def _write(conn, user: dict | None, row: dict | None, element_id: str, content: dict, who: str | None) -> None:
    """The item put forward as `content` by `who` (its proposer), from the version read (row), with what it reads and its use check (rule_levels); a confirmed
    one goes back and what reads it needs another look. Refused (409, nothing written) when what it reads would put it on a loop of references (loop_of),
    looked for inside the write transaction, so two writes cannot close one between them."""
    was_confirmed = row is not None and row['state'] == 'confirmed'
    label = content.get('clause')
    try:
        with one_telling(conn), element_state_writes(conn, [(element_id, 'checked', None, who, content, None, who)], {element_id: row['version']} if row else None):
            loop = loop_of(conn, element_id, targets_of(content))
            if loop:
                raise RuleItemRefused(loop_note(conn, user, loop, closing=True, own=label), 409)
            _set_reads(conn, element_id, reads(content))
            rule_levels.record(conn, element_id, content)
            if was_confirmed:
                _flag_readers(conn, element_id, tr(f'它读到的规则条目 {label or element_id} 改了', f'The rule item {label or element_id} it reads was changed'), [])
    except StaleElement:
        _refuse('它在你看过之后被改了，请刷新后重新看一遍', 'It was changed after you looked at it. Refresh and look again', 409)


def propose(conn, user: dict | None, payload: dict, who: str | None, drafted: dict | None = None) -> dict:
    """POST /api/workspace/rule-items {document, passage, quote, suffix?, vocabulary, states?, kind, start?, when?, then, links?} (or no_form, or readings: 2-4
    ways of reading the sentence, one of which a person picks): the item put forward by `who`, waiting for a second person, with its use check (rule_levels).
    The same clause and suffix is the same item: different content is a change (a confirmed one goes back, and what reads it needs another look); the same
    content changes nothing (but a use check made stale by a new vocabulary is run again).
    `drafted` ({agent, model, prompt_version, by}): a model's draft, through the same checks, kept with that mark (it stays drafted: rule_levels.own_level) and
    only as a new item: one already on this clause and suffix is never written over (409). A person proposing the item again takes the mark off."""
    if not _builder(user):
        _refuse('提出规则条目要搭建者', 'Proposing a rule item needs a builder', 403)
    extra = sorted(set(payload) - set(PAYLOAD_FIELDS))
    if extra:
        _refuse(f'规则条目没有这些字段：{"、".join(extra)}', f'A rule item has no field {", ".join(extra)}')
    suffix = payload.get('suffix', 'a')
    if not isinstance(suffix, str) or not _SUFFIX.fullmatch(suffix):
        _refuse('suffix 写 1 到 8 个小写字母或数字（同一条款的第几条）', 'suffix is 1 to 8 lower-case letters or digits (which item of the clause)')
    doc, found = _cited(conn, user, payload.get('document'), payload.get('passage'), payload.get('quote'))
    _, _, vocabulary = _vocabulary_of(conn, payload.get('vocabulary'), user)
    _, states = _states_of(conn, payload.get('states'), vocabulary, user)
    clause, label = clause_of(found['text'], payload['quote'])
    element_id = item_id(doc['element_id'], clause, suffix)
    if 'readings' in payload:
        if any(k in payload for k in RULE_FIELDS):
            _refuse(f'写了 readings 就不写 {"、".join(RULE_FIELDS)}：读法在 readings 里', f'With readings, {", ".join(RULE_FIELDS)} are not given: each reading holds its own')
        rule = _readings(payload['readings'], vocabulary, states, _Visible(conn, user), element_id, label)
    else:
        rule = validate({k: payload[k] for k in RULE_FIELDS if k in payload}, vocabulary, states, _Visible(conn, user), element_id, label)
    content = {'document': doc['element_id'], 'passage': payload['passage'], 'quote': payload['quote'], 'sha256': _content(doc)['sha256'],
               'clause': label, 'anchor': anchor(doc['element_id'], clause), 'vocabulary': payload['vocabulary'], 'states': payload.get('states'), **rule}
    row = element_row(conn, element_id)
    if row is not None and not visible(conn, row, user):
        _refuse('这一条款上已经有一条你看不到的规则条目：换一个 suffix', 'There is a rule item on this clause you cannot see: use another suffix', 409)
    if drafted is not None:
        if row is not None:
            _refuse('这一条款上这个 suffix 已经有规则条目：起草不覆盖已有的条目', 'There is already a rule item on this clause with this suffix: a draft never writes over one', 409)
        content['drafted'] = drafted
    if row is not None and _content(row) == content:
        rule_levels.refresh(conn, row)
        return view(conn, user, element_row(conn, element_id))
    if row is None and conn.execute("SELECT COUNT(*) FROM element_state WHERE element_id LIKE 'reqrule:%'").fetchone()[0] >= MAX_ITEMS:
        _refuse(f'一个工作区最多 {MAX_ITEMS} 条规则条目', f'A workspace holds at most {MAX_ITEMS} rule items')
    _write(conn, user, row, element_id, content, who)
    return view(conn, user, element_row(conn, element_id))


def choose(conn, user: dict | None, payload: dict, who: str | None) -> dict:
    """POST /api/workspace/rule-items/choose {id, version, reading}: `who` picks one of the item's written readings (0-based). The reading picked is checked
    again against the vocabulary and state map as they are, becomes what the item says, and is put forward in `who`'s name: while two-person confirmation is
    on, they cannot also confirm it (D22.5). Picking another reading later is a change like any other."""
    if not _builder(user):
        _refuse('选读法要搭建者', 'Picking a reading needs a builder', 403)
    element_id = resolve_id(payload.get('id'))
    row = element_row(conn, element_id) if element_id else None
    if not visible(conn, row, user):
        _refuse('没有这条规则条目', 'There is no such rule item', 404)
    version = payload.get('version')
    if isinstance(version, bool) or not isinstance(version, int):
        _refuse('要写你看到的版本（version）', 'Give the version you read (version)')
    if version != row['version']:
        _refuse('它在你看过之后被改了，请刷新后重新看一遍', 'It was changed after you looked at it. Refresh and look again', 409)
    content = _content(row)
    offered = content.get('readings') or []
    if not offered:
        _refuse('这一条没有写成几种读法，没有可选的', 'This item has no written readings to pick from', 409)
    pick = payload.get('reading')
    if isinstance(pick, bool) or not isinstance(pick, int) or not 0 <= pick < len(offered):
        _refuse(f'reading 写 0 到 {len(offered) - 1} 之间的一个数（第几种读法，从 0 数）', f'reading is a number from 0 to {len(offered) - 1} (which reading, counted from 0)')
    if content.get('chosen') == pick:
        return view(conn, user, row)
    vocabulary, states, _ = _basis(conn, content, {})
    if vocabulary is None:
        _refuse('它的词表现在读不了', 'Its vocabulary cannot be read now', 409)
    read = validate({k: offered[pick][k] for k in READING_FIELDS}, vocabulary, states, _Visible(conn, user), element_id, content.get('clause'))
    _write(conn, user, row, element_id, {**content, **{k: read[k] for k in (*READING_FIELDS, 'questions')}, 'chosen': pick}, who)
    return view(conn, user, element_row(conn, element_id))


def _basis(conn, content: dict, cache: dict) -> tuple[dict | None, dict | None, dict | None]:
    """(the vocabulary, the state map, the vocabulary's dataset) as they are now, or None for what cannot be read; kept in `cache` for one request."""
    key = (content['vocabulary'], json.dumps(content.get('states'), sort_keys=True))
    if key not in cache:
        try:
            _, dataset, vocabulary = _vocabulary_of(conn, content['vocabulary'], None, whole=True)
            _, states = _states_of(conn, content.get('states'), vocabulary, None)
        except RuleItemRefused:
            dataset = vocabulary = states = None
        cache[key] = (vocabulary, states, dataset)
    return cache[key]


def problems(conn, row: dict, cache: dict | None = None, user: dict | None = None) -> list[str]:
    """What holds the item back from confirmation now, each in one sentence: no form; a citation that does not stand; a vocabulary, state map or item it reads
    that is not confirmed; a loop of references it is on (named to `user` as loop_note does); or it no longer fits the vocabulary and state map as they are."""
    cache = {} if cache is None else cache
    content = _content(row)
    out = []
    if content['then'] is None and content.get('readings'):
        out.append(tr(f'这句话写成了 {len(content["readings"])} 种读法：先选一种（choose）', f'This sentence is written in {len(content["readings"])} readings: pick one first (choose)'))
    elif content['then'] is None:
        out.append(tr('这句话写不进目录里的任何形式：先按目录里的形式提出一种读法', 'This sentence fits no form: propose a reading in a form of the catalogue first'))
    doc = element_row(conn, content['document'])
    if doc is None:
        out.append(tr('引用的文档已移除', 'The cited document was removed'))
    elif doc['state'] != 'confirmed':
        out.append(tr(f'引用的《{_content(doc)["name"]}》在等确认', f'The cited document "{_content(doc)["name"]}" waits for confirmation'))
    else:
        found = next((p for p in document_answers._passages(conn, content['document']) if p['id'] == content['passage']), None)
        if _content(doc).get('sha256') != content['sha256'] or found is None or document_answers.check_quote(content['quote'], found['text'])[0] is not None:
            out.append(tr(f'《{_content(doc)["name"]}》换了新版本，这一条是按旧的原话写的：重新引用后再提出', f'"{_content(doc)["name"]}" has a new version and this item quotes the old words: cite it again and propose it'))
    for t in _types_of(content):
        found = element_row(conn, t)
        if found is None or found['state'] != 'confirmed':
            name = _content(found)['name'] if found else t[len('objtype:'):]
            out.append(tr(f'对象类型“{name}”还没有确认', f'The object type "{name}" is not confirmed'))
    states = content.get('states')
    if states:
        found = element_row(conn, enum_id(states['type'], states['column']))
        if found is None or found['state'] != 'confirmed':
            out.append(tr(f'状态表（“{states["type"]}”的“{states["column"]}”的含义）还没有确认', f'The state map (the meanings of "{states["column"]}" on "{states["type"]}") is not confirmed'))
    loop = loop_of(conn, row['element_id'], targets_of(content)) or []
    for t in targets_of(content):
        found = element_row(conn, t)
        if t not in loop and (found is None or found['state'] != 'confirmed'):   # one on the loop: the loop says why it waits
            named = (_content(found).get('clause') if found else None) or t
            out.append(tr(f'它读到的规则条目 {named} 还没有确认', f'The rule item {named} it reads is not confirmed'))
    if loop:
        out.append(loop_note(conn, user, loop))
    if content['then'] is not None:
        vocabulary, now, _ = _basis(conn, content, cache)
        if vocabulary is not None:
            try:   # its own id is not given: a reference to itself is the loop above, said once
                again = validate({k: content[k] for k in ('kind', 'start', 'when', 'then', 'links')}, vocabulary, now, set(targets_of(content)))
                if {k: again[k] for k in ('kind', 'start', 'when', 'then', 'links', 'questions')} != {k: content[k] for k in ('kind', 'start', 'when', 'then', 'links', 'questions')}:
                    out.append(tr('词表或状态表变了，这一条读出来不一样了：请重新提出', 'The vocabulary or the state map changed and the item reads differently now: propose it again'))
            except RuleItemRefused as exc:
                out.append(tr(f'按现在的词表和状态表不成立：{exc}', f'It does not fit the vocabulary and state map as they are now: {exc}'))
    return out


def view(conn, user: dict | None, row: dict, cache: dict | None = None) -> dict:
    """An item as this person reads it: what it says and in which forms, where it is cited, its questions and its state; for a builder also who may confirm it,
    what holds it back, and why they may not confirm it themselves."""
    cache = {} if cache is None else cache
    content = _content(row)
    doc = element_row(conn, content['document'])
    _, states, _ = _basis(conn, content, cache)
    out = {'id': row['element_id'], 'document': content['document'], 'document_name': _content(doc)['name'] if doc else None, 'passage': content['passage'],
           'clause': content['clause'], 'quote': content['quote'], **{k: content[k] for k in ('kind', 'start', 'when', 'then', 'links')},
           'forms': forms_used(content), 'says': says(content, states), 'questions': [{**q, 'says': question_says(q)} for q in content['questions']],
           'state': row['state'], 'version': row['version'], 'proposed_by': row['proposed_by'],
           'confirmed_by': row['confirmed_by'] if row['state'] == 'confirmed' else None, 'confirmed_at': row['confirmed_at'] if row['state'] == 'confirmed' else None}
    if content.get('drafted'):   # a model's draft no person has proposed again: the agent, the model, the prompt version and who pressed the button
        out['drafted'] = content['drafted']
    if 'readings' in content:   # written in more than one reading: each as it reads, and which was picked (None until one is)
        out['readings'] = [{**{k: r[k] for k in (*READING_FIELDS, 'questions')}, 'forms': forms_used(r), 'says': says(r, states)} for r in content['readings']]
        out['chosen'] = content.get('chosen')
    out['use_check'] = rule_levels.check_view(conn, row, cache)
    out['level'] = rule_levels.level(conn, row['element_id'], user, cache)
    out['look_here_first'] = rule_levels.twins(conn, row, user)
    out['confirmation'] = _confirmation(conn, row)
    if row['state'] == 'needs_look':
        out['reason'] = row['reason']
    if _builder(user) and row['state'] != 'confirmed':
        can, others = _confirmers(conn, row, user)
        held = problems(conn, row, cache, user)
        out.update(may_confirm=bool(can and not held), who_can_confirm=others, problems=held, held=held_note(conn, row, others))
    return out


def _confirmation(conn, row: dict) -> dict | None:
    """For a confirmed item: who confirmed it, when, how (two_person, or self: a labelled self-confirmation) and who started it (own, system, or None when the
    confirmer did not say)."""
    if row['state'] != 'confirmed':
        return None
    found = conn.execute('SELECT confirmed_by, confirmed_at, self_confirmed, snapshot_json FROM confirmation WHERE element_id = ? ORDER BY id DESC LIMIT 1', (row['element_id'],)).fetchone()
    if found is None:
        return None
    try:
        started = (json.loads(found[3]) or {}).get('started') if found[3] else None
    except (ValueError, AttributeError):
        started = None
    return {'by': found[0], 'at': found[1], 'how': 'self' if found[2] else 'two_person', 'started': started if started in STARTED else None}


def _order(row: dict) -> tuple:
    content = _content(row)
    number = content['passage'][1:]
    return content['document'], int(number) if number.isdigit() else 0, row['element_id'].rpartition('-')[2]


def listing(conn, user: dict | None, document: str | None = None) -> dict:
    """GET /api/workspace/rule-items[?document=<id>]: the items this person may see (of one document), in the document's order; the open questions among them
    (each once, with the items that raise it); the catalogue."""
    rows = [element_row(conn, e) for (e,) in conn.execute("SELECT element_id FROM element_state WHERE element_id LIKE 'reqrule:%' ORDER BY element_id").fetchall()]
    rows = sorted((r for r in rows if (document is None or _content(r)['document'] == document) and visible(conn, r, user)), key=_order)
    cache: dict = {}
    items = [view(conn, user, r, cache) for r in rows]
    questions: dict[str, dict] = {}
    for item in items:
        if item['state'] == 'confirmed':   # a confirmed item's questions were answered by whoever confirmed it
            continue
        for q in item['questions']:
            questions.setdefault(q['key'], {**q, 'items': []})['items'].append(item['id'])
    return {'items': items, 'questions': list(questions.values()), 'catalogue': list(CATALOGUE)}


def read(conn, user: dict | None, given) -> dict:
    """GET /api/workspace/rule-items/<id>: one item; 404 when there is none this person may see."""
    element_id = resolve_id(given)
    row = element_row(conn, element_id) if element_id else None
    if not visible(conn, row, user):
        _refuse('没有这条规则条目', 'There is no such rule item', 404)
    return view(conn, user, row)


def confirm(conn, user: dict | None, payload: dict, who: str | None) -> dict:
    """POST /api/workspace/rule-items/confirm {id, version, answered?, started?}: confirmed by `who`, unless they put it forward or changed it since it was last
    confirmed (403), it moved since they read it (409), something holds it back (problems: 409), or a question it carries is not among `answered` (409).
    `started` records what led to it: own (the person on their own) or system (a prompt or notice from the system), kept in the confirmation's snapshot; left
    out, it is kept as not said."""
    if not _builder(user):
        _refuse('确认规则条目要搭建者', 'Confirming a rule item needs a builder', 403)
    started = payload.get('started')
    if started is not None and started not in STARTED:
        _refuse(f'started 写 {" 或 ".join(STARTED)}：自己想到去确认的是 own，被系统提醒或通知的是 system', f'started is {" or ".join(STARTED)}: own when the person came on their own, system when a prompt or notice from the system led them')
    element_id = resolve_id(payload.get('id'))
    row = element_row(conn, element_id) if element_id else None
    if not visible(conn, row, user):
        _refuse('没有这条规则条目', 'There is no such rule item', 404)
    version = payload.get('version')
    if isinstance(version, bool) or not isinstance(version, int):
        _refuse('要写你看到的版本（version）', 'Give the version you read (version)')
    if version != row['version']:
        _refuse('它在你看过之后被改了，请刷新后重新看一遍', 'It was changed after you looked at it. Refresh and look again', 409)
    if row['state'] == 'confirmed':
        _refuse('已经确认过了', 'Already confirmed', 409)
    held = problems(conn, row, user=user)
    if held:
        _refuse(f'现在不能确认：{"；".join(held)}', f'It cannot be confirmed now: {"; ".join(held)}', 409)
    content = _content(row)
    answered = payload.get('answered', [])
    if not isinstance(answered, list) or not all(isinstance(a, str) for a in answered):
        _refuse('answered 写成问题的 key 的列表', 'answered is a list of question keys')
    open_ = [q for q in content['questions'] if q['key'] not in answered]
    if open_:
        listed = ' '.join(f'{question_says(q)} [{q["key"]}]' for q in open_)
        _refuse(f'先回答这些问题，再在 answered 里写上它们的 key：{listed}', f'Answer these questions first and name their keys in answered: {listed}', 409)
    doc = element_row(conn, content['document'])
    _, _, dataset = _basis(conn, content, {})
    versions = {dataset['name']: dataset['version']} if dataset else {}
    anchors = {'document': content['document'], 'document_version': doc['version'], 'anchor': content['anchor'], 'answered': sorted(q['key'] for q in content['questions'])}
    try:
        write_confirmation(conn, row['element_id'], content, f'{content["document"]}@v{doc["version"]}', who, anchors, versions, version=version, reads=reads(content),
                           snapshot={'started': started} if started else None)   # kept with the confirmation; nothing else is kept in a rule item's snapshot
    except SelfConfirmation as exc:
        _refuse(str(exc), str(exc), 403)
    except TypeRefused as exc:
        _refuse(str(exc), str(exc), exc.status)
    return view(conn, user, element_row(conn, row['element_id']))


def document_moved(conn, document: str, how: tuple[str, str], name: str) -> None:
    """Inside the caller's transaction: a document was sent back, removed or replaced (`how`, in both languages). Every confirmed rule item citing it goes to
    needs another look, saying which document and what happened to it (whoever sees the item may read the document), and so does what reads the item."""
    for (element_id,) in conn.execute("SELECT element_id FROM element_dep WHERE depends_on = ? AND element_id LIKE 'reqrule:%' ORDER BY element_id", (document,)).fetchall():
        row = element_row(conn, element_id)
        if row is None or _content(row)['document'] != document:
            continue
        _flag(conn, element_id, tr(f'引用的文档《{name}》{how[0]}：这条规则条目要再看一遍，再由另一位确认', f'The document "{name}" it cites {how[1]}: this rule item needs another look and a second person to confirm it'),
              None, [], 'definition', 'self')
