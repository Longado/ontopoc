"""The case drafter (agent case_drafter, C5a): a model drafts test cases from the clauses of a confirmed document, as one direct prompt would; code checks
every field, every citation and where every expected value comes from; the case check runs on the set at once; a person rules on what it leaves open.

One action (POST /api/workspace/case-sets/draft, by a person at the page) asks about a list of clauses (by default those the document's rule items cite, else
every numbered clause), split over at most MAX_CLAUSE_CALLS calls of as many clauses as the provider's output limit holds (clauses_per_call: about
TOKENS_PER_CLAUSE each, at most MAX_CLAUSES_PER_CALL), a section's clauses (R6.1, R6.2, R6.3) kept in one call where they fit, refused before any call when
it does not fit. With two clauses or more, one more call (the last: MAX_CALLS in all) sees every clause
asked together and drafts only the cases where clauses act together (INTERACTION_PROMPT): order and timing between clauses, preconditions one clause sets up
for another, combined conditions, conflicts and precedence, recovery after a fault, which fault is blamed. Each such case verifies two clauses or more and
may cite any of them; one backed by fewer than two clauses is refused (a clause backs a case when it is a clause of the document, sent to the call, and some
step or expected value of the case cites it; only such clauses count as covered, for any case). (The G2 measurement of 2026-12-08: drafted 9 clauses a call with no such call, the set
covered 53 and 54 of 96 required behaviours against 89 for the same model asked once, missing nearly every cross-clause one: a call could not cite a clause
it was not sent.) The calls are not chained: none reads another's reply, and none is retried. Temperature 0 is the gateway's (ontology_server.gateway_from_env).

What the model is sent: the clauses' own text (and, as context, that of every other clause asked and of a clause one of them names); the vocabulary's terms with their kind, values or range,
unit and description, leaving out any column marked not to be sent and refusing when the term column itself is; the state map's state names, not its codes;
and the distinct values each term was observed at in passed executed records (and how fast, when a record timed it), never a record, a row or a step, and
nothing of a column marked not to be sent on any type over the records. Only a confirmed document, vocabulary and state map are drafted from.

Executed records are optional (the first-hour walk of 2026-12-08 found them a wall for a lab with only its requirements). The drafter never needed them for
its words: the terms and states come from the confirmed vocabulary type and state map the rule items name (or the request does). Without records nothing
is sent as observed, the model is offered only "clause" and "default" as sources, a value it still says a run observed counts as a default (with a note,
no_runs), the case check runs on no run (so no value is ever "seen in a passed run"), and the set keeps records None, which the page says in words. With no
rule item and no vocabulary named there is nothing to write a case in: the refusal says so and links (next) to the document, where rule items are drafted.

What code does with a reply, case by case:
- a field of the wrong type, a method, a source label or a field nobody listed, a term or a state outside the vocabulary (with up to 3 near matches), a value
  the term does not take, or anything the plain columns cannot write, refuses the case with a reason (as the model's words: quotes_model); nothing crashes;
- every cited source must exist, a clause or a figure of the document or a term of the vocabulary, and must have been sent to the call: else an error on
  that case, kept with it. A cited clause should name a term or a state of the steps that cite it (normalised names, _Reader.citations), or hold a figure
  the case cites: else a note: on the adjudicated sets 0 of its 3 flags was a citation error (D26);
- figures (W4): a Word document's figures (document_answers.figures_of) go with the clauses that hold them, only to a model that reads images
  (agent_harness.reads_images), at most MAX_FIGURES_PER_CALL a call, under the prompt version's +figures.v1; a case citing one names it; what the model
  says a figure shows is kept as its words; without such a model the set says which figures were not read;
- the cases kept are written in the plain grammar (grammars/plain.py) as a new version of a dataset whose origin names the agent, the prompt version and the
  model, and case_check.run runs on it with the executed records and the confirmed rule items only (D21: a value only a proposed item gives is a default;
  a proposed item names no clause to ask about and no vocabulary either; review of 9d59915f). Each expected value is labelled by that check: rule, evidence (seen in a passed run) or
  default, shown beside what the model claimed; the defaults head the set, counted and grouped by value ("within 500 ms x 68");
- the coverage report is kept with the set: the clauses no kept case verifies are worked out by code from the clause list, and the model's own claim is shown
  beside them when it differs; its contradictions, decisions and steps that cannot be automated are kept as its words.
Its errors and omissions go to the question queue (question_queue, source case_check). Nothing drafted is confirmed: the set and every case are at level
drafted, kept in the name of the person who pressed the button, with the agent, the model and the prompt version."""
from __future__ import annotations

import difflib
import itertools
import json
import math
import re
import unicodedata
from contextlib import contextmanager, nullcontext
from functools import lru_cache
from urllib.parse import quote

from ontology_poc_generator import model_ledger
from ontology_poc_generator import case_check, change_walk, document_answers, model_text, rights, rule_items
from ontology_poc_generator.agent_harness import MAX_JSON_DEPTH, _depth, ask_model, blocked_refusal, reads_images, text_depth
from ontology_poc_generator.grammars import plain
from ontology_poc_generator.lang import english, speaking, tr
from ontology_poc_generator.model_gateway import reasoning_for
from ontology_poc_generator.object_types import ENUM_PREFIX, TYPE_PREFIX, _content, _visible, element_row, enum_id, type_id
from ontology_poc_generator.type_access import dataset_hidden, hidden_values
from ontology_poc_generator.workspace_store import current_dataset, dataset_records, drafted_by_model, element_ids, import_records, now_text, records_sha256

AGENT = 'case_drafter'
PROMPT_VERSION = 'case_drafter.v2'   # v2 (2026-12-08): the interaction call and its prompt; the clause prompt asks for depth on each clause
LEVEL = 'drafted'   # a drafted set never rises above this here: a person rules on each case
MAX_CALLS = 3   # model calls in one action (guardrails: at most 3 in one user action): MAX_CLAUSE_CALLS for the clauses, one for their interactions
MAX_CLAUSE_CALLS = 2
TOKENS_PER_CLAUSE = 2250   # of a call's max_tokens, thinking included: 14 clauses at OpenRouter's 32000, 3 at the 8192 of DeepSeek's own API and any other
                           # endpoint. Measured (breadth-1, Sonnet 5.5): 14 clauses wrote 20k to 32k tokens, 7k to 18k of them thinking; 4 of 15 calls hit 32000
MAX_CLAUSES_PER_CALL = 14   # 28 clauses an action. A case written compactly is about 250 tokens and a clause takes about 5 (normal path, each condition
                            # true and false, a boundary, a recovery): 14 clauses, about 17500 tokens and the report, fit the 32000 a call has on OpenRouter
                            # after the thinking (Sonnet 5.5 thought for 4600 to 7800 tokens a call under a 3000 cap, G2 2026-12-08)
OUTPUT_LIMITS = {   # each call's max_tokens by the provider the gateway names (model_gateway.PROVIDER_HOSTS); it counts the thinking too. The thinking setting
                   # itself is model_gateway.reasoning_for, by provider and model (a real run of the rule drafter thought for all 8192 tokens of a call)
    'openrouter': {'max_tokens': 32000},   # 16000 in v1 left about 2 cases a clause (G2): the model wrote short to fit
    'deepseek': {'max_tokens': 8192},   # DeepSeek's own API: its older models refuse more than 8192, and it takes no thinking control
}
DEFAULT_LIMITS = {'max_tokens': 8192}   # any other endpoint. A reply cut off at its limit keeps its complete cases and names the clauses it did not reach
ECHO_KEPT = 300   # characters of what the model wrote that a refusal repeats
MAX_CASES_PER_REPLY = 150
MODEL_SECONDS = 300
MAX_TERMS = 500
MAX_OBSERVED = 30   # distinct values sent per term
MAX_TEXT = 300   # characters of one purpose or one line of the report
MAX_LINES = 30   # lines of each list of the report, per call
MAX_SETS = 50   # sets kept; older ones are dropped
METHODS = ('decision_table', 'equivalence_class', 'boundary', 'state_transition', 'fault_injection', 'recovery')
COMES_FROM = {'clause': 'rule', 'observed': 'evidence', 'default': 'default'}   # the model's word -> the case check's label
NO_RUNS = 'no_runs'   # the note on a case whose model said a run observed a value when no executed records were used (counted as a default)
CASE_FIELDS = ('purpose', 'clauses', 'method', 'steps', 'expected', 'to_be_confirmed')
IGNORED_FIELDS = ('id', 'basis', 'note')   # a model's own number or note: not kept
STEP_FIELDS = ('term', 'value', 'from', 'for', 'sources')
WAIT_FIELDS = ('wait', 'sources')
CELL_FIELDS = ('term', 'value', 'comes_from', 'within', 'sources')
REPORT_LISTS = ('contradictions', 'decisions', 'not_automatable')
_OPEN = {'covering': re.compile(r'\s*\{.*?"covering"\s*:\s*', re.S), 'cases': re.compile(r'\s*\{.*?"cases"\s*:\s*\[', re.S)}
_TOKEN = re.compile(r'[^\s=>;]+')   # a value the plain columns can write
_LABEL = re.compile(r'[A-Za-z0-9_.()§\-]{1,20}')
_FIGURE = re.compile(r'fig-\d+')   # a figure's id in its document (document_answers.figures_of)
MAX_FIGURES_PER_CALL = 8   # figures sent with one call, those of the clauses to cover first: more are named as not sent
SHORT_DESCRIPTION = 3   # words: a vocabulary description this short is the signal's name in words ("Pump run command"), and a clause naming it names the term
FIGURE_PROMPT_VERSION = 'figures.v1'   # added to the prompt version of a call that sends figures; a call without figures goes out exactly as before
FIGURE_PROMPT = '''

Figures: `figures` lists the figures in the clauses ({"id", "clause"}); each image follows the request, labelled with its id. A figure is part of its clause: use what it shows as you use the clause's text. When a step or an expected value relies on a figure, cite the figure's id in its "sources" beside the clause. In the report, add "figures_read": [{"figure": "<id>", "shows": "<one sentence: what the figure shows that the cases rely on>"}].'''
_TABLE = '''CREATE TABLE IF NOT EXISTS case_draft_set (
    id INTEGER PRIMARY KEY AUTOINCREMENT, document TEXT NOT NULL, dataset TEXT, dataset_version INTEGER, model TEXT, prompt_version TEXT NOT NULL,
    level TEXT NOT NULL, by_name TEXT, by_user_id INTEGER, at TEXT NOT NULL, set_json TEXT NOT NULL)'''

