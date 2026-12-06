"""Check D-1, tests only: mark model text at the door, check it at the exit.

The property: nothing the model wrote reaches a person or an agent unless code checked it, or it is shown as the
model's. The door is `agent_harness.ask_model`, the one place a model reply is parsed. In test mode it notes every
sentence the reply holds that was not already in what the model was sent. The exits — an HTTP JSON reply, an MCP tool
result, a record a reader sees later — look for those sentences in what goes out, and raise when one turns up on a
path that `ALLOWED` below does not name and in a dict that does not carry one of `LABELS`.

Marking is by value, not by a `str` subclass: the product slices, strips, joins, formats and round-trips text through
JSON and SQLite, and each of those drops a subclass silently, so a subclass check would pass by losing its marks.
A value survives all of that; the costs: only prose is noted (8+ CJK characters, or 20+ characters in 4+ words; not a
dotted name like 订单.状态码), so a short label or value the model wrote is not followed; and a noted sentence that a
later prompt carries comes off, as someone has since typed it.

Check-only, behind guarded production hooks: on when ONTOPOC_MODEL_TEXT_CHECK is '1' (raise at the exit; tests/__init__.py
sets it) or 'collect' (list leaks in LEAKS without raising, to survey a suite run), or after enable(). Any other value or
none: `ENABLED` is False, every hook is one attribute read, nothing is noted and no output byte changes.
"""
from __future__ import annotations

import json
import os
import re
import threading

_MODE = os.environ.get('ONTOPOC_MODEL_TEXT_CHECK')
ENABLED = _MODE in ('1', 'collect')   # collect: note leaks in LEAKS without raising, to survey a suite run

# A dict that carries one of these set to true says its own strings are the model's: the page and the agent are told.
LABELS = ('reason_from_model', 'from_model')

# Where model text may go out as it is, each with its reason. One entry: (exit, path pattern, JSON key pattern, reason).
# exit: 'http', 'mcp' or 'record'. path: a regex matched in full against the route (HTTP: 'GET /api/...' with the query
# left off; MCP: the tool name; record: the table). key: a regex matched in full against the dotted JSON path of the
# value that holds the sentence, list positions written as [0], [1]... Keep it short: each entry is a promise the page or the
# agent is told this is the model's.
_ASK = r'(POST /api/workspace/ask|GET /api/workspace/ask/\d+)'
_EVAL = r'(result\.)?evaluation\.(asked\[\d+\]\.items|questions\.items|acceptance\.items)\[\d+\]\.(question|reasoning)'
_KEPT = {   # an Ask answer's keys, as it goes out and as it is kept (record qa_question, under "answer.")
    r'question': "the person's own question as they typed it: words that match an earlier model sentence are theirs",
    r'reasoning|steps\[0\]\.text': "the model's reading of the question, shown as 'Understood as' / the first step, beside the model's name",
    r'written': "the query text the model wrote (writes: 'query'); it runs only after compile_query checks it, and the page shows code's query_text",
    r'path|query\..*|steps\[\d+\]\.query\..*': "the model's structured query as code ran it; a lookup value in it is bound as data and shown as what was looked up",
    r'definitions_used\[\d+\]\.basis': "the model's note on a view it applied, kept in its structured reply; the view itself is resolved against confirmed views",
    r'documents\.quotes\[\d+\]\.(sentence\.)?quote': 'a quote code checked is verbatim in a confirmed passage',
    r'draft\.(reason|submit\.reason)': "an action draft is the model's proposal: the person reads it in the form and submits it, or not",
}
ALLOWED: list[tuple[str, str, str, str]] = [
    ('http', r'(POST|GET) /api/ontology/(build|confirm|jobs/\w+)', r'(result\.)?ontology\..*',
     "the draft ontology a build returns: the model's proposal, reviewed item by item before anyone confirms it"),
    ('http', r'(POST|GET) /api/ontology/.*', _EVAL,
     "the questions the model wrote for the evaluation round and its reading of each, listed as the model's round"),
    ('mcp', r'ask_question|confirm_derived|fix_question|list_questions',
     r'((asked\[\d+\]\.)?items|acceptance\.items|model_round|asked)\[\d+\]\.(question|reasoning)',
     "the same evaluation questions and readings, given to the agent as the model's round"),
    ('http', r'(GET|POST) /api/ontology/(runs/[^/]+/open-items|card)', r'(items|answered)\[\d+\]\.(ask|answer\.asked|facts\[\d+\])',
     'an open item about a gap the model named says so in its own words ("模型指出…") and carries from_model'),
    ('http', r'(GET|POST) /api/ontology/(runs/[^/]+/open-items|code-meanings/draft)', r'items\[\d+\]\.column\.values\[\d+\]\.recommendation\.basis',
     "a code meaning's recommendation is the model's draft; a person confirms each code"),
    *[('http', _ASK, key, reason) for key, reason in _KEPT.items()],
    *[('record', 'qa_question', rf'(answer\.)?({key})', reason) for key, reason in _KEPT.items()],
    ('http', r'GET /api/workspace/documents/.+', r'passages\[\d+\]\.text',
     "a document's own words: a model quote that matches one is the document's text"),
    ('http', r'POST /api/workspace/pipelines/ai/draft', r'(raw\.)?steps\[\d+\]\.summary',
     "a pipeline draft in the AI panel, shown as the AI's draft; applying it is the person's step"),
    ('http', r'POST /api/workspace/pipelines/ai/explain', r'text',
     "the explanation goes out with its label: written by AI, the step settings rule"),
    ('http', r'POST /api/workspace/types/suggest|GET /api/workspace/tasks', r'(proposed|tasks\[\d+\]\.proposed)\[\d+\]\.basis',
     "object type suggestions are drafts shown as the model's; applied only with a draft receipt"),
]


