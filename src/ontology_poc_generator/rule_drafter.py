"""The rule drafter (agent rule_drafter, C4): a model drafts rule items for clauses of a confirmed document, in the catalogue's forms; code checks every
draft as it checks a person's (rule_items.propose and its validator, field by field); a person confirms. Today a person fills every field by hand.

One action (POST /api/workspace/rule-items/draft, by a person at the page) asks about one clause or a list of them, CLAUSES_PER_CALL clauses to a call and at
most MAX_CALLS calls (refused before any call when the list needs more). The calls are not chained: each drafts its own clauses, and none is retried.

What the model sees: the clauses' own text; the vocabulary's terms with their kind, values or range, unit and description, leaving out any column marked not to
be sent (type_access.hidden_values) and refusing when the term column itself is; the state map's state names (and other names), not its codes or rows; the
catalogue's form names with their fields. Never a data row of any dataset.

What code does with a reply, item by item:
- the quote must be word for word in the clause it names (and in one of its passages): else the item is dropped and listed, as the model's words;
- a reference to another clause ("R4.1") is read as the item on that clause (confirmed first, then a person's, then a draft, this action's included); a
  `said` not word for word in the clause is left out;
- the item goes through rule_items.propose with the drafted mark: a term not in the vocabulary is refused with up to 3 near matches, a threshold written
  into a term name is refused, any other field that does not check is refused, each saying why (as the model's words: quotes_model);
- a sentence that fits no form is kept as an item with no structure and a question, which the question queue raises (source no_form); no form is invented;
- an item that says what a confirmed item, or a person's own item, on the same sentence already says is not written ("already covered"); anything else is
  written as a new item (suffix m1, m2, ...) beside what is there: a re-draft never writes over a person's edit or a confirmed item, and two identical drafts
  earn no level (rule_levels.twins: "look here first").

A drafted item is put forward in the name of the person who pressed the button, so they cannot confirm it themselves while two-person confirmation is on; it
carries {agent, model, prompt_version, by} and stays at level drafted (rule_levels.own_level) until a person proposes it again. Every call is logged as every
model call is (agent_harness.LoggedGateway: model_calls.jsonl)."""
from __future__ import annotations

import json
import re
from contextlib import nullcontext

from ontology_poc_generator import model_ledger
from ontology_poc_generator import change_walk, document_answers, rule_items
from ontology_poc_generator.agent_harness import MAX_JSON_DEPTH, _depth, ask_model, blocked_refusal, reads_images, text_depth
from ontology_poc_generator.lang import tr
from ontology_poc_generator.model_gateway import reasoning_for
from ontology_poc_generator.object_types import TypeRefused, _content, element_row, limited_on, type_id, whole_type_row
from ontology_poc_generator.type_access import hidden_values, visible_type_ids
from ontology_poc_generator.workspace_store import current_dataset, dataset_records

AGENT = 'rule_drafter'
PROMPT_VERSION = 'rule_drafter.v1'
MAX_CALLS = 3   # model calls in one action (guardrails: at most 3 in one user action)
CLAUSES_PER_CALL = 10   # at most; the clauses of one action are spread evenly over the calls they need, so no reply is larger than it must be
MODEL_SECONDS = 180
OUTPUT_LIMITS = {   # each call's max_tokens by the provider the gateway names (model_gateway.PROVIDER_HOSTS); it counts the thinking too. The thinking setting
                   # itself is model_gateway.reasoning_for, by provider and model (in the second real-model run one call thought for all 8192)
    'openrouter': {'max_tokens': 16000},
    'deepseek': {'max_tokens': 8192},   # DeepSeek's own API: its older models refuse more than 8192, and it takes no thinking control
}
DEFAULT_LIMITS = {'max_tokens': 8192}   # any other endpoint. A reply cut off at its limit keeps its complete items and names the clauses it did not reach
MAX_TERMS = 500   # vocabulary terms sent in one call
ITEM_FIELDS = ('clause', 'quote', 'kind', 'start', 'when', 'then', 'links', 'no_form')
IGNORED_FIELDS = ('basis',)   # a model's note on why: not kept, not shown
_FORM_NAME = re.compile(r'[A-Za-z_][A-Za-z0-9_]{0,39}', re.ASCII)
MAX_FIGURES_PER_CALL = 8   # figures sent with one call, in the order of its clauses; more are named as not read
_FIGURE_MARK = re.compile(r'\[fig-\d+\]')   # where a figure stands in its clause's text (company_documents._Figures)
FIGURE_PROMPT_VERSION = 'figures.v1'   # added to the prompt version of a call that sends figures; a call without figures goes out exactly as before
FIGURE_PROMPT = '''

Figures: `figures` lists the figures in the clauses ({"id", "clause"}); each image follows the request, labelled with its id. A figure is part of its clause: read it with the clause's text. A quote is still copied word for word from the clause's text, never from a figure; a condition only a figure shows is a question (no_form), not a form.'''