_SHAPE = """{"purpose": "<one sentence>", "clauses": ["<clause id it verifies>"], "method": "<one of the methods>",
            "steps": [{"term": "<term>", "value": "<value>", "sources": ["<clause id or term>"]},
                      {"term": "<term>", "from": "<value before>", "value": "<value after>", "sources": [...]},
                      {"term": "<term>", "value": "<value>", "for": {"value": <number>, "unit": "ms" | "s" | "min"}, "sources": [...]},
                      {"wait": {"value": <number>, "unit": "ms" | "s" | "min"}, "sources": [...]}],
            "expected": [{"term": "<term>", "value": "<value>", "comes_from": "clause" | "observed" | "default", "sources": [...],
                          "within": {"value": <number>, "unit": "ms" | "s" | "min", "comes_from": "clause" | "observed" | "default"}}],
            "to_be_confirmed": ["<what is to be confirmed>"]}"""

_GIVEN = """the vocabulary (each term with its kind: state, input or output; its values or its range; its unit; a description when given); the names of the states; the values each term was observed at in passed runs (and how fast, in ms, when a run timed it); the design methods."""

_FIELDS = """Rules for the fields:
- Write every term exactly as the vocabulary spells it, and every value as text exactly as the vocabulary lists it ("0", "1"), a number inside the term's range ("8.5"), or a state's name ("Standby"). A value has no spaces.
- A step sets an input (or the state the case starts in); "from" makes it a change from one value to another (an edge); "for" says it has held that long; "wait" lets time pass and is a step of its own, never a term. Steps run in the order written.
- An expected value is what a term ends at; "within" is how soon after the last step. Leave "within" out unless the document gives the time: how fast a passed run was is what one bench did, not a limit.
- "within" and "to_be_confirmed" are optional; everything else is required. Write nothing the document does not say.
- Write the JSON compactly, with no indentation."""

_INVENT = """Use only the conditions the document states. Never invent a threshold or a time: when a case needs one the document does not give, write the case without it if you can, and say in "to_be_confirmed" what is to be confirmed. When a case needs a state the document gives no way into, start the case in that state and say so in "to_be_confirmed"."""

_CAN_FAIL = """Make every expected value able to fail: when another clause already forces the same value in the case's setup (a mode that holds an output, an input that keeps a fault active), change the setup so that only the clauses under test decide it; when a clause changes a value, start the case with that value at the other one. List in "clauses" only the clauses the case exercises."""

_SOURCES = """For each step and each expected value give the clause ids and vocabulary terms it relies on ("sources"). For each expected value say where it comes from: "clause" (a clause states it), "observed" (a passed run observed it) or "default" (your own choice); a "within" time says the same of itself."""

SYSTEM_PROMPT = f"""You draft test cases for a controller from clauses of a confirmed requirement document. Code checks every field you write, every source you cite and where every expected value comes from; a person rules on each case.

You are given: the clauses to cover (an id and the clause's text) and, as context only, the other clauses asked about and clauses they name (use them to set a case up so that it can fail); {_GIVEN}

Work like this:
1. First list the clause ids you will cover, and the ones you cannot read as a testable requirement, each with why.
2. Go deep on each clause: the normal path; each independent condition true and false; AND/OR combinations of its conditions; boundaries (just below, at, just above every threshold); durations (just short of, at, past every time, and a condition that drops out part-way and must hold again from the start); and recovery after a fault. Most clauses need 3 to 6 cases. A clause that acts only in a state or mode needs a case that starts in it and one that shows it does not act outside it. Cases where clauses act together are drafted in a separate call that sees every clause; here, a case verifies the clause it is written for.
3. {_INVENT}
4. {_CAN_FAIL} Every case carries the clause ids it verifies and one design method. {_SOURCES}
5. End with a coverage report: the clauses covered and not covered, contradictions you saw in the inputs, decisions a person must make, and steps that cannot be automated.

Answer with JSON only:
{{"covering": {{"clauses": ["<clause id>"], "cannot_read": [{{"clause": "<clause id>", "why": "<one sentence>"}}]}},
 "cases": [{_SHAPE}],
 "report": {{"covered": ["<clause id>"], "uncovered": ["<clause id>"], "contradictions": ["<one sentence>"], "decisions": ["<one sentence>"], "not_automatable": ["<one sentence>"]}}}}

{_FIELDS}"""

INTERACTION_PROMPT = f"""You draft test cases for a controller from the clauses of a confirmed requirement document: only the cases where two clauses or more act together. The cases for each clause on its own are drafted apart; do not repeat them. Code checks every field you write, every source you cite and where every expected value comes from; a person rules on each case.

You are given: every clause to cover (an id and the clause's text) and, as context only, clauses they name; {_GIVEN}

Read all the clauses together first. Go through every pair of clauses that share a term, a state, a mode or a timer, and every path through the states (into each state, out of it, and back to the start), and draft a case wherever they meet; a document of twenty clauses or more usually has 30 to 60 such cases. Spread them over the whole document: write one case for each meeting you found, from the first section to the last, before a second case on any one of them (a reply that runs long loses its last cases):
1. Order and timing: one clause's effect starts another clause's condition or its timer; a sequence through several clauses end to end; effects a clause requires in an order, checked in that order.
2. Preconditions: a clause that acts only in a state or mode that another clause leads into. Reach that state through the other clause's steps, and show that the clause does not act before it.
3. Combined conditions: the conditions of two clauses true at once, and each true while the other is false.
4. Conflicts and precedence: two clauses that set the same term to different values at once, or one that pre-empts another's transition or timer. When the document does not say which wins, do not assert both: expect only what both clauses agree on, or pick one side and say in "to_be_confirmed" which side and why; list the conflict in the report's contradictions.
5. Recovery after a fault: what a reset clears and what it leaves, what blocks a reset, the ways out of a fault state that are allowed and those that must not happen, how the controller recovers to a working state, and whether it trips again after a reset.
6. Failure attribution: which fault is blamed when two faults or causes occur, in each order, and which cause maps to which recorded fault.
{_INVENT}
{_CAN_FAIL}

Every case cites every clause it relies on: "clauses" lists the two clauses or more whose behaviour it checks, and a clause used only to reach the starting state goes in that step's "sources", not in "clauses". Give it one design method. {_SOURCES}
End with a report: contradictions you saw between clauses, decisions a person must make, and steps that cannot be automated.

Answer with JSON only:
{{"cases": [{_SHAPE}],
 "report": {{"contradictions": ["<one sentence>"], "decisions": ["<one sentence>"], "not_automatable": ["<one sentence>"]}}}}

{_FIELDS}"""


class DraftRefused(ValueError):
    """A draft request that cannot be served: str() says why, in the asker's language; `status` is the HTTP status; `next` (or None) the page where what is
    missing is made, as a hash link (#/documents/<id>, #/types/<name>)."""

    def __init__(self, message: str, status: int = 400, next: str | None = None):
        super().__init__(message)
        self.status, self.next = status, next


def _refuse(zh: str, en: str, status: int = 400, next: str | None = None):
    raise DraftRefused(tr(zh, en), status, next)


class _Refused(Exception):
    """One case of a reply that is not kept: why, in both languages, and the near matches when a name was not found."""

    def __init__(self, reason: dict, near=()):
        super().__init__(reason['en'])
        self.reason, self.near = reason, list(near)


def _both(fn) -> dict:
    """A sentence in both languages: {'en', 'zh'}; shown in the reader's (_speak)."""
    out = {}
    for code in ('en', 'zh'):
        with speaking(code):
            out[code] = fn()
    return out


def _shown(value) -> str:
    """What the model wrote, as a refusal repeats it: at most ECHO_KEPT characters, then how many more there were."""
    text = str(value)
    if len(text) <= ECHO_KEPT:
        return text
    return text[:ECHO_KEPT] + tr(f'…（另有 {len(text) - ECHO_KEPT} 字）', f'…({len(text) - ECHO_KEPT} more)')


def _no(zh: str, en: str, near=()):
    raise _Refused({'zh': zh, 'en': en}, near)


class Calls:
    """The model calls of one action: at most MAX_CALLS; one more is refused."""

    def __init__(self, limit: int | None = None):
        self.limit, self.made = MAX_CALLS if limit is None else limit, 0

    def spend(self) -> None:
        if self.made >= self.limit:
            _refuse(f'一次操作最多调用模型 {self.limit} 次', f'One action makes at most {self.limit} model calls')
        self.made += 1


# --- what the model is sent --------------------------------------------------------------------------------------------------------------------------------

def vocabulary_sent(records: list[dict], unsent: set[str]) -> list[dict]:
    """The vocabulary as the model reads it: each term with its kind, values (a list) or range ([low, high]), unit and description, without the columns marked
    not to be sent. Blank fields are left out; a term written twice is sent once."""
    read = rule_items.read_vocabulary(records)
    out = []
    for row in records:
        term = (row.get('term') or '').strip()
        if not term or term not in read:
            continue
        info, entry = read.pop(term), {'term': term}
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
    return out[:MAX_TERMS]


def states_sent(meanings: list[dict] | None) -> list[dict]:
    """The state names (with their other names), never their codes."""
    return [{'name': m['label'], **({'other_names': list(m['other_names'])} if m.get('other_names') else {})} for m in meanings or []]


def observed_sent(records: list[dict], terms) -> list[dict]:
    """Per vocabulary term, the distinct values passed records observed it at, and the distinct times they saw it within (ms): values, never a record. Only
    values the vocabulary takes (`terms`, case_check._Terms): one of a term's listed values, a number in its range, a state of the map, as the vocabulary
    spells it. A term with neither listed values nor a range is free text, and none of its values goes."""
    values: dict[str, set] = {}
    times: dict[str, set] = {}
    for r in records:
        if r['outcome'] != 'passed':
            continue
        for cell in r['observed']:
            term = cell['term']
            info = terms.vocabulary.get(term)
            if info is None or (info['values'] is None and info['range'] is None and not terms.is_state(term)):
                continue
            value = terms.value(term, cell['value'])
            if not terms.valid(term, value):
                continue
            values.setdefault(term, set()).add(terms.states['labels'][value] if terms.is_state(term) else value)   # a state by its name, as the cases write it
            if 'within_ms' in cell:
                times.setdefault(term, set()).add(cell['within_ms'])
    out = []
    for term in sorted(values):
        entry = {'term': term, 'values': sorted(values[term])[:MAX_OBSERVED]}
        if term in times:
            entry['within_ms'] = sorted(times[term])[:MAX_OBSERVED]
        out.append(entry)
    return out


def _records_unsent(conn, name: str) -> set[str]:
    """The columns of the records dataset that a type over it marks not to be sent."""
    out: set[str] = set()
    for element_id in element_ids(conn, TYPE_PREFIX):
        row = element_row(conn, element_id)
        if row is not None and row['content_json'] and _content(row).get('dataset') == name:
            out |= hidden_values(conn, element_id)
    return out


# --- the request: document, clauses, vocabulary, state map, records ---------------------------------------------------------------------------------------