# Known findings (tests only): a test marked with tests.known_leak names one, and while it runs a leak that matches is
# counted, not raised, so the rest of the test still checks what it checks. Each entry says which kind it is: a defect
# on main, or a gap against the D-1 rule that is deliberate today. Neither is an allowance; each wants fixing.
_ASKED = rf'{_ASK}|qa_question'
DEFECTS: dict[str, tuple[str, str, str, str]] = {   # id: (exit, path, key, what it is), all three matched in full
    'D1': (r'http|record', _ASKED, r'(answer\.)?(reason|steps\[\d+\]\.text)',
           "Defect on main. Ask: a question the query cannot say (query_limit, ontology_gap) is refused with the model's own "
           "reasoning as the reason and as the Result step, with no reason_from_model; the page shows it as the refusal's "
           "reason and the MCP ask tool passes it on, whose instructions say a reason without reason_from_model is code's"),
    'D2': (r'http|record', _ASKED, r'(answer\.)?(reason|refusal\.(said|action)|steps\[\d+\]\.text)',
           "Gap against the D-1 rule, deliberate today; fix by labelling. Ask, no passage sent: a refused action draft (and a "
           "lookup that finds nothing) quotes the action name, type, key or value the model wrote inside the service's own "
           "sentence, unlabelled. Pinned on purpose by tests/golden/drafts_without_passages.json (the drafts-branch ruling) "
           "and action_drafts.sealed's docstring; with passages sent it is sealed"),
}
TOLERATED: list[str] = []   # the defect ids of the test now running
TOLERATED_SEEN: list[str] = []


def enable(mode: str = '1') -> None:
    """Turn the check on after import (the tests do, whatever imported the product first). '1' raises; 'collect' lists."""
    global _MODE, ENABLED
    _MODE, ENABLED = mode, mode in ('1', 'collect')


class ModelTextLeak(AssertionError):
    """Model text reached an exit that has not said it may show it."""


_lock = threading.Lock()
_noted: set[str] = set()
LEAKS: list[str] = []   # every leak raised, so a test harness can fail a test whose leak a broad except swallowed

_CJK = re.compile(r'[\u3400-\u9fff]')
_REFERENCE = re.compile(r'[\w-]+(?:[.=:][\w-]+)+')   # 订单.状态码=已取消, 库存快照.库存数量: a name code resolves, not prose


def _sentence(text: str) -> bool:
    """Prose, not a label: short names and codes the model echoes or proposes are checked by the feature's own code."""
    text = text.strip()
    if _REFERENCE.fullmatch(text):
        return False
    if len(_CJK.findall(text)) >= 8:
        return True
    return len(text) >= 20 and len(text.split()) >= 4


def _strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for v in value.values():
            yield from _strings(v)
    elif isinstance(value, (list, tuple)):
        for v in value:
            yield from _strings(v)


def note(reply, *sent) -> None:
    """At the door: remember the sentences of a parsed reply that the model did not get in what it was sent. A sentence
    noted before that is now in what the model is sent was typed by someone since: it is theirs too, and comes off."""
    given = '\n'.join(_strings(list(sent)))
    found = {s.strip() for s in _strings(reply) if _sentence(s) and s.strip() not in given}
    with _lock:
        _noted.difference_update({s for s in _noted if s in given})
        _noted.update(found)


def reset(to=()) -> None:
    with _lock:
        _noted.clear()
        _noted.update(to)


def noted() -> frozenset:
    with _lock:
        return frozenset(_noted)


def _hits(value, noted, path: str = '', labelled: bool = False):
    """(dotted key, sentence, labelled) for each string that holds a noted sentence."""
    if isinstance(value, str):
        for s in noted:
            if s in value:
                yield path or '.', s, labelled
                break
    elif isinstance(value, dict):
        mine = labelled or any(value.get(k) is True for k in LABELS)
        for k, v in value.items():
            yield from _hits(v, noted, f'{path}.{k}' if path else str(k), mine)
    elif isinstance(value, (list, tuple)):
        for i, v in enumerate(value):
            yield from _hits(v, noted, f'{path}[{i}]', labelled)


def allowed(exit: str, where: str, key: str) -> bool:
    return any(e == exit and re.fullmatch(p, where) and re.fullmatch(k, key) for e, p, k, _ in ALLOWED)


def check(exit: str, where: str, payload) -> None:
    """At an exit: raise when a noted sentence is in `payload` on a key `ALLOWED` does not name."""
    with _lock:
        noted = frozenset(_noted)
    if not noted:
        return
    if isinstance(payload, (bytes, bytearray)):
        payload = payload.decode('utf-8', 'replace')
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except ValueError:
            pass
    for key, sentence, labelled in _hits(payload, noted):
        if labelled or allowed(exit, where, key):
            continue
        known = [d for d in TOLERATED if re.fullmatch(DEFECTS[d][0], exit) and re.fullmatch(DEFECTS[d][1], where) and re.fullmatch(DEFECTS[d][2], key)]
        if known:
            TOLERATED_SEEN.extend(known)
            continue
        message = f'model text at {exit} {where} key {key}: {sentence[:120]!r}'
        LEAKS.append(message)
        if _MODE == '1':
            raise ModelTextLeak(message)