SYSTEM_PROMPT = """You draft requirement rule items from clauses of a confirmed specification. You only read what each sentence says; code checks every field you write, and a person confirms.

You are given: the clauses (an id and the clause's text), the vocabulary (each term with its kind: state, input or output; its values or its range; its unit; a description when given), the names of the states, and the catalogue: the forms a condition or a result may take, each with its required and optional fields.

Answer with JSON only:
{"items": [{"clause": "<clause id>", "quote": "<words copied exactly from that clause: the sentence or part of it the item reads, at least 10 letters or digits>", "kind": "event" or "state", "start": "<a state name, only when the clause names a state the rule starts from>", "when": {"all": [<conditions>]} or {"any": [<conditions>]}, "then": [<results>] or {"ordered": true, "results": [<results in the order written>]}, "links": [{"kind": "verifies", "to": "<clause id>"} or {"kind": "uses", "to": "<clause id>", "state": "<state name>"}]}]}

How to write them:
- Use only the forms of the catalogue, each with exactly its fields. Every condition and result names its form ("form": "threshold").
- Write every term exactly as the vocabulary spells it. Never write a threshold into a term name: "tank level below 15 %" is {"form": "threshold", "term": "tank_level", "op": "lt", "value": 15, "unit": "%"} (op is gt, ge, lt or le).
- A value is text, as the vocabulary lists it ("0", "1"); a threshold value is a number inside the term's range. A state may be named instead of its code. A time is {"value": <number>, "unit": "ms" | "s" | "min"}.
- An event rule has an edge, derived, timer or released condition; a state rule has none.
- "The conditions of R4.1 hold" is {"form": "refers_to", "item": "R4.1", "said": "<the words the clause uses for it>"}; the moment they stop holding is {"form": "released", "item": "<clause id>", "said": "..."}.
- A sentence no form of the catalogue can say: {"clause": "<clause id>", "quote": "<the sentence>", "no_form": true}, and nothing else for that sentence. Never invent a form or a field.
- A clause that states no rule (a heading, an introduction): no item.
- One item per rule the clause states. Add nothing the clause does not say."""