def _document(conn, user, given) -> dict:
    row = element_row(conn, given) if isinstance(given, str) and given.startswith(document_answers.DOCUMENT_PREFIX) else None
    if not document_answers.may_read(conn, user, row):
        _refuse('没有这份文档', 'There is no such document', 404)
    if row['state'] != 'confirmed':
        _refuse(f'《{_content(row)["name"]}》还没有确认：只能从确认过的文档起草', f'"{_content(row)["name"]}" is not confirmed: only a confirmed document is drafted from', 409)
    return row


def _items_on(conn, user, document: str) -> tuple[list[dict], int]:
    """(the confirmed rule items on the document this person may see, in the document's order; how many more wait for confirmation). Drafting rests on
    confirmed material only (D21): a proposed item names no clause to ask about, no vocabulary, and gives no value the check labels "rule"."""
    rows = [element_row(conn, e) for (e,) in conn.execute("SELECT element_id FROM element_state WHERE element_id LIKE 'reqrule:%' ORDER BY element_id").fetchall()]
    rows = [r for r in rows if r is not None and r['state'] != 'rejected' and _content(r)['document'] == document and rule_items.visible(conn, r, user)]
    return sorted((r for r in rows if r['state'] == 'confirmed'), key=rule_items._order), sum(r['state'] != 'confirmed' for r in rows)


def _clauses_of(conn, document: str) -> dict[str, dict]:
    """The document's numbered clauses, {label: clause}, in its order (change_walk.clauses on its current passages)."""
    found = {}
    for c in change_walk.clauses(document_answers._passages(conn, document)):
        if c['label'] and c['label'] not in found:
            found[c['label']] = c
    return found


def _asked(given, clauses: dict, items: list[dict]) -> list[str]:
    """The clause ids to cover: as given, else those the document's rule items cite, else every numbered clause; each once, in the order given."""
    if given is None:
        cited = [_content(r).get('clause') for r in items]
        wanted = list(dict.fromkeys(c for c in cited if c in clauses)) or list(clauses)
    else:
        if isinstance(given, str):
            given = [given]
        if not isinstance(given, list) or not given or not all(isinstance(c, str) and c.strip() for c in given):
            _refuse('clauses 写一组条款编号', 'clauses is a list of clause numbers')
        wanted = list(dict.fromkeys(c.strip() for c in given))
        missing = [c for c in wanted if c not in clauses]
        if missing:
            _refuse(f'文档里没有这些条款：{"、".join(missing[:10])}', f'The document has no clause {", ".join(missing[:10])}')
    if not wanted:
        _refuse('文档里没有带编号的条款，起草不了', 'The document has no numbered clause to draft from', 409)
    return wanted


def _section(label: str) -> str:
    """The section of a clause: its number without the last part (R6 for R6.2); a number with no dot is a section of its own."""
    return label.rsplit('.', 1)[0] if '.' in label else label