class DraftRefused(ValueError):
    """A draft request that cannot be served: str() says why, in the asker's language; `status` is the HTTP status."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def _refuse(zh: str, en: str, status: int = 400):
    raise DraftRefused(tr(zh, en), status)


class Calls:
    """The model calls of one action: at most MAX_CALLS; one more is refused."""

    def __init__(self, limit: int | None = None):
        self.limit, self.made = MAX_CALLS if limit is None else limit, 0

    def spend(self) -> None:
        if self.made >= self.limit:
            _refuse(f'一次操作最多调用模型 {self.limit} 次', f'One action makes at most {self.limit} model calls')
        self.made += 1


# --- what the model is sent --------------------------------------------------------------------------------------------------------------------------------

def catalogue() -> dict:
    """The catalogue's forms with their fields, the link kinds, the comparison operators and time units: code's own words, nothing of the workspace."""
    def fields(form):
        required, optional = rule_items.FIELDS[form]
        return {'required': sorted(required), 'optional': sorted(optional)}
    return {'conditions': {f: fields(f) for f in rule_items.CONDITION_FORMS}, 'results': {f: fields(f) for f in rule_items.RESULT_FORMS},
            'links': list(rule_items.LINK_KINDS), 'ops': list(rule_items.OPS), 'time_units': list(rule_items.TIME_UNITS), 'kinds': list(rule_items.KINDS)}


def vocabulary_sent(records: list[dict], unsent: set[str]) -> list[dict]:
    """The vocabulary as the model reads it: each term with its kind, values (a list) or range ([low, high]), unit and description, without the columns marked
    not to be sent. Blank fields are left out."""
    read = rule_items.read_vocabulary(records)
    out = []
    for row in records:
        term = (row.get('term') or '').strip()
        if not term or term not in read:
            continue
        info, entry = read[term], {'term': term}
        if 'kind' not in unsent and info['kind']:
            entry['kind'] = info['kind']
        if 'values' not in unsent:
            if info['values'] is not None:
                entry['values'] = info['values']
            elif info['range'] is not None:
                entry['range'] = list(info['range'])
        if 'unit' not in unsent and info['unit']:
            entry['unit'] = info['unit']
        if 'description' not in unsent and (row.get('description') or '').strip():
            entry['description'] = row['description'].strip()[:200]
        out.append(entry)
        read.pop(term)   # a term written twice is sent once
    return out[:MAX_TERMS]


def states_sent(meanings: list[dict] | None) -> list[dict]:
    """The state names (with their other names), from the state map's meanings ([{value, label, other_names?}]), never their codes: a condition or a result
    names a state and code finds its code."""
    return [{'name': m['label'], **({'other_names': list(m['other_names'])} if m.get('other_names') else {})} for m in meanings or []]


# --- the request: document, clauses, vocabulary, state map ------------------------------------------------------------------------------------------------

def _document(conn, user, given) -> dict:
    row = element_row(conn, given) if isinstance(given, str) and given.startswith(document_answers.DOCUMENT_PREFIX) else None
    if not document_answers.may_read(conn, user, row):
        _refuse('没有这份文档', 'There is no such document', 404)
    if row['state'] != 'confirmed':
        _refuse(f'《{_content(row)["name"]}》还没有确认：只能从确认过的文档起草', f'"{_content(row)["name"]}" is not confirmed: only a confirmed document is drafted from', 409)
    return row


def _items_on(conn, user, document: str) -> list[dict]:
    """The rule items on the document this person may see, not sent back for good (rejected)."""
    rows = [element_row(conn, e) for (e,) in conn.execute("SELECT element_id FROM element_state WHERE element_id LIKE 'reqrule:%' ORDER BY element_id").fetchall()]
    return [r for r in rows if r is not None and r['state'] != 'rejected' and _content(r)['document'] == document and rule_items.visible(conn, r, user)]


def _vocabularies(conn, user) -> list[dict]:
    """The confirmed object types this person may see whose current data has a term column (rule_items._vocabulary_of reads that column), by English
    name: each {'vocabulary': the English name to send, 'labels': {'en': the English name, 'zh': the type's name}}."""
    out = []
    for english in visible_type_ids(conn, user, confirmed_only=True):
        content = _content(element_row(conn, type_id(english)))
        dataset = current_dataset(conn, content['dataset'])
        if dataset and conn.execute('SELECT 1 FROM "column" WHERE dataset_id = ? AND name = ?', (dataset['id'], 'term')).fetchone():
            out.append({'vocabulary': english, 'labels': {'en': english, 'zh': content['name']}})
    return out


def vocabularies(conn, user: dict | None) -> dict:
    """GET /api/workspace/rule-items/vocabularies: the vocabulary types drafting may use, for the page's pick list (_vocabularies), read in one transaction.
    Typing another type's name stays open: the draft checks whatever is named."""
    if not rule_items._builder(user):
        _refuse('用 AI 起草规则条目要搭建者', 'Drafting rule items needs a builder', 403)
    conn.execute('BEGIN')   # one read: the types, their datasets and their columns as of one moment
    try:
        return {'vocabularies': _vocabularies(conn, user)}
    finally:
        conn.execute('COMMIT')


def _basis_named(conn, user, payload: dict, items: list[dict]) -> tuple[str, dict | None]:
    """(the vocabulary type, the state map {type, column} or None): as given; or the ones every rule item on the document already uses; or, when the items
    share none, the one confirmed vocabulary type there is (_vocabularies) with no state map. Two or more, or none: refused, naming them or where one is made."""
    if 'vocabulary' in payload:
        return payload['vocabulary'], payload.get('states')
    used = {(_content(r)['vocabulary'], json.dumps(_content(r).get('states'), sort_keys=True)) for r in items}
    if len(used) == 1:
        vocabulary, states = next(iter(used))
        return vocabulary, json.loads(states)
    if 'states' not in payload:
        found = [v['vocabulary'] for v in _vocabularies(conn, user)]
        if len(found) == 1 and not used:
            return found[0], None
        if not found:
            _refuse('还没有可以当词表的已确认对象类型（数据里要有 term 这一列）：先在“对象类型”里建一个并确认，或写明词表（vocabulary）',
                    'No confirmed object type can be the vocabulary yet (its data needs a term column): make one on Object types and confirm it, or name the vocabulary (vocabulary)')
        if not used:
            _refuse(f'选一个词表（vocabulary）：{"、".join(found[:10])}', f'Pick the vocabulary (vocabulary): {", ".join(found[:10])}')
    _refuse('写明词表（vocabulary）和状态表（states）：这份文档上的规则条目没有用同一个', 'Name the vocabulary (vocabulary) and the state map (states): the rule items on this document do not share one')


def _type_checked(conn, user, english: str, what: tuple[str, str]) -> dict:
    """The type's row, when this person may see all of it: every column and every row (what is sent is read over the whole type)."""
    try:
        row = whole_type_row(conn, english, user)
    except TypeRefused as exc:
        if exc.status == 404:
            _refuse(f'没有“{english}”这个{what[0]}对象类型', f'There is no object type "{english}" for the {what[1]}', 404)
        raise DraftRefused(str(exc), exc.status)
    if limited_on(conn, row, user):
        _refuse(f'你受行规则或列的限制，看不到{what[0]}的全部：请让不受限制的建设者起草', f'A row rule or a column limit keeps part of the {what[1]} from you: ask a builder without the limit to draft', 403)
    return row


def _clauses(conn, document: str, given) -> list[dict]:
    """The clauses asked about, by their own number (change_walk.clauses on the document's current passages), in the order given, each once."""
    if isinstance(given, str):
        given = [given]
    if not isinstance(given, list) or not given or not all(isinstance(c, str) and c.strip() for c in given):
        _refuse('写一个条款编号（clause），或一组（clauses）', 'Name one clause (clause) or a list of them (clauses), by number')
    wanted = list(dict.fromkeys(c.strip() for c in given))
    found = {}
    for c in change_walk.clauses(document_answers._passages(conn, document)):
        if c['label'] and c['label'] not in found:
            found[c['label']] = c
    missing = [c for c in wanted if c not in found]
    if missing:
        _refuse(f'文档里没有这些条款：{"、".join(missing[:10])}', f'The document has no clause {", ".join(missing[:10])}')
    return [found[c] for c in wanted]


def _figure_only(clause: dict) -> bool:
    """A clause that holds a figure and too few words of its own to quote (fewer than rule_items.MIN_QUOTE letters or digits, its number and figures left
    out). A rule item, and a no_form question too, anchors on a quote of its clause's words, so nothing a model writes for such a clause can be kept: asked
    (W4, 2026-12-08), the model read the figure right, wrote items quoting "4.3 [fig-1]" and said after its JSON that they would fail the quote check."""
    text = clause['text']
    if not _FIGURE_MARK.search(text):
        return False
    words = _FIGURE_MARK.sub(' ', text).strip()
    if words.startswith(clause['label']):
        words = words[len(clause['label']):]
    return sum(ch.isalnum() for ch in words) < rule_items.MIN_QUOTE


def _figure_only_reason(labels: list[str]) -> str:
    return tr(f'条款 {"、".join(labels)} 只有图，没有可以逐字引用的文字：规则条目要引用条款原文（至少 {rule_items.MIN_QUOTE} 个字母或数字），所以没有发给模型。'
              f'这条规则请手写，或者用“用 AI 起草用例”，用例可以引用图',
              f'Clause {", ".join(labels)} holds only a figure, no words to quote: a rule item quotes its clause (at least {rule_items.MIN_QUOTE} letters or '
              f'digits), so it was not sent to the model. Write its rule by hand, or draft its cases with AI, which may cite the figure')


# --- one item of a reply ---------------------------------------------------------------------------------------------------------------------------------

def _passage_of(clause: dict, passages: dict, quote: str) -> str | None:
    """The passage of the clause that holds the quote word for word, inside the clause; None when none does."""
    for passage, start, end in clause['pieces']:
        if quote in passages[passage]['text'][start:end]:
            return passage
    return None


def _walk(node, fn):
    if isinstance(node, dict):
        fn(node)
        for value in list(node.values()):
            _walk(value, fn)
    elif isinstance(node, list):
        for value in node:
            _walk(value, fn)


def _resolved(item: dict, clause_text: str, ids: dict) -> dict:
    """The item with the clauses it refers or links to read as the items on them (`ids`: clause number -> item id), a `said` the clause does not hold
    left out, and a form name that is not a short name written as "unnamed" (it is only listed in the question, never a form)."""
    item = json.loads(json.dumps(item))

    def fix(node):
        form = node.get('form')
        if isinstance(form, str) and form not in rule_items.CATALOGUE and not _FORM_NAME.fullmatch(form):
            node['form'] = 'unnamed'
        if form in rule_items.REFERENCES:
            if isinstance(node.get('item'), str) and node['item'].strip() in ids:
                node['item'] = ids[node['item'].strip()]
            if 'said' in node and not (isinstance(node['said'], str) and node['said'].strip() and node['said'] in clause_text):
                del node['said']
    _walk([item.get('when'), item.get('then')], fix)
    for link in item.get('links') or []:
        if isinstance(link, dict) and isinstance(link.get('to'), str) and link['to'].strip() in ids:
            link['to'] = ids[link['to'].strip()]
    return item


SAID = ('kind', 'start', 'when', 'then', 'links')
_LABEL = re.compile(r'[A-Za-z0-9_.()§\-]{1,20}')


def _free_value_unquoted(item: dict, vocabulary: dict, clause_text: str) -> str | None:
    """A value written for a term the vocabulary lists no values or range for, that is not word for word in the clause: the first one, or None. (A listed
    value is checked against its list by the validator; a free one must be the clause's own words.)"""
    found = []

    def look(node):
        info = vocabulary.get(node.get('term')) if isinstance(node.get('term'), str) else None
        if info is None or info['values'] is not None or info['range'] is not None:
            return
        for key in ('equals', 'to', 'from', 'one_of', 'of'):
            given = node.get(key)
            for value in (given if isinstance(given, list) else [given]):
                if isinstance(value, str) and value not in clause_text:
                    found.append(value)
    _walk([item.get('when'), item.get('then')], look)
    return found[0] if found else None


def _says(content: dict) -> dict:
    then = content.get('then')
    if isinstance(then, list):
        then = {'ordered': False, 'results': then}
    return {**{k: content.get(k) for k in SAID}, 'then': then, 'links': content.get('links') or []}


class _Action:
    """One action's writes: the document, its items as they stand, the vocabulary and state map, and what each reply item came to."""

    def __init__(self, conn, user, who, doc, vocabulary_name, states_ref, model):
        self.conn, self.user, self.who, self.doc = conn, user, who, doc
        self.vocabulary_name, self.states_ref = vocabulary_name, states_ref
        self.mark = {'agent': AGENT, 'model': model, 'prompt_version': PROMPT_VERSION, 'by': who}
        _, _, self.vocabulary = rule_items._vocabulary_of(conn, vocabulary_name, user)
        _, self.states = rule_items._states_of(conn, states_ref, self.vocabulary, user)
        self.passages = {p['id']: p for p in document_answers._passages(conn, doc['element_id'])}
        self.out = {'drafted': [], 'covered': [], 'dropped': [], 'refused': [], 'questions': []}
        self.ids = self._ids()

    def _ids(self) -> dict:
        """Clause number -> the item a reference to it means: a confirmed one first, then a person's own, then a draft (the latest)."""
        best: dict[str, tuple] = {}
        for row in _items_on(self.conn, self.user, self.doc['element_id']):
            content = _content(row)
            label = content.get('clause')
            if not label or content.get('then') is None:
                continue
            rank = (row['state'] == 'confirmed', not content.get('drafted'), row['version'], row['element_id'])
            if label not in best or rank > best[label][0]:
                best[label] = (rank, row['element_id'])
        return {label: element_id for label, (_, element_id) in best.items()}

    def refused(self, clause: str, reason: str, near=None) -> None:
        self.out['refused'].append({'clause': clause, 'reason': reason, 'near': list(near or []), 'quotes_model': True})

    def one(self, clause: dict, given) -> None:
        label = clause['label']
        if not isinstance(given, dict):
            self.refused(label, tr('这一项不是一个规则条目的写法', 'This is not written as a rule item'))
            return
        extra = sorted(set(given) - set(ITEM_FIELDS) - set(IGNORED_FIELDS))
        if extra:
            self.refused(label, tr(f'规则条目没有这些字段：{rule_items.shown("、".join(map(str, extra)))}', f'A rule item has no field {rule_items.shown(", ".join(map(str, extra)))}'))
            return
        quote = given.get('quote')
        passage = _passage_of(clause, self.passages, quote) if isinstance(quote, str) and quote.strip() else None
        if passage is None:
            self.out['dropped'].append({'clause': label, 'said': rule_items.shown(quote) if isinstance(quote, str) else None, 'quotes_model': True,
                                        'reason': tr(f'引用在 {label} 的原文里找不到：要一字不差', f'The quote is not in {label}: it must be word for word in the clause')})
            return
        item = _resolved(given, clause['text'], self.ids)
        free = _free_value_unquoted(item, self.vocabulary, clause['text'])
        if free is not None:
            self.refused(label, tr(f'“{rule_items.shown(free)}”不在词表列出的取值里，也不是 {label} 原文里的字', f'"{rule_items.shown(free)}" is not a value the vocabulary lists, nor words of {label}'))
            return
        payload = {'document': self.doc['element_id'], 'passage': passage, 'quote': quote, 'vocabulary': self.vocabulary_name, 'states': self.states_ref}
        if item.get('no_form'):
            payload['no_form'] = None   # the model's reason is not kept: the question says the sentence fits no form, in code's words
        else:
            payload.update({k: item[k] for k in SAID if k in item and item[k] is not None})
        sentence, _ = rule_items.clause_of(self.passages[passage]['text'], quote)
        anchor = rule_items.anchor(self.doc['element_id'], sentence)
        try:
            try:
                checked = rule_items.validate({k: payload[k] for k in rule_items.RULE_FIELDS if k in payload}, self.vocabulary, self.states,
                                              rule_items._Visible(self.conn, self.user), None)
            except (TypeError, KeyError, AttributeError):   # a shape no check above names: refused, before anything is kept
                raise rule_items.RuleItemRefused(tr('这一条不是目录里的写法（某个字段的类型不对）', 'This item is not written in the shape of the catalogue (a field of the wrong type)'))
            covered = self._covered(anchor, checked)
            if covered:
                self.out['covered'].append({'clause': label, 'by': covered})
                return
            made = rule_items.propose(self.conn, self.user, {**payload, 'suffix': self._suffix(anchor)}, self.who, drafted=self.mark)
        except rule_items.RuleItemRefused as exc:
            self.refused(label, str(exc), exc.near)
            return
        stored = _content(element_row(self.conn, made['id']))   # read back as written (D-3): what the validator made of the draft, with its mark
        if _says(stored) != _says(checked) or stored.get('drafted') != self.mark:
            raise DraftRefused(tr('起草的条目读回来和写进去的不一样', 'A drafted item did not read back as written'), 500)
        self.out['drafted'].append({**made, 'clause_asked': label})
        if made['then'] is None:
            self.out['questions'].append({'clause': label, 'item': made['id']})
        elif made.get('clause'):
            self.ids.setdefault(made['clause'], made['id'])   # a later clause of this action may refer to it

    def _on_anchor(self, anchor: str) -> list[dict]:
        rows = [element_row(self.conn, e) for (e,) in self.conn.execute('SELECT element_id FROM element_state WHERE element_id LIKE ? ORDER BY element_id',
                                                                         (f'{rule_items.RULE_PREFIX}{anchor}-%',)).fetchall()]
        return [r for r in rows if r is not None and r['state'] != 'rejected' and _content(r)['document'] == self.doc['element_id']]

    def _covered(self, anchor: str, checked: dict) -> str | None:
        """The item on the same sentence that already says what the draft says, when it is confirmed, a person's own, or a sentence that fits no form."""
        said = _says(checked)
        for row in self._on_anchor(anchor):
            content = _content(row)
            if _says(content) != said:
                continue
            if row['state'] == 'confirmed' or not content.get('drafted') or content.get('then') is None:
                return row['element_id'] if rule_items.visible(self.conn, row, self.user) else None
            for done in self.out['drafted']:   # the same reading twice in one reply
                if done['id'] == row['element_id']:
                    return row['element_id']
        return None

    def _suffix(self, anchor: str) -> str:
        taken = {r[0].rpartition('-')[2] for r in self.conn.execute('SELECT element_id FROM element_state WHERE element_id LIKE ?', (f'{rule_items.RULE_PREFIX}{anchor}-%',))}
        n = 1
        while f'm{n}' in taken:
            n += 1
        return f'm{n}'


# --- the action ------------------------------------------------------------------------------------------------------------------------------------------

def limits_for(gateway) -> dict:
    """The limits of each call for the provider and model `gateway` names: max_tokens from OUTPUT_LIMITS (DEFAULT_LIMITS when it names no provider), and
    reasoning from model_gateway.reasoning_for where the provider takes one."""
    provider = getattr(gateway, 'provider', None)
    reasoning = reasoning_for(provider, getattr(gateway, 'model', None))
    return {**OUTPUT_LIMITS.get(provider, DEFAULT_LIMITS), **({'reasoning': reasoning} if reasoning else {})}


def _spread(clauses: list) -> list[list]:
    """The clauses in as few calls as CLAUSES_PER_CALL allows, spread evenly: 27 clauses go as 9, 9 and 9, not 10, 10 and 7."""
    calls = max(1, -(-len(clauses) // CLAUSES_PER_CALL))
    size, more = divmod(len(clauses), calls)
    out, at = [], 0
    for n in range(calls):
        end = at + size + (1 if n < more else 0)
        out.append(clauses[at:end])
        at = end
    return out


_ITEMS_OPEN = re.compile(r'\s*\{\s*"items"\s*:\s*\[')


class TooDeep(ValueError):
    """A cut reply nested past agent_harness.MAX_JSON_DEPTH: nothing of it is read, not even the items before the deep one."""


def _items_before_cut(text: str | None) -> list | None:
    """The complete items of a reply cut off at the output limit ({"items": [{...}, {...}, {"clau): those before the cut, in order. None when the reply
    did not even open its list of items. Raises TooDeep when any item nests past agent_harness.MAX_JSON_DEPTH, or deeper than the parser can walk."""
    opened = _ITEMS_OPEN.match(text or '')
    if not opened:
        return None
    if text_depth(text) > MAX_JSON_DEPTH:   # an item cut off mid-way cannot be parsed to measure: its brackets are counted
        raise TooDeep('model reply nests too deep')
    decoder, at, items = json.JSONDecoder(), opened.end(), []
    while True:
        while at < len(text) and text[at] in ' \t\r\n,':
            at += 1
        try:
            item, at = decoder.raw_decode(text, at)
        except RecursionError:
            raise TooDeep('model reply nests too deep') from None
        except ValueError:
            return items
        if _depth(item) + 2 > MAX_JSON_DEPTH:   # the item sits two levels down: {"items": [item]}
            raise TooDeep('model reply nests too deep')
        try:
            json.dumps(item, ensure_ascii=False).encode('utf-8')   # a lone surrogate: the cut is taken before this item
        except ValueError:
            return items
        items.append(item)


def draft(conn, gateway, user: dict | None, payload: dict, who: str | None, lock=None) -> dict:
    """POST /api/workspace/rule-items/draft {document, clause | clauses, vocabulary?, states?}: the clauses drafted by the model, at most MAX_CALLS calls; each
    item checked and kept as a draft in `who`'s name. Returns what each item came to: drafted (the items as a person reads them), covered, dropped, refused,
    questions; failed (calls that brought nothing back), empty (clauses the model wrote nothing for) and not_returned (clauses a reply cut off at the output
    limit did not reach). The model is asked without `lock`; what it handed back is checked and written under it."""
    if not rule_items._builder(user):
        _refuse('用 AI 起草规则条目要搭建者', 'Drafting rule items needs a builder', 403)
    if not isinstance(payload, dict):
        _refuse('请求要是一个 JSON 对象', 'The request must be a JSON object')
    extra = sorted(set(payload) - {'document', 'clause', 'clauses', 'vocabulary', 'states', 'who'})
    if extra:
        _refuse(f'没有这些字段：{"、".join(extra)}', f'No field {", ".join(extra)}')
    if ('clause' in payload) == ('clauses' in payload):
        _refuse('写 clause（一个条款）或 clauses（一组），只写一个', 'Give clause (one) or clauses (a list), not both')
    doc = _document(conn, user, payload.get('document'))
    clauses = _clauses(conn, doc['element_id'], payload.get('clause', payload.get('clauses')))
    wordless = [c['label'] for c in clauses if _figure_only(c)]   # never sent: no answer to them could be kept
    if wordless and len(wordless) == len(clauses):
        raise DraftRefused(_figure_only_reason(wordless), 409)
    clauses = [c for c in clauses if c['label'] not in wordless]
    batches = _spread(clauses)
    if len(batches) > MAX_CALLS:
        _refuse(f'一次最多 {MAX_CALLS * CLAUSES_PER_CALL} 个条款（最多调用模型 {MAX_CALLS} 次，每次 {CLAUSES_PER_CALL} 个）：分几次起草',
                f'At most {MAX_CALLS * CLAUSES_PER_CALL} clauses in one action (at most {MAX_CALLS} model calls of {CLAUSES_PER_CALL} clauses): draft them in parts')
    vocabulary_name, states_ref = _basis_named(conn, user, payload, _items_on(conn, user, doc['element_id']))
    if not isinstance(vocabulary_name, str) or not vocabulary_name:
        _refuse('写明词表（vocabulary）', 'Name the vocabulary (vocabulary)')
    vocab_row = _type_checked(conn, user, vocabulary_name, ('词表', 'vocabulary'))
    try:
        _, _, vocabulary = rule_items._vocabulary_of(conn, vocabulary_name, user)
        states_row, _ = rule_items._states_of(conn, states_ref, vocabulary, user)
    except rule_items.RuleItemRefused as exc:
        raise DraftRefused(str(exc), exc.status)
    if states_ref:
        _type_checked(conn, user, states_ref['type'], ('状态表', 'state map'))
        if states_ref['column'] in hidden_values(conn, type_id(states_ref['type'])):   # the state names are that column's meanings
            _refuse(f'状态表“{states_ref["type"]}”的 {states_ref["column"]} 一列标了不发送给模型：状态名不能发出去，不能起草',
                    f'The column {states_ref["column"]} of the state map "{states_ref["type"]}" is marked not to be sent to the model: its state names cannot go out, so nothing can be drafted', 409)
    unsent = hidden_values(conn, type_id(vocabulary_name))
    if 'term' in unsent:
        _refuse(f'词表“{vocabulary_name}”的 term 一列标了不发送给模型：不能起草', f'The term column of the vocabulary "{vocabulary_name}" is marked not to be sent to the model, so nothing can be drafted', 409)
    dataset = current_dataset(conn, _content(vocab_row)['dataset'])
    base = {'catalogue': catalogue(), 'vocabulary': vocabulary_sent(dataset_records(conn, dataset) if dataset else [], unsent), 'states': states_sent(_content(states_row)['values'] if states_row else None)}
    calls, replies, failed, model, settings, limits = Calls(), [], [], None, None, limits_for(gateway)
    blocked_by = None   # the first call that was blocked (off, cap): when no batch comes back, it is why
    figures = document_answers.figures_of(conn, doc['element_id'], data=True)   # read with the document, which this person may read
    images, seen, sent = reads_images(gateway, AGENT), [], []
    for n, batch in enumerate(batches):
        if failed and failed[-1].get('stop'):
            failed.append({'clauses': [c['label'] for c in batch], 'reason': tr('没有问：模型账户余额不足', 'Not asked: the model account is empty')})
            continue
        calls.spend()
        request = {**base, 'clauses': [{'id': c['label'], 'text': c['text']} for c in batch]}
        shown = [f for c in batch for f in figures if f['clause'] == c['label']]
        going = shown[:MAX_FIGURES_PER_CALL] if images else []
        seen += [f['id'] for f in shown]
        sent += [f['id'] for f in going]
        system, prompt_version = SYSTEM_PROMPT, PROMPT_VERSION
        if going:   # only then: a call without figures goes out exactly as before
            request['figures'] = [{'id': f['id'], 'clause': f['clause']} for f in going]
            system, prompt_version = SYSTEM_PROMPT + FIGURE_PROMPT, f'{PROMPT_VERSION}+{FIGURE_PROMPT_VERSION}'
        judgement = ask_model(gateway, AGENT, prompt_version, system, request, MODEL_SECONDS, limits['max_tokens'], limits.get('reasoning'),
                              [{'id': f['id'], 'mime': f['mime'], 'data': f['data']} for f in going] or None,
                              sent=model_ledger.Sent(kinds=('passages', 'rows')))   # clause text, and the vocabulary's terms and values (rows of a dataset); figures are images, not names
        model = judgement.model or model
        settings = judgement.settings or settings
        reply = judgement.reply
        try:
            cut, deep = _items_before_cut(judgement.content) if judgement.failure == 'not_json' and judgement.finish_reason == 'length' else None, False
        except TooDeep:
            cut, deep = None, True
        if deep:
            failed.append({'clauses': [c['label'] for c in batch], 'reason': tr('模型的回复嵌套太深，读不了：这几个条款什么都没留下',
                                                                                 "The model's reply nests too deep to read: nothing of it was kept for these clauses")})
        elif judgement.failure == 'request' and judgement.finish_reason == 'length':   # cut off before it wrote anything (all of it thinking, say)
            replies.append((batch, [], judgement.model, True, judgement.settings))
        elif judgement.failure in ('request', 'blocked'):
            blocked_by = judgement if judgement.failure == 'blocked' else blocked_by
            failed.append({'clauses': [c['label'] for c in batch], 'reason': judgement.said(), 'stop': judgement.stops})
        elif cut is not None:
            replies.append((batch, cut, judgement.model, True, judgement.settings))
        elif judgement.failure == 'not_json' or not isinstance(reply, dict) or not isinstance(reply.get('items'), list):
            failed.append({'clauses': [c['label'] for c in batch], 'reason': tr('模型返回的不是约定的 JSON', 'The model did not return the agreed JSON')})
        else:
            replies.append((batch, reply['items'], judgement.model, False, judgement.settings))
    if not replies:
        if blocked_by is not None:   # every batch was blocked (the switch is off, or the month's cap is reached): a 503 in the block's own words
            raise blocked_refusal(DraftRefused(failed[0]['reason'], blocked_by.status or 503), blocked_by)
        raise DraftRefused(failed[0]['reason'] if failed else tr('没有起草任何条款', 'No clause was drafted'), 502)
    if wordless:
        failed.append({'clauses': wordless, 'reason': _figure_only_reason(wordless)})
    drafted_version = f'{PROMPT_VERSION}+{FIGURE_PROMPT_VERSION}' if sent else PROMPT_VERSION   # with figures sent in any call, the addition's version is named
    with lock or nullcontext():
        conn.execute('BEGIN IMMEDIATE')   # the action's writes are kept or taken back together: a failure part-way leaves no half to make twins of on a re-press
        try:
            action = _Action(conn, user, who, element_row(conn, doc['element_id']), vocabulary_name, states_ref, model)
            action.mark['prompt_version'] = drafted_version
            empty, not_returned = [], []
            for batch, items, served, was_cut, went_with in replies:
                action.mark['model'] = served or model
                action.mark['settings'] = went_with
                by_label = {c['label']: c for c in batch}
                wrote = set()
                for c in batch:   # in the order of the clauses: a later clause may refer to an earlier one
                    for given in items:
                        if isinstance(given, dict) and isinstance(given.get('clause'), str) and given['clause'] == c['label']:
                            action.one(c, given)
                            wrote.add(c['label'])
                for given in items:
                    if not (isinstance(given, dict) and isinstance(given.get('clause'), str) and given['clause'] in by_label):
                        named = given.get('clause') if isinstance(given, dict) else None
                        action.refused(named if isinstance(named, str) and _LABEL.fullmatch(named) else '?', tr('这一项没有写明问到的条款', 'This item does not name a clause that was asked about'))
                (not_returned if was_cut else empty).extend(c['label'] for c in batch if c['label'] not in wrote)   # cut off: not "nothing to write"
            conn.execute('COMMIT')
        except BaseException:
            conn.execute('ROLLBACK')
            raise
    out = action.out
    return {'document': doc['element_id'], 'vocabulary': vocabulary_name, 'model': model, 'prompt_version': drafted_version, 'calls': calls.made, 'max_calls': MAX_CALLS,
            'drafted': [{k: v for k, v in d.items() if k != 'clause_asked'} for d in out['drafted']], 'covered': out['covered'], 'dropped': out['dropped'],
            'refused': out['refused'], 'questions': out['questions'], 'failed': [{k: v for k, v in f.items() if k != 'stop'} for f in failed], 'empty': empty,
            'not_returned': not_returned, 'settings': settings, **({'figures': _figures_said(seen, sent, images)} if seen else {})}


def _figures_said(seen: list[str], sent: list[str], images: bool) -> dict:
    """What the draft says of the figures in the clauses asked: {'in_clauses', 'sent', 'read', 'says'}; without a model that reads images, that they were not
    read and the items rest on the clauses' text."""
    missing = [f for f in seen if f not in sent]
    if not images:
        says = tr(f'这里配置的模型不读图：{"、".join(seen)} 没有读，规则条目只依据条款的文字',
                  f'The model set up here does not read images: {", ".join(seen)} not read; the items rest on the clauses\' text only')
    elif missing:
        says = tr(f'{"、".join(missing)} 没有读：一次调用最多 {MAX_FIGURES_PER_CALL} 张', f'{", ".join(missing)} not read: at most {MAX_FIGURES_PER_CALL} a call')
    else:
        says = tr(f'{"、".join(sent)} 随条款发给了模型', f'{", ".join(sent)} went to the model with their clauses')
    return {'in_clauses': seen, 'sent': sent, 'read': images and not missing, 'says': says}