def clauses_per_call(limits: dict) -> int:
    """How many clauses one call takes at these limits (limits_for): its max_tokens over TOKENS_PER_CLAUSE, at least 1, at most MAX_CLAUSES_PER_CALL."""
    return max(1, min(MAX_CLAUSES_PER_CALL, int(limits.get('max_tokens') or 0) // TOKENS_PER_CLAUSE))


def _batches(asked: list[str], per: int | None = None) -> list[list[str]]:
    """The clauses in as few calls as hold them at `per` each (MAX_CLAUSES_PER_CALL when not given); refused before any call when that is more than
    MAX_CLAUSE_CALLS. The clauses stay in the order asked and a section's clauses (one after another) in one call: of the ways to cut between sections, the
    one whose biggest call is smallest; when no cut between sections fits, split evenly by count."""
    per = MAX_CLAUSES_PER_CALL if per is None else per
    calls = math.ceil(len(asked) / per)
    if calls > MAX_CLAUSE_CALLS:
        most = MAX_CLAUSE_CALLS * per
        _refuse(f'按这个模型的回复长度上限，一次最多 {most} 个条款（{MAX_CLAUSE_CALLS} 次调用起草条款，每次 {per} 个，再一次起草条款之间的配合：最多调用模型 {MAX_CALLS} 次）：分几次起草',
                f'At most {most} clauses in one action at this model\'s output limit ({MAX_CLAUSE_CALLS} calls of {per} clauses and one for how they act together: at most {MAX_CALLS} model calls): draft them in parts')
    if calls <= 1:
        return [list(asked)]
    runs: list[list[str]] = []
    for c in asked:
        if runs and _section(runs[-1][-1]) == _section(c):
            runs[-1].append(c)
        else:
            runs.append([c])
    best = None
    for cuts in itertools.combinations(range(1, len(runs)), calls - 1):
        bounds = (0, *cuts, len(runs))
        parts = [[c for run in runs[a:b] for c in run] for a, b in zip(bounds, bounds[1:])]
        biggest = max(len(p) for p in parts)
        if biggest <= per and (best is None or biggest < best[0]):
            best = (biggest, parts)
    if best is not None:
        return best[1]
    per = math.ceil(len(asked) / calls)
    return [asked[i:i + per] for i in range(0, len(asked), per)]


def _basis_named(payload: dict, items: list[dict], doc: dict, waiting: int = 0) -> tuple[str, dict | None]:
    """(the vocabulary's name, the state map's reference): as the request names them, else the one the document's rule items share. With neither there is
    no term to write a case in: refused, naming what is missing and linking to the document, where rule items (which name a vocabulary) are drafted."""
    if 'vocabulary' in payload:
        return payload['vocabulary'], payload.get('states')
    if not items and waiting:
        name = _content(doc)['name']
        _refuse(f'《{name}》上有 {waiting} 条规则条目在等确认，还没有确认过的：起草只依据确认过的规则条目。先在这份文档的“规则条目”里确认它们，或者写明一张确认过的词表（vocabulary）',
                f'"{name}" has no confirmed rule items: {waiting} rule item{" waits" if waiting == 1 else "s wait"} for confirmation, and drafting rests only on '
                f'confirmed ones. Confirm them on the document first (under Rule items), or name a confirmed vocabulary type (vocabulary)',
                409, f'#/documents/{quote(doc["element_id"], safe="")}')
    if not items:
        name = _content(doc)['name']
        _refuse(f'《{name}》上还没有规则条目，请求里也没有写明词表：AI 不知道用哪些词写用例。先在这份文档的“规则条目”里起草并确认规则条目（规则条目写明了词表和状态表），'
                f'或者写明一张确认过的词表（vocabulary）',
                f'"{name}" has no rule items yet and no vocabulary is named, so there are no terms to write cases in. Draft and confirm rule items on the '
                f'document first (under Rule items: they name the vocabulary and the state map), or name a confirmed vocabulary type (vocabulary)',
                409, f'#/documents/{quote(doc["element_id"], safe="")}')
    used = {(_content(r)['vocabulary'], json.dumps(_content(r).get('states'), sort_keys=True)) for r in items}
    if len(used) != 1:
        _refuse('写明词表（vocabulary）和状态表（states）：这份文档上的规则条目没有用同一个', 'Name the vocabulary (vocabulary) and the state map (states): the rule items on this document do not share one')
    vocabulary, states = next(iter(used))
    return vocabulary, json.loads(states)


def _basis(conn, user, name, states_ref) -> tuple[dict, dict, dict | None, dict | None]:
    """(the vocabulary's dataset, the vocabulary, the state map's row, the state map), refused unless the vocabulary type and the state map's meanings are confirmed."""
    if not isinstance(name, str) or not name:
        _refuse('写明词表（vocabulary）', 'Name the vocabulary (vocabulary)')
    try:
        row, dataset, vocabulary = rule_items._vocabulary_of(conn, name, user)
        states_row, states = rule_items._states_of(conn, states_ref, vocabulary, user)
    except rule_items.RuleItemRefused as exc:
        raise DraftRefused(str(exc), exc.status)
    if row['state'] != 'confirmed':
        _refuse(f'词表“{name}”还没有确认：只用确认过的词表起草', f'The vocabulary "{name}" is not confirmed: only a confirmed vocabulary is drafted with', 409,
                f'#/types/{quote(name, safe="")}')
    if states_row is not None and states_row['state'] != 'confirmed':
        _refuse('状态表的含义还没有确认：只用确认过的含义起草', 'The state map\'s meanings are not confirmed: only confirmed meanings are drafted with', 409,
                f'#/types/{quote(states_ref["type"], safe="")}')
    return dataset, vocabulary, states_row, states


def _records(conn, payload: dict) -> tuple[dict | None, dict | None, list[dict], set[str]]:
    """(the records dataset, the record column mapping, the records as plain reads them, the columns not to be sent); (None, None, [], set()) when no
    records are named (absent, null or empty): the cases are drafted from the clauses alone."""
    name = payload.get('records')
    if name is None or (isinstance(name, str) and not name.strip()):
        if payload.get('record_columns') is not None:
            _refuse('record_columns 是执行记录的列对应：要同时写明执行记录（records）', 'record_columns maps the columns of the executed records: name them (records) too')
        return None, None, [], set()
    found = current_dataset(conn, name) if isinstance(name, str) and name.strip() else None
    if found is None:
        _refuse(f'没有叫“{name}”的数据集（执行记录）', f'There is no dataset "{name}" (executed records)', 404)
    try:
        columns = plain.columns_of(payload.get('record_columns'), plain.RECORD_COLUMNS)
    except ValueError as exc:
        _refuse(f'执行记录的列对应写得不对：{exc}', f'The record column mapping is not right: {exc}')
    rows = dataset_records(conn, found)
    if len(rows) > case_check.MAX_RECORDS:
        _refuse(f'执行记录最多 {case_check.MAX_RECORDS} 行，这一份有 {len(rows)} 行', f'The executed records hold at most {case_check.MAX_RECORDS} rows; this one has {len(rows)}')
    missing = [c for c in columns.values() if rows and c not in rows[0]]
    if missing:
        _refuse(f'执行记录没有这些列：{"、".join(missing)}', f'The executed records have no column {", ".join(missing)}')
    return found, columns, [plain.read_record(r, columns) for r in rows], _records_unsent(conn, found['name'])


# --- one case of a reply ---------------------------------------------------------------------------------------------------------------------------------

def _near(name: str, names) -> list[str]:
    names = sorted(names)
    close = [t for t in names if rule_items._one_apart(name, t)]
    close += [t for t in difflib.get_close_matches(name, names, n=3, cutoff=0.6) if t not in close]
    return close[:3]


def _text(given, what: tuple[str, str], most: int = MAX_TEXT) -> str:
    if not isinstance(given, str) or not given.strip() or len(given.strip()) > most or '\n' in given.strip():
        _no(f'{what[0]}要写一行文字，最多 {most} 个字', f'{what[1]} is one line of text, at most {most} characters')
    return given.strip()


def _num(x) -> str:
    return f'{x:g}'


class _Reader:
    """Reads one case of a reply against the vocabulary and the state map, into a plain row and what the set keeps of it."""

    def __init__(self, vocabulary: dict, states: dict | None, clauses: dict, terms: case_check._Terms, figures: dict | None = None,
                 descriptions: dict | None = None, runs: bool = True):
        self.vocabulary, self.states, self.clauses, self.terms = vocabulary, states, clauses, terms
        self.figures = figures or {}   # the document's figures: id -> the clause that holds it
        self.descriptions = descriptions or {}   # term -> its vocabulary description
        self.runs = runs   # False: no executed records were used, so a value or time the model says a run observed is its own choice (a default)

    def _source(self, said: str) -> tuple[str, bool]:
        """(the case check's label for the model's word, whether it was "observed" with no run to observe it: then it counts as a default)."""
        if said == 'observed' and not self.runs:
            return 'default', True
        return COMES_FROM[said], False

    def term(self, given, where: tuple[str, str]) -> str:
        if not isinstance(given, str) or not given.strip():
            _no(f'{where[0]}要写一个词表里的词（term）', f'{where[1]} needs a term of the vocabulary')
        name = given.strip()
        if name not in self.vocabulary:
            near = _near(name, self.vocabulary)
            hint_zh = f'；最接近的是 {"、".join(f"“{c}”" for c in near)}' if near else ''
            hint_en = f'; the closest are {", ".join(f"{chr(34)}{c}{chr(34)}" for c in near)}' if near else ''
            _no(f'{where[0]}：“{_shown(name)}”不在词表里{hint_zh}', f'{where[1]}: "{_shown(name)}" is not in the vocabulary{hint_en}', near)
        return name

    def value(self, term: str, given, where: tuple[str, str]) -> str:
        if not isinstance(given, str) or not given.strip():
            _no(f'{where[0]}：取值要照词表写成文字（不是数字）', f'{where[1]}: a value is written as text, as the vocabulary lists it')
        value = given.strip()
        info = self.vocabulary[term]
        if self.states and term in self.states['terms']:
            if rule_items._fold(value) in self.states['names']:
                return self.states['names'][rule_items._fold(value)]
            if value in self.states['labels']:
                return self.states['labels'][value]
            near = difflib.get_close_matches(value, sorted(self.states['codes']), n=3, cutoff=0.6)
            _no(f'{where[0]}：“{_shown(value)}”不是状态表里的状态{"；最接近的是 " + "、".join(near) if near else ""}',
                f'{where[1]}: "{_shown(value)}" is not a state of the state map{"; the closest are " + ", ".join(near) if near else ""}', near)
        if info['values'] is not None and value not in info['values']:
            _no(f'{where[0]}：“{_shown(value)}”不是“{term}”的取值（{", ".join(info["values"][:12])}）', f'{where[1]}: "{_shown(value)}" is not a value of "{term}" ({", ".join(info["values"][:12])})')
        if info['range'] is not None:
            try:
                inside = info['range'][0] <= float(value) <= info['range'][1]
            except ValueError:
                inside = False
            if not inside:
                _no(f'{where[0]}：“{_shown(value)}”不在“{term}”的范围 {_num(info["range"][0])}..{_num(info["range"][1])} 里',
                    f'{where[1]}: "{_shown(value)}" is outside the range of "{term}" ({_num(info["range"][0])}..{_num(info["range"][1])})')
        if not _TOKEN.fullmatch(value) or '->' in value:
            _no(f'{where[0]}：“{_shown(value)}”写不进用例的列（取值里不能有空格、=、>、;）', f'{where[1]}: "{_shown(value)}" cannot be written in the plain columns (no spaces, =, > or ; in a value)')
        return value

    def time(self, given, where: tuple[str, str], label: bool = False) -> tuple[str, str | None]:
        """("3 s", the model's source label or None)."""
        keys = {'value', 'unit', 'comes_from'} if label else {'value', 'unit'}
        if not (isinstance(given, dict) and {'value', 'unit'} <= set(given) <= keys and rule_items._number(given['value']) and given['value'] > 0):
            _no(f'{where[0]}：时间写成 {{value, unit}}，value 大于 0', f'{where[1]}: a time is written as {{value, unit}}, value above 0')
        if not isinstance(given['unit'], str) or given['unit'] not in plain.UNITS:
            _no(f'{where[0]}：时间单位要写 {"、".join(plain.UNITS)} 之一', f'{where[1]}: the time unit is one of {", ".join(plain.UNITS)}')
        comes = given.get('comes_from') if label else None
        if label and comes not in COMES_FROM:
            _no(f'{where[0]}：时间的 comes_from 写 clause、observed 或 default', f'{where[1]}: the time\'s comes_from is clause, observed or default')
        return f'{_num(given["value"])} {given["unit"]}', comes

    def sources(self, given, where: tuple[str, str]) -> list[str]:
        if not isinstance(given, list) or not all(isinstance(s, str) for s in given) or len(given) > 20:
            _no(f'{where[0]}：sources 写成一组条款编号或词', f'{where[1]}: sources is a list of clause ids or terms')
        return list(dict.fromkeys(s.strip() for s in given if s.strip()))

    def fields(self, node, allowed, where: tuple[str, str]) -> None:
        if not isinstance(node, dict):
            _no(f'{where[0]}要写成一个对象', f'{where[1]} must be an object')
        extra = sorted(set(node) - set(allowed))
        if extra:
            _no(f'{where[0]}没有这些字段：{_shown("、".join(map(str, extra)))}', f'{where[1]} has no field {_shown(", ".join(map(str, extra)))}')

    def case(self, given) -> dict:
        """The case read: {purpose, clauses, method, steps (plain text), expected ([{cell, term, value, within, claimed}]), sources, to_be_confirmed}."""
        if not isinstance(given, dict):
            _no('这一项不是一个用例的写法', 'This is not written as a case')
        extra = sorted(set(given) - set(CASE_FIELDS) - set(IGNORED_FIELDS))
        if extra:
            _no(f'用例没有这些字段：{_shown("、".join(map(str, extra)))}', f'A case has no field {_shown(", ".join(map(str, extra)))}')
        purpose = _text(given.get('purpose'), ('purpose', 'purpose'))
        clauses = given.get('clauses')
        if isinstance(clauses, str):
            clauses = [clauses]
        if not isinstance(clauses, list) or not clauses or not all(isinstance(c, str) and _LABEL.fullmatch(c.strip()) for c in clauses):
            _no('clauses 写一组它验证的条款编号', 'clauses is a list of the clause ids the case verifies')
        clauses = list(dict.fromkeys(c.strip() for c in clauses))
        if given.get('method') not in METHODS:
            _no(f'method 写这些之一：{"、".join(METHODS)}', f'method is one of {", ".join(METHODS)}')
        steps_given, cells_given = given.get('steps'), given.get('expected')
        if not isinstance(steps_given, list) or not steps_given or len(steps_given) > 40:
            _no('steps 写 1 到 40 步', 'steps is a list of 1 to 40 steps')
        if not isinstance(cells_given, list) or not cells_given or len(cells_given) > 20:
            _no('expected 写 1 到 20 个预期值', 'expected is a list of 1 to 20 expected values')
        steps, cited, uses = [], [], []
        for n, s in enumerate(steps_given, 1):
            where = (f'第 {n} 步', f'step {n}')
            if isinstance(s, dict) and 'wait' in s:
                self.fields(s, WAIT_FIELDS, where)
                steps.append(f'wait {self.time(s["wait"], where)[0]}')
                uses.append(None)
            else:
                self.fields(s, STEP_FIELDS, where)
                term = self.term(s.get('term'), where)
                value = self.value(term, s.get('value'), where)
                text = f'{term}={self.value(term, s["from"], where)}->{value}' if 'from' in s else f'{term}={value}'
                if 'for' in s:
                    text += f' for {self.time(s["for"], where)[0]}'
                steps.append(text)
                uses.append((term, value))
            cited.append((where, self.sources(s.get('sources'), where)))
        cells, no_runs = [], []
        for n, c in enumerate(cells_given, 1):
            where = (f'第 {n} 个预期值', f'expected value {n}')
            self.fields(c, CELL_FIELDS, where)
            term = self.term(c.get('term'), where)
            value = self.value(term, c.get('value'), where)
            if c.get('comes_from') not in COMES_FROM:
                _no(f'{where[0]}：comes_from 写 clause、observed 或 default', f'{where[1]}: comes_from is clause, observed or default')
            claimed, unrun = self._source(c['comes_from'])
            cell = {'cell': f'{term}={value}', 'term': term, 'value': value, 'within': None, 'claimed_value': claimed, 'claimed_time': None}
            if 'within' in c:
                within, comes = self.time(c['within'], where, label=True)
                timed, unrun_time = self._source(comes)
                unrun = unrun or unrun_time
                cell.update(cell=f'{term}={value} within {within}', within=within, claimed_time=timed)
            if unrun:
                no_runs.append(cell['cell'])
            cell['claimed'] = max((claimed, cell['claimed_time'] or claimed), key=case_check.SOURCES.index)   # the weaker of the value and the time
            cells.append(cell)
            uses.append((term, value))
            cited.append((where, self.sources(c.get('sources'), where)))
        tbc = given.get('to_be_confirmed', [])
        if not isinstance(tbc, list) or len(tbc) > 10:
            _no('to_be_confirmed 写一组句子', 'to_be_confirmed is a list of sentences')
        tbc = [_text(t, ('to_be_confirmed', 'to_be_confirmed')) for t in tbc]
        row = {'steps': '; '.join(steps), 'expected': '; '.join(c['cell'] for c in cells)}
        read = plain.read_case({**row, 'id': 'x'})
        if read['problems'] or len(read['steps']) != len(steps) or len(read['expected']) != len(cells):   # written as plain reads it, or not at all
            _no('这个用例写不进用例的列', 'This case cannot be written in the plain columns')
        return {'purpose': purpose, 'clauses': clauses, 'method': given['method'], 'steps': steps, 'expected': cells, 'cited': cited, 'uses': uses,
                'to_be_confirmed': tbc, 'no_runs': no_runs}

    def backed(self, read: dict, sent: set) -> list[str]:
        """The clauses that back a case read: those it verifies that are clauses of the document, were sent to the call that wrote it, and are cited by
        some step or expected value of it. Only these count as covered, and an interaction case needs two."""
        cited = {s for _, sources in read['cited'] for s in sources}
        return [c for c in read['clauses'] if c in self.clauses and c in sent and c in cited]

    def names(self, term: str, value) -> list[str]:
        """What a clause may call a step's signal or state: the term; its vocabulary description when that is SHORT_DESCRIPTION words or fewer; for the state
        term, the state's name and its other names."""
        out = [term]
        described = self.descriptions.get(term) or ''
        if described and len(described.split()) <= SHORT_DESCRIPTION:
            out.append(described)
        if self.states and term in self.states['terms'] and isinstance(value, str):
            out += [value] + [folded for folded, label in self.states['names'].items() if label == value]
        return out

    def figures_cited(self, read: dict) -> list[str]:
        """The document's figures the case cites, in the order first cited."""
        return list(dict.fromkeys(s for _, sources in read['cited'] for s in sources if s in self.figures))

    def unrun(self, read: dict) -> list[dict]:
        """A note for each expected value the model said a run observed when no executed records were used: it is counted as a default."""
        return [{'kind': NO_RUNS, 'source': None, 'says': _both(lambda cell=cell: tr(
            f'AI 说 {cell} 是通过的运行里见过的，但没有用执行记录：算作默认值', f'the AI says a passed run observed {cell}, but no executed records were used: '
            f'it counts as a default'))} for cell in read['no_runs']]

    def citations(self, read: dict, sent: set, sent_figures: set = frozenset()) -> tuple[list[dict], list[dict]]:
        """The citation errors and notes of a case read; `sent`: the clauses the call that wrote it was sent; `sent_figures`: the figures it was sent. An error
        only for what is certainly wrong (D26: a flag must not be wrong): a clause id the document does not have, a source that is neither a clause, a figure
        nor a term of the vocabulary, a figure the document does not have, a clause or a figure the model was not sent. Each is fixed in the case itself, by
        what it cites (D27).

        Support, a note (D26): a cited clause should name a term or a state of the steps and expected values that cite it (names(), matched as whole words
        after supports() normalises both), or hold a figure the case cites. Names cannot settle it (a negative case's setup cites the clause it tests, R2.2
        names only the state Dosing), and measured on the adjudicated case sets (eval-rehearsal 2026-12-08: the drafter's sets P and Q per step, the direct
        sets R, S and arm 2 by their requirements) it raised 3 flags, 0 of them adjudicated citation errors (precision 0 of 3), and none of the 3
        adjudicated citation errors was among them: so it is a note, "cited source ... doesn't mention ...", never a failure. A clause naming no term of the vocabulary at all
        and holding no figure the case cites cannot be checked by name: a note. A step or an expected value citing nothing: a note."""
        out: list[dict] = []
        notes: list[dict] = []
        uses = sorted({c['term'] for c in read['expected']} | {s.split('=', 1)[0] for s in read['steps'] if '=' in s})
        cited = {s for _, sources in read['cited'] for s in sources}
        figures_cited = set(self.figures_cited(read))
        by_source: dict[str, list] = {}
        for (_, sources), used in zip(read['cited'], read['uses']):
            for s in sources:
                by_source.setdefault(s, []).append(used)
        for clause in read['clauses']:
            if clause in self.clauses and clause in sent and clause not in cited:
                notes.append({'kind': 'not_cited', 'source': clause, 'says': _both(lambda clause=clause: tr(
                    f'验证的条款 {clause} 没有被任何一步或预期值引用', f'verifies {clause}, but no step or expected value cites it'))})
            if clause not in self.clauses:
                out.append({'kind': 'no_such_clause', 'source': clause, 'says': _both(lambda clause=clause: tr(
                    f'验证的条款 {clause} 不在文档里', f'verifies {clause}, which the document does not have'))})
            elif clause not in sent:
                out.append({'kind': 'not_sent', 'source': clause, 'says': _both(lambda clause=clause: tr(
                    f'验证的条款 {clause} 没有发给 AI', f'verifies {clause}, which was not sent to the AI'))})
        seen = set()
        for where, sources in read['cited']:
            if not sources:
                notes.append({'kind': 'no_source', 'source': None, 'says': _both(lambda where=where: tr(f'{where[0]}没有引用任何来源', f'{where[1]} cites no source'))})
            for s in sources:
                if s in seen:
                    continue
                seen.add(s)
                if s in self.clauses:
                    if s not in sent:
                        if s in read['clauses']:
                            continue   # said above, as a clause it verifies
                        out.append({'kind': 'not_sent', 'source': s, 'says': _both(lambda s=s: tr(
                            f'引用的来源 {s} 没有发给 AI', f'cited source {s} was not sent to the AI'))})
                        continue
                    text = self.clauses[s]['text']
                    if any(f'[{f}]' in text for f in figures_cited):
                        continue   # it holds a figure the case cites
                    citing = [u for u in by_source[s] if u is not None]
                    wanted = [n for term, value in citing for n in self.names(term, value)] if citing else \
                        [n for term in uses for n in self.names(term, None)]
                    if not any(supports(text, n) for n in self.vocabulary_names()):
                        notes.append({'kind': 'not_checkable', 'source': s, 'says': _both(lambda s=s: tr(
                            f'无法按名字核对这个引用：{s} 没有写出词表里的任何一个词', f"can't check this citation by name: {s} names no term of the vocabulary"))})
                    elif not any(supports(text, n) for n in wanted):
                        terms = sorted({term for term, _ in citing}) if citing else uses
                        notes.append({'kind': 'not_mentioned', 'source': s, 'says': _both(lambda s=s, terms=terms: tr(
                            f'引用的来源 {s} 没有提到 {"、".join(terms)}', f'cited source {s} doesn\'t mention {", ".join(terms)}'))})
                elif s in self.figures:
                    if s not in sent_figures:
                        out.append({'kind': 'not_sent', 'source': s, 'says': _both(lambda s=s: tr(
                            f'引用的图 {s} 没有发给 AI', f'cited figure {s} was not sent to the AI'))})
                elif _FIGURE.fullmatch(s):
                    out.append({'kind': 'no_such_figure', 'source': s, 'says': _both(lambda s=s: tr(
                        f'引用的图 {s} 不在文档里', f'cited figure {s}, which the document does not have'))})
                elif s not in self.vocabulary:
                    out.append({'kind': 'no_such_source', 'source': s, 'says': _both(lambda s=s: tr(
                        f'引用的来源“{_shown(s)}”既不是文档的条款，也不是词表里的词', f'cited source "{_shown(s)}" is neither a clause of the document nor a term of the vocabulary'))})
        return out, notes

    def vocabulary_names(self) -> list[str]:
        """Every name a clause may use for a term or a state (names()), over the whole vocabulary."""
        out = [n for term in self.vocabulary for n in self.names(term, None)]
        if self.states:
            out += list(self.states['codes']) + list(self.states['names'])
        return out


@lru_cache(maxsize=4096)
def _normal(text: str) -> str:
    """A name or a clause as the support check reads it: NFKC, case folded, "_" and "-" read as spaces, its spacing collapsed as check D-1 collapses it
    (model_text._flat)."""
    return model_text._flat(unicodedata.normalize('NFKC', str(text)).casefold().replace('_', ' ').replace('-', ' '))


def supports(clause_text: str, name: str) -> bool:
    """Whether the clause names this, as a whole word or phrase after _normal on both ("the flow rate" names flow_rate; "dose modes" names dose_mode)."""
    wanted = _normal(name)
    return bool(wanted) and re.search(r'(?<!\w)' + re.escape(wanted) + r's?(?!\w)', _normal(clause_text)) is not None


def limits_for(gateway) -> dict:
    """The limits of each call for the provider and model `gateway` names: max_tokens from OUTPUT_LIMITS (DEFAULT_LIMITS when it names no provider), and
    reasoning from model_gateway.reasoning_for where the provider takes one."""
    provider = getattr(gateway, 'provider', None)
    reasoning = reasoning_for(provider, getattr(gateway, 'model', None))
    return {**OUTPUT_LIMITS.get(provider, DEFAULT_LIMITS), **({'reasoning': reasoning} if reasoning else {})}


class TooDeep(ValueError):
    """A cut reply nested past agent_harness.MAX_JSON_DEPTH: nothing of it is read, not even the cases before the deep one."""


def _cut(text: str | None) -> dict | None:
    """What a reply cut off at the output limit did write: {'covering': its covering when complete, 'cases': the complete cases before the cut, in order}.
    None when the reply did not even open its list of cases. Raises TooDeep when its brackets nest past agent_harness.MAX_JSON_DEPTH (counted on the text:
    a case cut off mid-way cannot be parsed to measure), or a case does, or the parser recurses too deep."""
    opened = _OPEN['cases'].match(text or '')
    if not opened:
        return None
    if text_depth(text) > MAX_JSON_DEPTH:
        raise TooDeep('model reply nests too deep')
    decoder, out = json.JSONDecoder(), {'cases': []}
    head = _OPEN['covering'].match(text)
    if head and head.end() < opened.start():
        try:
            out['covering'] = decoder.raw_decode(text, head.end())[0]
        except RecursionError:
            raise TooDeep('model reply nests too deep') from None
        except ValueError:
            pass
    at = opened.end()
    while True:
        while at < len(text) and text[at] in ' \t\r\n,':
            at += 1
        try:
            one, at = decoder.raw_decode(text, at)
        except RecursionError:
            raise TooDeep('model reply nests too deep') from None
        except ValueError:
            return out
        if _depth(one) + 2 > MAX_JSON_DEPTH:   # the case sits two levels down: {"cases": [case]}
            raise TooDeep('model reply nests too deep')
        try:
            json.dumps(one, ensure_ascii=False).encode('utf-8')   # a lone surrogate: the cut is taken before this case
        except ValueError:
            return out
        out['cases'].append(one)


def _reached(cases: list) -> set:
    """The clauses the complete cases of a cut reply say they verify."""
    return {c for one in cases if isinstance(one, dict) and isinstance(one.get('clauses'), list) for c in one['clauses'] if isinstance(c, str)}


# --- the coverage report ---------------------------------------------------------------------------------------------------------------------------------

def _lines(given) -> tuple[list[str], int]:
    """A report list as kept: one-line sentences, at most MAX_LINES; (kept, how many were set aside)."""
    if not isinstance(given, list):
        return [], 0 if given is None else 1
    kept = [g.strip() for g in given if isinstance(g, str) and g.strip() and len(g.strip()) <= MAX_TEXT and '\n' not in g.strip()][:MAX_LINES]
    return kept, len(given) - len(kept)


def _labels(given) -> list[str]:
    return [g.strip() for g in given if isinstance(g, str) and _LABEL.fullmatch(g.strip())] if isinstance(given, list) else []


class _Report:
    """The model's coverage claims across the calls, kept apart from what code works out."""

    def __init__(self):
        self.claimed = {'covered': [], 'uncovered': [], 'cannot_read': [], 'will_cover': []}
        self.lists = {k: [] for k in REPORT_LISTS}
        self.problem = False
        self.any = False
        self.figures_read = []

    def add(self, reply: dict, interactions: bool = False, figures: set = frozenset()) -> None:
        """One reply's report. The interaction call's makes no claim of coverage: only its lists are kept. What it says a figure shows is kept (the
        model's words) for a figure the call was sent, one line each."""
        report, covering = reply.get('report'), reply.get('covering')
        said = report.get('figures_read') if isinstance(report, dict) else None
        for one in said if isinstance(said, list) else []:
            if isinstance(one, dict) and one.get('figure') in figures and isinstance(one.get('shows'), str) and one['shows'].strip() \
                    and len(one['shows'].strip()) <= MAX_TEXT and '\n' not in one['shows'].strip() and len(self.figures_read) < MAX_LINES:
                self.figures_read.append({'figure': one['figure'], 'shows': one['shows'].strip()})
        if interactions:
            for key in REPORT_LISTS:
                kept, dropped = _lines(report.get(key)) if isinstance(report, dict) else ([], 0)
                self.lists[key] += kept
                self.problem |= dropped > 0
            return
        if isinstance(report, dict):
            self.any = True
            for key in ('covered', 'uncovered'):
                if isinstance(report.get(key), list):
                    self.claimed[key] += _labels(report[key])
                else:
                    self.problem = True
            for key in REPORT_LISTS:
                kept, dropped = _lines(report.get(key))
                self.lists[key] += kept
                self.problem |= dropped > 0
        else:
            self.problem = True
        if isinstance(covering, dict):
            self.claimed['will_cover'] += _labels(covering.get('clauses'))
            for c in covering.get('cannot_read') or [] if isinstance(covering.get('cannot_read'), list) else []:
                if isinstance(c, dict) and isinstance(c.get('clause'), str) and _LABEL.fullmatch(c['clause'].strip()):
                    why = c.get('why') if isinstance(c.get('why'), str) and len(c['why']) <= MAX_TEXT else None
                    self.claimed['cannot_read'].append({'clause': c['clause'].strip(), 'why': why})
        elif covering is not None:
            self.problem = True

    def shown(self, asked: list[str], covered: list[str]) -> dict:
        uncovered = [c for c in asked if c not in covered]
        claimed = {k: list(dict.fromkeys(v)) if k != 'cannot_read' else v for k, v in self.claimed.items()} if self.any else None
        differs = claimed is not None and set(claimed['uncovered']) != set(uncovered)
        lists = {k: list(dict.fromkeys(v)) for k, v in self.lists.items()}   # a sentence two calls both wrote is kept once
        return {'asked': asked, 'covered': covered, 'uncovered': uncovered, 'claimed': claimed, 'differs': differs, **lists, 'report_problem': self.problem,
                'required': None, **({'figures_read': self.figures_read} if self.figures_read else {})}


# --- figures ---------------------------------------------------------------------------------------------------------------------------------------------

def _figure_order(figure: str) -> int:
    return int(figure.split('-', 1)[1])


def _figures_said(seen: list[str], sent: list[str], images: bool) -> dict:
    """What the set says of the figures in the clauses sent: {'in_clauses', 'sent', 'read' (every one was sent), 'says'}. Without a model that reads images,
    drafting works from the clauses' text and says the figures were not read."""
    missing = [f for f in seen if f not in sent]
    if not images:
        says = _both(lambda: tr(f'这里配置的模型不读图：{"、".join(seen)} 没有读，用例只依据条款的文字',
                                f'The model set up here does not read images: {", ".join(seen)} not read; the cases rest on the clauses\' text only'))
    elif missing:
        says = _both(lambda: tr(f'{"、".join(sent) or "没有图"} 随条款发给了模型；{"、".join(missing)} 没有读：一次调用最多 {MAX_FIGURES_PER_CALL} 张',
                                f'{", ".join(sent) or "No figure"} went to the model with their clauses; {", ".join(missing)} not read: at most {MAX_FIGURES_PER_CALL} a call'))
    else:
        says = _both(lambda: tr(f'{"、".join(sent)} 随条款发给了模型', f'{", ".join(sent)} went to the model with their clauses'))
    return {'in_clauses': seen, 'sent': sent, 'read': images and not missing, 'says': says}


# --- defaults --------------------------------------------------------------------------------------------------------------------------------------------

def _defaults(cases: list[dict], checked: bool) -> dict:
    """{count, of, by_value: [{value, count}], basis}: the expected values that rest on a default, as the case check labels them (or, when it could not run,
    as the model claimed them), each default part counted by its value: the value itself ("pump_state=Fault") or its time ("within 500 ms")."""
    cells = [c for case in cases for c in case['expected']]
    groups: dict[str, int] = {}
    count = 0
    for c in cells:
        if checked:
            if c['label'] != 'default':
                continue
            parts = c.get('default_parts') or ['value']
        else:
            parts = [p for p, src in (('value', c['claimed_value']), ('time', c['claimed_time'])) if src == 'default']
            if not parts:
                continue
        count += 1
        for p in parts:
            key = f'within {c["within"]}' if p == 'time' and c['within'] else f'{c["term"]}={c["value"]}'
            groups[key] = groups.get(key, 0) + 1
    by_value = [{'value': k, 'count': n} for k, n in sorted(groups.items(), key=lambda kv: (-kv[1], kv[0]))]
    return {'count': count, 'of': len(cells), 'by_value': by_value, 'basis': 'checked' if checked else 'claimed'}


def _label(cases: list[dict], run: dict | None) -> None:
    """Each expected value labelled by the case check (rule, evidence or default, and which part of a default has no support), beside the model's claim."""
    verdicts = {v['id']: v for v in (run or {}).get('verdicts') or []}
    for case in cases:
        v = verdicts.get(case['id'])
        parts = {}
        if v is not None:
            facts = next((c['facts'] for c in v['checks'] if c['check'] == 'no_default'), {})
            parts = {p['cell']: [k for k in ('value', 'time') if p.get(k) == 'default'] for p in facts.get('parts', [])}
        case['verdict'] = v['verdict'] if v else None
        case['check_errors'] = [c['kind'] for c in v['checks'] if c.get('severity') == 'error'] if v else []
        for n, cell in enumerate(case['expected']):
            got = v['cells'][n] if v is not None and n < len(v['cells']) else None
            cell['label'] = got['source'] if got else None
            cell['by'] = got['by'] if got else []
            cell['default_parts'] = parts.get(cell['cell']) if got and got['source'] == 'default' else None
            cell['differs'] = cell['label'] is not None and cell['label'] != cell['claimed']


# --- kept ------------------------------------------------------------------------------------------------------------------------------------------------

def _table(conn) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'case_draft_set'").fetchone() is not None


def drafted(conn, dataset: str, version: int) -> dict | None:
    """The drafted set kept for this dataset version ({id, model, prompt_version, by_name, asked: the clauses it was asked to cover}), or None when that
    version is not one the model drafted."""
    if not _table(conn):
        return None
    found = conn.execute('SELECT id, model, prompt_version, by_name, set_json FROM case_draft_set WHERE dataset = ? AND dataset_version = ? ORDER BY id DESC LIMIT 1',
                         (dataset, version)).fetchone()
    if found is None:
        return None
    return {**dict(zip(('id', 'model', 'prompt_version', 'by_name'), found[:4])), 'asked': json.loads(found[4])['coverage']['asked']}


def _dataset_name(doc: dict) -> str:
    """The name the drafted set of a document is kept under: from the document's id, which no other document shares."""
    return 'drafted-cases-' + re.sub(r'[^a-z0-9]+', '-', str(doc['element_id']).split(':', 1)[-1].lower()).strip('-')


def _name_free(conn, name: str, doc: dict) -> None:
    """Refuse (409) when the current version under `name` is not one the case drafter drafted for this document: a draft never writes over a set a person
    or another document keeps there."""
    now = current_dataset(conn, name)
    if now is None:
        return
    mine = drafted_by_model(now.get('origin'))
    if mine and _table(conn):
        row = conn.execute('SELECT document FROM case_draft_set WHERE dataset = ? AND dataset_version = ? ORDER BY id DESC LIMIT 1', (name, now['version'])).fetchone()
        mine = row is None or row[0] == doc['element_id']
    if not mine:
        _refuse(f'数据集“{name}”现在的版本不是用例起草员为这份文档起草的：不会盖掉它，先给它改名或删掉',
                f'The current version of the dataset "{name}" was not drafted by the case drafter for this document: it is not written over; rename or delete it first', 409)


def _speak(node):
    """The set as the reader reads it: every sentence kept in both languages ({'en', 'zh'}, under says or reason) in the reader's."""
    if isinstance(node, dict):
        out = {}
        for k, v in node.items():
            if k in ('says', 'reason') and isinstance(v, dict) and set(v) == {'en', 'zh'}:
                out[k] = v['en' if english() else 'zh']
            else:
                out[k] = _speak(v)
        return out
    if isinstance(node, list):
        return [_speak(v) for v in node]
    return node


def _store(conn, user, who, doc: dict, the_set: dict) -> int:
    stored = json.dumps(the_set, ensure_ascii=False)
    conn.execute(_TABLE)
    outer = conn.in_transaction   # the draft action holds the transaction: the set is kept or taken back with its dataset version and check run
    if not outer:
        conn.execute('BEGIN IMMEDIATE')
    try:
        made = conn.execute('INSERT INTO case_draft_set(document, dataset, dataset_version, model, prompt_version, level, by_name, by_user_id, at, set_json) '
                            'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)', (doc['element_id'], the_set['dataset'], the_set['dataset_version'], the_set['model'],
                                                                      the_set['prompt_version'], LEVEL, who, (user or {}).get('id'), the_set['at'], stored)).lastrowid
        back = conn.execute('SELECT set_json FROM case_draft_set WHERE id = ?', (made,)).fetchone()
        if back is None or back[0] != stored:
            raise DraftRefused(tr('起草的用例读回来和写进去的不一样，没有保存', 'The drafted set did not read back as written, so it was not kept'), 500)
        conn.execute('DELETE FROM case_draft_set WHERE id NOT IN (SELECT id FROM case_draft_set ORDER BY id DESC LIMIT ?)', (MAX_SETS,))
        if not outer:
            conn.execute('COMMIT')
    except BaseException:
        if not outer and conn.in_transaction:
            conn.execute('ROLLBACK')
        raise
    return made


def _gate(conn, user) -> None:
    """Who may draft and read a drafted set: as the case check (a builder or admin whom no type list, column rule or row rule limits)."""
    try:
        case_check._may(conn, user)
    except case_check.CaseCheckRefused as exc:
        raise DraftRefused(str(exc), exc.status)


@contextmanager
def _reading(conn):
    """The reads of one answer as one moment of the file (a deferred read transaction); inside a caller's transaction, that one."""
    if conn.in_transaction:
        yield
        return
    conn.execute('BEGIN')
    try:
        yield
    finally:
        conn.execute('COMMIT')


def cited_clauses(case: dict) -> list[str]:
    """The clauses of a kept case that code accepted as cited (_Reader.backed: a clause of the document, sent to the call that wrote it, that a step or an
    expected value cites), the only ones coverage counts. Kept with the case as `backed`; for a set kept before that, worked out the same way from what the
    case cites and its citation errors (a clause the document does not have, or one the call was not sent)."""
    if isinstance(case.get('backed'), list):
        return list(case['backed'])
    wrong = {e.get('source') for e in case.get('errors') or [] if e.get('kind') in ('no_such_clause', 'not_sent')}
    cited = set(case.get('sources') or [])
    return [c for c in case['clauses'] if c in cited and c not in wrong]


def _current(conn, the_set: dict) -> bool:
    now = current_dataset(conn, the_set['dataset']) if the_set.get('dataset') else None
    return bool(now and now['version'] == the_set['dataset_version'])


def kept(conn, user: dict | None, set_id: int) -> dict | None:
    """The set kept under this id, as stored (every sentence in both languages), when its document is one this person may read; None otherwise."""
    if not _table(conn):
        return None
    found = conn.execute('SELECT document, set_json FROM case_draft_set WHERE id = ?', (set_id,)).fetchone()
    doc = element_row(conn, found[0]) if found else None
    if doc is None or not document_answers.may_read(conn, user, doc):
        return None
    return json.loads(found[1])


def latest(conn, user: dict | None, document=None, set_id=None) -> dict:
    """GET /api/workspace/case-sets[?document=<id>]: the last drafted set (on that document) this person may see, as it was kept; {'set': None} when none.
    ?id=<n>: that set, a past one reopened (404 when there is none this person may see)."""
    _gate(conn, user)
    with _reading(conn):
        if set_id is not None:
            the_set = kept(conn, user, int(set_id)) if isinstance(set_id, str) and set_id.isdigit() and len(set_id) < 10 else None
            if the_set is None:
                _refuse('没有这个用例集', 'There is no such case set', 404)
            return {'set': {**_speak(the_set), 'id': int(set_id), 'current': _current(conn, the_set)}}
        if not _table(conn):
            return {'set': None}
        where, args = ('WHERE document = ?', (document,)) if document else ('', ())
        found = conn.execute(f'SELECT id, document, set_json FROM case_draft_set {where} ORDER BY id DESC LIMIT 1', args).fetchone()
        if found is None:
            return {'set': None}
        doc = element_row(conn, found[1])
        if doc is None or not document_answers.may_read(conn, user, doc):
            return {'set': None}
        the_set = json.loads(found[2])
        return {'set': {**_speak(the_set), 'id': found[0], 'current': _current(conn, the_set)}}


def history(conn, user: dict | None) -> dict:
    """GET /api/workspace/case-sets/history: the sets kept, newest first, on documents this person may read: counts, names and times only; a set's cases are
    read when it is reopened (latest with its id)."""
    _gate(conn, user)
    out = []
    with _reading(conn):
        rows = conn.execute('SELECT id, document, set_json FROM case_draft_set ORDER BY id DESC').fetchall() if _table(conn) else []
        readable: dict[str, bool] = {}
        for set_id, document, stored in rows:
            if document not in readable:
                doc = element_row(conn, document)
                readable[document] = doc is not None and document_answers.may_read(conn, user, doc)
            if not readable[document]:
                continue
            s = json.loads(stored)
            out.append({'id': set_id, 'document': document, 'document_name': s.get('document_name'), 'document_version': s.get('document_version'),
                        'dataset': s.get('dataset'), 'dataset_version': s.get('dataset_version'), 'model': s.get('model'), 'by': s.get('by'), 'at': s.get('at'),
                        'cases': len(s.get('cases') or []), 'defaults': {'count': s['defaults']['count'], 'of': s['defaults']['of']}, 'current': _current(conn, s)})
    return {'sets': out}


def choices(conn, user: dict | None, document) -> dict:
    """GET /api/workspace/case-sets/choices?document=<id>: what a draft on this document may pick: its numbered clauses (with their text), those drafted when
    none is picked (default_clauses: those the confirmed rule items cite), the confirmed vocabularies (types with a term column) and state maps (confirmed code meanings) this person may see, and
    the vocabulary and state map the document's rule items share (defaults; None when they do not share one)."""
    _gate(conn, user)
    with _reading(conn):
        doc = _document(conn, user, document)
        items, _waiting = _items_on(conn, user, doc['element_id'])   # confirmed rule items only, as a draft rests on (D21)
        clauses = _clauses_of(conn, doc['element_id'])
        cited = {_content(r).get('clause') for r in items}
        try:
            vocabulary, states = _basis_named({}, items, doc)
        except DraftRefused:
            vocabulary, states = None, None
        vocabularies, maps = [], []
        for element_id in sorted(element_ids(conn, TYPE_PREFIX)):
            row = element_row(conn, element_id)
            if row is None or row['state'] != 'confirmed' or not row['content_json'] or not _visible(conn, row, user):
                continue
            content = _content(row)
            if any(p.get('column') == 'term' for p in content.get('properties') or []):
                vocabularies.append({'id': content['english_name'], 'name': content.get('name') or content['english_name']})
        for element_id in sorted(element_ids(conn, ENUM_PREFIX)):
            row = element_row(conn, element_id)
            owner, _, column = element_id[len(ENUM_PREFIX):].partition(':')
            type_row = element_row(conn, type_id(owner))
            if row is None or row['state'] != 'confirmed' or not row['content_json'] or type_row is None or not _visible(conn, type_row, user):
                continue
            maps.append({'type': owner, 'column': column, 'name': f'{_content(type_row).get("name") or owner} · {column}'})
        return {'document': doc['element_id'], 'clauses': [{'id': c, 'text': clause['text'][:MAX_TEXT]} for c, clause in clauses.items()],
                'default_clauses': [c for c in clauses if c in cited] or list(clauses), 'vocabularies': vocabularies, 'states': maps,
                'defaults': {'vocabulary': vocabulary, 'states': states}}


# --- the action ------------------------------------------------------------------------------------------------------------------------------------------

def draft(conn, gateway, user: dict | None, payload: dict, who: str | None, lock=None) -> dict:
    """POST /api/workspace/case-sets/draft {document, records?, clauses?, vocabulary?, states?, record_columns?}: cases drafted by the model for the clauses, at
    most MAX_CALLS calls; each case checked, the set kept as a model-drafted dataset version in the plain grammar and checked by case_check at once, in `who`'s
    name. Returns {'set': the set as GET returns it, 'run': the case check as case_check.latest returns it, or None}. The model is asked without `lock`; what
    it handed back is checked and written under it."""
    _gate(conn, user)
    if not isinstance(payload, dict):
        _refuse('请求要是一个 JSON 对象', 'The request must be a JSON object')
    extra = sorted(set(payload) - {'document', 'records', 'clauses', 'vocabulary', 'states', 'record_columns', 'who'})
    if extra:
        _refuse(f'没有这些字段：{"、".join(extra)}', f'No field {", ".join(extra)}')
    doc = _document(conn, user, payload.get('document'))
    items, waiting = _items_on(conn, user, doc['element_id'])
    clauses = _clauses_of(conn, doc['element_id'])
    asked = _asked(payload.get('clauses'), clauses, items)
    limits = limits_for(gateway)
    batches = _batches(asked, clauses_per_call(limits))
    vocabulary_name, states_ref = _basis_named(payload, items, doc, waiting)
    vocab_dataset, vocabulary, states_row, states = _basis(conn, user, vocabulary_name, states_ref)
    unsent = hidden_values(conn, type_id(vocabulary_name))
    if 'term' in unsent:
        _refuse(f'词表“{vocabulary_name}”的 term 一列标了不发送给模型：不能起草', f'The term column of the vocabulary "{vocabulary_name}" is marked not to be sent to the model, so nothing can be drafted', 409)
    _name_free(conn, _dataset_name(doc), doc)   # before any model call
    rights.refuse_dataset(conn, user, [_dataset_name(doc)])   # a type on the set follows its edit list there too (rights.may_write_dataset)
    records_set, record_columns, records, records_unsent = _records(conn, payload)
    withheld = records_set is not None and bool({record_columns['observed'], record_columns['outcome']} & records_unsent)
    version = document_answers.version_number(conn, doc['element_id'], _content(doc).get('sha256'))
    figures = {f['id']: f for f in document_answers.figures_of(conn, doc['element_id'], data=True)}   # read with the document, which this person may read
    images = reads_images(gateway, AGENT)
    base = {'document': {'name': _content(doc)['name'], 'version': version},
            'vocabulary': vocabulary_sent(dataset_records(conn, vocab_dataset) if vocab_dataset else [], unsent),
            'states': states_sent(_content(states_row)['values'] if states_row else None),
            'observed': [] if withheld else observed_sent(records, case_check._Terms(vocabulary, states)), 'methods': list(METHODS), 'time_units': list(plain.UNITS),
            'comes_from': list(COMES_FROM) if records_set else [k for k in COMES_FROM if k != 'observed']}   # no run, no "observed"
    calls, replies, failed, model, settings, not_returned, cut_calls = Calls(), [], [], None, None, [], []
    blocked_by = None   # the first call that was blocked (off, cap): when no batch comes back, it is why
    figures_seen, figures_sent, prompt_versions = set(), set(), set()
    plan = [(False, batch) for batch in batches] + ([(True, asked)] if len(asked) >= 2 else [])   # the interaction call last, over every clause asked
    interactions = {'asked': False, 'cases': 0, 'refused': 0, 'returned': None}
    for together, batch in plan:
        whose = [] if together else batch   # the clauses a failure of this call leaves undrafted: none for the interaction call
        if failed and failed[-1].get('stop'):
            failed.append({'clauses': whose, **({'pass': 'interactions'} if together else {}),
                           'reason': _both(lambda: tr('没有问：模型账户余额不足', 'Not asked: the model account is empty'))})
            continue
        calls.spend()
        if together:
            interactions.update(asked=True, returned='nothing')
        named = {m for c in asked for m in re.findall(r'(?<![\w.])([A-Z]{1,3}\d+(?:\.\d+)+)', clauses[c]['text'][len(c):])}
        named = (named | set(asked)) - set(batch)   # as context: every other clause asked (the setup of a case comes from them) and the clauses they name
        request = {**base, 'clauses': [{'id': c, 'text': clauses[c]['text']} for c in batch],
                   'context': [{'id': c, 'text': clauses[c]['text']} for c in clauses if c in named]}
        sent = set(batch) | {c for c in clauses if c in named}
        shown = [f for c in list(batch) + [c for c in clauses if c in named] for f in figures.values() if f['clause'] == c]   # the clauses to cover first
        going = shown[:MAX_FIGURES_PER_CALL] if images else []
        figures_seen.update(f['id'] for f in shown)
        figures_sent.update(f['id'] for f in going)
        system, prompt_version = INTERACTION_PROMPT if together else SYSTEM_PROMPT, PROMPT_VERSION
        if going:   # only then: a call without figures goes out exactly as before
            request['figures'] = [{'id': f['id'], 'clause': f['clause']} for f in going]
            system, prompt_version = system + FIGURE_PROMPT, f'{PROMPT_VERSION}+{FIGURE_PROMPT_VERSION}'
            prompt_versions.add(prompt_version)
        judgement = ask_model(gateway, AGENT, prompt_version, system, request, MODEL_SECONDS, limits['max_tokens'], limits.get('reasoning'),
                              [{'id': f['id'], 'mime': f['mime'], 'data': f['data']} for f in going] or None, sent=model_ledger.PASSAGES)   # clause text (and figures: images are not names)
        model = judgement.model or model
        settings = judgement.settings or settings
        reply = judgement.reply
        try:
            cut, deep = _cut(judgement.content) if judgement.failure == 'not_json' and judgement.finish_reason == 'length' else None, False
        except TooDeep:
            cut, deep = None, True
        if deep:
            failed.append({'clauses': whose, **({'pass': 'interactions'} if together else {}), 'reason': _both(lambda: tr(
                '模型的回复嵌套太深，读不了：这几个条款什么都没留下', "The model's reply nests too deep to read: nothing of it was kept for these clauses"))})
        elif judgement.failure == 'request' and judgement.finish_reason == 'length':   # cut off before it wrote anything (all of it thinking, say)
            cut_calls.append({'pass': 'interactions' if together else 'clauses', 'clauses': list(batch)})
            replies.append((sent, {'cases': []}, judgement.model, together, {f['id'] for f in going}))
            not_returned += whose
        elif cut is not None:
            cut_calls.append({'pass': 'interactions' if together else 'clauses', 'clauses': list(batch)})
            replies.append((sent, cut, judgement.model, together, {f['id'] for f in going}))
            reached = _reached(cut['cases'])
            not_returned += [c for c in whose if c not in reached]
            if together:
                interactions['returned'] = 'cut'
        elif judgement.failure in ('request', 'blocked'):
            blocked_by = judgement if judgement.failure == 'blocked' else blocked_by
            failed.append({'clauses': whose, **({'pass': 'interactions'} if together else {}), 'reason': _both(judgement.said),
                           'stop': judgement.stops})
        elif judgement.failure == 'not_json' or not isinstance(reply, dict) or not isinstance(reply.get('cases'), list):
            failed.append({'clauses': whose, **({'pass': 'interactions'} if together else {}),
                           'reason': _both(lambda: tr('模型返回的不是约定的 JSON', 'The model did not return the agreed JSON'))})
        else:
            replies.append((sent, reply, judgement.model, together, {f['id'] for f in going}))
            if judgement.finish_reason == 'length':   # it parses, but the model stopped at the limit: its last cases may be missing all the same
                cut_calls.append({'pass': 'interactions' if together else 'clauses', 'clauses': list(batch)})
            if together:
                interactions['returned'] = 'cut' if judgement.finish_reason == 'length' else 'whole'
    if not replies:
        first = failed[0]['reason'] if failed else _both(lambda: tr('没有起草任何条款', 'No clause was drafted'))
        if blocked_by is not None:   # every batch was blocked (the switch is off, or the month's cap is reached): a 503 in the block's own words
            raise blocked_refusal(DraftRefused(blocked_by.message, blocked_by.status or 503), blocked_by)
        raise DraftRefused(first['en' if english() else 'zh'], 502)
    descriptions = {(r.get('term') or '').strip(): (r.get('description') or '').strip() for r in (dataset_records(conn, vocab_dataset) if vocab_dataset else [])
                    if 'description' not in unsent}
    reader = _Reader(vocabulary, states, clauses, case_check._Terms(vocabulary, states), {f: x['clause'] for f, x in figures.items()}, descriptions,
                     runs=records_set is not None)
    report = _Report()
    kept, refused = [], []
    for call, (sent, reply, _served, together, sent_figures) in enumerate(replies, 1):
        report.add(reply, interactions=together, figures=sent_figures)
        given = reply['cases']
        for n, one in enumerate(given[:MAX_CASES_PER_REPLY], 1):
            try:
                read = reader.case(one)
                read['backed'] = reader.backed(read, sent)
                if together and len(read['backed']) < 2:
                    only = _shown(', '.join(read['backed'])) if read['backed'] else tr('没有', 'none')
                    _no(f'条款之间配合的用例要验证两个或更多条款，每个都是文档里、发给了 AI、且被某一步或某个预期值引用的条款；这一条只有：{only}',
                        f'An interaction case verifies two clauses or more, each a clause of the document, sent to the AI and cited by one of its steps or expected '
                        f'values; this one has: {only}')
            except _Refused as exc:
                interactions['refused'] += together
                refused.append({'call': call, 'case': n, 'reason': exc.reason, 'near': exc.near, 'quotes_model': True})
                continue
            except (TypeError, KeyError, AttributeError, ValueError):   # a shape no check above names: refused, never a crash
                interactions['refused'] += together
                refused.append({'call': call, 'case': n, 'reason': _both(lambda: tr('这个用例有字段的类型不对', 'A field of this case is of the wrong type')),
                                'near': [], 'quotes_model': True})
                continue
            read['errors'], read['notes'] = reader.citations(read, sent, sent_figures)
            read['figures'] = [{'id': f, 'clause': figures[f]['clause']} for f in reader.figures_cited(read)]
            read['notes'] += reader.unrun(read)
            kept.append(read)
            interactions['cases'] += together
        if len(given) > MAX_CASES_PER_REPLY:
            refused.append({'call': call, 'case': None, 'near': [], 'quotes_model': False, 'reason': _both(lambda: tr(
                f'一次回复最多收 {MAX_CASES_PER_REPLY} 个用例，后面 {len(given) - MAX_CASES_PER_REPLY} 个没有读', f'At most {MAX_CASES_PER_REPLY} cases are read from one reply; {len(given) - MAX_CASES_PER_REPLY} more were not'))})
    kept = kept[:case_check.MAX_CASES]
    cases = []
    for n, read in enumerate(kept, 1):
        cases.append({'id': f'AI-{n:03d}', 'purpose': read['purpose'], 'clauses': read['clauses'], 'backed': read['backed'], 'method': read['method'], 'level': LEVEL,
                      'steps': read['steps'], 'expected': read['expected'], 'sources': list(dict.fromkeys(s for _, ss in read['cited'] for s in ss)), 'errors': read['errors'],
                      'notes': read['notes'], 'to_be_confirmed': read['to_be_confirmed'],
                      **({'figures': read['figures']} if read['figures'] else {})})
    covered = [c for c in asked if any(c in read['backed'] for read in kept)]   # only a clause some step or expected value of the case cites
    coverage = report.shown(asked, covered)
    prompt_version = max(prompt_versions, default=PROMPT_VERSION)   # with figures sent in any call, the figures addition's version is named
    origin = f'{AGENT}:{prompt_version}:{model}'
    with lock or nullcontext():
        _gate(conn, user)   # again under the lock: a type list, column rule or row rule set while the model answered holds (they are set under it)
        if dataset_hidden(conn, _dataset_name(doc), user):
            _refuse(f'没有叫“{_dataset_name(doc)}”的数据集可以写入，也不能用这个名字新建', f'There is no dataset named "{_dataset_name(doc)}" to write to, and it cannot be created with this name', 409)
        conn.execute('BEGIN IMMEDIATE')   # the dataset version, the check run and the set are kept or taken back together: a failure part-way leaves none
        try:
            dataset, run, check = None, None, {'refused': True, 'reason': _both(lambda: tr('没有留下任何用例，没有核对', 'No case was kept, so nothing was checked'))}
            if cases:
                rows = [{'id': c['id'], 'purpose': c['purpose'], 'requirements': '; '.join(c['clauses']), 'version': '' if version is None else str(version),
                         'steps': '; '.join(c['steps']), 'expected': '; '.join(x['cell'] for x in c['expected'])} for c in cases]
                _name_free(conn, _dataset_name(doc), doc)   # again under the write lock: someone may have uploaded one while the model answered
                rights.refuse_dataset(conn, user, [_dataset_name(doc)])   # and a list set while the model answered holds
                dataset = import_records(conn, _dataset_name(doc), rows, origin, records_sha256(rows), who=who or 'system', reuse=False)
                check_payload = {'document': doc['element_id'], 'cases': dataset['name'], **({'records': records_set['name']} if records_set else {}),
                                 **({'record_columns': payload['record_columns']} if payload.get('record_columns') is not None else {})}
                try:
                    run = case_check.run(conn, user, check_payload, who, records_optional=True, confirmed_only=True)['run']
                    check = {'run': run['id'], 'passes': run['passes'], 'fails': run['fails'], 'needs_runs': run['needs_runs'], 'errors': run['errors']['count'],
                             'notes': run['notes']['count']}
                    coverage['required'] = {'covered': run['omissions']['of'] - run['omissions']['count'], 'of': run['omissions']['of']}
                except case_check.CaseCheckRefused as exc:
                    said = str(exc)
                    check = {'refused': True, 'reason': {'en': said, 'zh': said}}   # said once, in the drafter's language
            _label(cases, run)
            the_set = {'defaults': _defaults(cases, run is not None), 'level': LEVEL, 'document': doc['element_id'], 'document_name': _content(doc)['name'],
                       'document_version': version, 'dataset': dataset['name'] if dataset else None, 'dataset_version': dataset['version'] if dataset else None,
                       'records': records_set['name'] if records_set else None, 'records_version': records_set['version'] if records_set else None,
                       'origin': origin, 'model': model, 'prompt_version': prompt_version,
                       'by': who, 'at': now_text(), 'calls': calls.made, 'max_calls': MAX_CALLS, 'observed_withheld': withheld, 'cases': cases, 'refused': refused,
                       'interactions': interactions, 'cut': cut_calls,
                       'failed': [{k: v for k, v in f.items() if k != 'stop'} for f in failed], 'not_returned': not_returned, 'settings': settings,
                       'coverage': coverage, 'check': check, 'citation_failures': sum(len(c['errors']) for c in cases),
                       'citation_notes': sum(n['kind'] != NO_RUNS for c in cases for n in c['notes']), 'to_be_confirmed': sum(bool(c['to_be_confirmed']) for c in cases),
                       **({'figures': _figures_said(sorted(figures_seen, key=_figure_order), sorted(figures_sent, key=_figure_order), images)} if figures_seen else {})}
            for c in cases:
                for cell in c['expected']:
                    cell.pop('default_parts', None)
            _store(conn, user, who, doc, the_set)
            conn.execute('COMMIT')
        except BaseException:
            conn.execute('ROLLBACK')
            raise
    return {'set': latest(conn, user, doc['element_id'])['set'], 'run': run}
