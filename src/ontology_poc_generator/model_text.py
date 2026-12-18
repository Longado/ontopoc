"""Check D-1, tests only: mark model text at the door, check it at the exit.

The property: nothing the model wrote reaches a person or an agent unless code checked it, or it is shown as the
model's. The door is `agent_harness.ask_model`, the one place a model reply is parsed. In test mode it notes every
sentence the reply holds that was not already in what the model was sent. The exits — an HTTP JSON reply, an MCP tool
result, a record a reader sees later — look for those sentences in what goes out, and raise when one turns up on a
path that `ALLOWED` below does not name and in a dict that does not carry one of `LABELS`.

Marking is by value, not by a `str` subclass: the product slices, strips, joins, formats and round-trips text through
JSON and SQLite, and each of those drops a subclass silently, so a subclass check would pass by losing its marks.
A reply's prose is cut into sentences (on 。！？；!?; a full stop before a space, and line breaks); a sentence with 6+ CJK
characters, or 4+ words in 20+ characters, is noted. It is found again by any run of 12 characters holding 8+ CJK
characters (a CJK sentence) or of 6 words (any other) taken from it; a sentence too short for a run is found whole, and
only noted when it sits in a field that holds prose (PROSE_KEYS), so a short name the model proposes is not. All this after whitespace is collapsed on both sides: a reason the product
re-joins, cuts or partly copies is still caught. What the model was sent is not noted, run by run. A mark comes off only
when a person types the words (a free-text field at the top of an HTTP request or MCP tool call, see TYPED), never when the product
forwards them to the next model call.

Check-only, behind guarded production hooks: on when ONTOPOC_MODEL_TEXT_CHECK is '1' (raise at the exit; tests/__init__.py
sets it) or 'collect' (list leaks in LEAKS without raising, to survey a suite run), or after enable(). Any other value or
none: `ENABLED` is False, every hook is one attribute read, nothing is noted and no output byte changes.
"""
from __future__ import annotations

import csv
import io
import json
import os
import re
import threading
import unicodedata
import zipfile

_MODE = os.environ.get('ONTOPOC_MODEL_TEXT_CHECK')
ENABLED = _MODE in ('1', 'collect')   # collect: note leaks in LEAKS without raising, to survey a suite run

# A dict that carries one of these set to true says that the keys named (relative to that dict, matched in full) are the
# model's, or quote the model: the page and the agent are told. A label clears only those keys, never the rest of the dict.
LABELS = {
    'reason_from_model': r'reason|steps\[\d+\]\.text',
    'from_model': r'reason|text|about|ask|facts\[\d+\]|steps\[\d+\]\.text',
    'quotes_model': r'reason|said|action|text|steps\[\d+\]\.text',
    # cases the case drafter wrote (a dataset version whose origin is case_drafter:...): a case check run or a change reach over them, or the dataset itself
    'drafted_by_model': r'(verdicts|affected|unsure)\[\d+\]\.purpose|preview\.rows\[\d+\]\[\d+\]|columns\[\d+\]\.values.*|file(\[\d+\]\[\d+\]|\..+)|drafter_cells\..+',
    # ...and a download of such a version (file_payload): its file name and its X-OntoPoc-Drafted-By-Model header say so, so every cell of it is the model's;
    # in a set exported into a lab's template, only the cells its provenance sheet says the drafter wrote, in a column its X-OntoPoc-Model-Written-Columns
    # header names (drafter_cells): the lab's own cells are checked
    # what a model wrote, by the mark that travels with the data (workspace_store.model_written_columns): a column of a dataset, a pipeline or an object type, a
    # pipeline step's trial answer, a statistic of such a column, a case check over such cases. A table ({columns, rows}) is labelled by column, not here: see _marked
    # groups of a chart, a board card or an answer made by a column the model wrote (or an AI-generated property): each group's key and label are the model's
    # values; what code counted, added up or averaged over them is not
    'groups_model_written': r'(answer\.)?groups\[\d+\]\[0\]|evidence\[\d+\]\.(group|examples\[\d+\])|(.*\.)?(groups|table|hidden_groups)\[\d+\]\.(key|label)',
    'model_written': r'(verdicts|affected|unsure)\[\d+\]\.purpose|(values|raw|min|max|top|options|near_key|key_check)((\[\d+\])?(\..+)?)',
    # what an outside MCP tool returned or says of itself (outside_mcp, A3): a call's text, a tool's description, a value a step wrote that the outside text
    # also says. Marked at its own door (outside_mcp.run) like the model's words, and shown only where this label says it is outside text
    # a board change the model proposed in the chat (board_chat): code's own text of its query, which carries the values the model wrote in its conditions
    'query_model_written': r'query_text|change\.query|spec\.components\[\d+\]\.(text|query\.filters\[\d+\]\.value(\[\d+\])?)|tiles\[\d+\]\.query_text|preview\.components\[\d+\]\.result\.(text|answer\.(share\.equals|query\.where\[\d+\]\..+)|query\.filters\[\d+\]\.value(\[\d+\])?)',
    'outside_text': r'text|description|value',
}

# The free-text fields a person types, at the top of an HTTP request body or MCP tool arguments: words there are theirs from then on. The same key nested deeper (a card, a
# spec, a list of items) is data the page or an agent forwards, often the model's own, and takes no mark off.
TYPED = ('question', 'purpose', 'sentence', 'message', 'text', 'asked', 'instructions')   # instructions: an agent profile's, a person's words (agent_profiles)

# Where model text may go out as it is, each with its reason. One entry: (exit, path pattern, JSON key pattern, reason).
# exit: 'http', 'mcp' or 'record'. path: a regex matched in full against the route (HTTP: 'GET /api/...' with the query
# left off; MCP: the tool name; record: the table). key: a regex matched in full against the dotted JSON path of the
# value that holds the sentence, list positions written as [0], [1]... Keep it short: each entry is a promise the page or the
# agent is told this is the model's.
_ASK = r'(POST /api/workspace/ask|GET /api/workspace/ask/\d+)'
_EVAL = r'(result\.)?evaluation\.(asked\[\d+\]\.items|questions\.items|acceptance\.items)\[\d+\]\.(question|reasoning|note)'
_KEPT = {   # an Ask answer's keys, as it goes out and as it is kept (record qa_question, under "answer.")
    r'question': "the person's own question as they typed it: words that match an earlier model sentence are theirs",
    r'reasoning|steps\[0\]\.text': "the model's reading of the question, shown as 'Understood as' / the first step, beside the model's name",
    r'query_text': "code's own rendering of the query it compiled and ran: it repeats what the model wrote only after compile_query checked it",
    r'written': "the query text the model wrote (writes: 'query'); it runs only after compile_query checks it, and the page shows code's query_text",
    r'path|query\..*|steps\[\d+\]\.query\..*': "the model's structured query as code ran it; a lookup value in it is bound as data and shown as what was looked up",
    r'trace\[\d+\]\.(purpose|written|query_text|path|query\..*|within\..*|anchors\[\d+\]\.value)|numbers\[\d+\]\.query_text|refusal\.anchors\[\d+\]\.value':
        "a step of a plan in steps (writes: 'steps'): the model's purpose line and query as it wrote them, beside code's compiled query_text, the query it ran and "
        "the values it checked against the data; the step's count and status are code's",
    r'revisions\[\d+\]\.dropped\[\d+\]\.(purpose|written)': "a step the writer planned and a look replaced, kept with the purpose and query as it wrote them; it never ran",
    r'definitions_used\[\d+\]\.basis': "the model's note on a view it applied, kept in its structured reply; the view itself is resolved against confirmed views",
    r'documents\.quotes\[\d+\]\.(sentence\.)?quote': 'a quote code checked is verbatim in a confirmed passage',
    r'draft\.(reason|object|key\..*|params\..*|values\..*|asked\..*|beside\[\d+\]\..*|submit\..*)':
        "an action draft's fields are the model's proposal, shown as a draft: the person reads it in the form and submits it, or not",
}
ALLOWED: list[tuple[str, str, str, str]] = [
    ('http', r'(POST|GET) /api/ontology/.*', r'(result\.)?ontology\..*',
     "the draft ontology a build returns, and every run route that returns the run with it: the model's proposal, reviewed item by item before anyone confirms it"),
    ('http', r'GET /api/ontology/runs/[^/]+', r'ontology\..*',
     "a saved run reopened: the same draft ontology its build returned, still the model's proposal until confirmed item by item"),
    ('http', r'(POST|GET) /api/ontology/.*', _EVAL,
     "the questions the model wrote for the evaluation round and its reading of each, listed as the model's round"),
    ('mcp', r'list_objects', r'(objects|left_out)\[\d+\]\.(label|definition)',
     "the same draft ontology the HTTP run routes return, as list_objects gives it: the model's proposal, reviewed item by item before anyone confirms it"),
    ('mcp', r'list_relations', r'relations\[\d+\]\.(label|meaning)',
     "the same draft ontology the HTTP run routes return, as list_relations gives it: the model's proposal, reviewed item by item before anyone confirms it"),
    ('mcp', r'ask_question|confirm_derived|fix_question|list_questions',
     r'((asked\[\d+\]\.)?items|acceptance\.items|model_round|asked)\[\d+\]\.(question|reasoning)',
     "the same evaluation questions and readings, given to the agent as the model's round"),
    ('http', r'(GET|POST) /api/ontology/(runs/[^/]+/open-items|card)', r'(items|answered)\[\d+\]\.(ask|answer\.asked|facts\[\d+\])',
     'an open item about a gap the model named says so in its own words ("模型指出…") and carries from_model'),
    ('http', r'(GET|POST) /api/ontology/(runs/[^/]+/open-items|code-meanings/draft)', r'items\[\d+\]\.column\.values\[\d+\]\.recommendation\.(basis|description|label)',
     "a code meaning's recommendation is the model's draft; a person confirms each code"),
    *[('http', _ASK, key, reason) for key, reason in _KEPT.items()],
    *[('record', 'qa_question', rf'(answer\.)?({key})', reason) for key, reason in _KEPT.items()],
    *[('mcp', 'ask', key, reason) for key, reason in _KEPT.items()],   # the MCP ask tool gives the agent the same answer, leaner
    # a shared thread (ask_threads): each turn is an Ask answer, shown as its viewer may see it; to its asker and an admin as kept, to anyone else worked out
    # again from its plan with the model's reading and purposes left out
    *[('http', r'GET /api/workspace/ask/threads/\d+', rf'turns\[\d+\]\.({key})', reason) for key, reason in _KEPT.items()],
    *[('mcp', 'read_thread', rf'turns\[\d+\]\.({key})', reason) for key, reason in _KEPT.items()],
    ('record', 'assistant_turn', r'card\..*',
     "a kept builder-mode turn's card is the AI panel's card as the page showed it, labelled as the assistant's, and shown again so"),
    ('http', r'GET /api/workspace/notices', r'notices\[\d+\]\.text',
     "the same approval notices read back (a notice about a definition sent back is code's words, checked when it is written)"),
    ('record', 'notice/approved', r'text',
     "an approval notice quotes the values one person submitted and another approved, after check_submit checked them"),
    ('record', 'notice/received', r'text',
     "a notice at receipt quotes the values an agent's request asked for, after check_submit checked them, and says they are reported and not approved"),
    ('http', r'GET /api/workspace/documents/.+', r'passages\[\d+\]\.text',
     "a document's own words: a model quote that matches one is the document's text"),
    ('http', r'POST /api/workspace/pipelines/ai/draft', r'(raw\.)?(steps\[\d+\]\.summary|basis)',
     "a pipeline draft in the AI panel and its basis, shown as the AI's draft; applying it is the person's step"),
    ('http', r'POST /api/workspace/pipelines/ai/explain', r'text',
     "the explanation goes out with its label: written by AI, the step settings rule"),
    ('http', r'POST /api/workspace/types/suggest|GET /api/workspace/tasks', r'(proposed|tasks\[\d+\]\.proposed)\[\d+\]\.basis',
     "object type suggestions are drafts shown as the model's; applied only with a draft receipt"),
    # A7, an AI-generated derived property (ai_properties): the value of each row is the model's answer, checked against the output type (a short text at most
    # max_chars long). Each exit below carries the value beside ai_generated (on the property, its column, or the line that names it): the page badges it "AI-generated".
    ('http', r'GET /api/workspace/types/[^/]+/derived', r'derived\[\d+\]\.(trial\.examples\[\d+\]\.value|ai\.review_rows\[\d+\]\.(ai\[\d+\]|expected)|ai\.labels\[\d+\]\.expected)',
     "an AI-generated property's values and its sample review's answers (beside the answer a person expected), on its card, which carries ai_generated and the badge"),
    ('http', r'POST /api/workspace/types/derived/ai(/(update|review|label))?', r'trial\.examples\[\d+\]\.value|rows\[\d+\]\.(values\[\d+\]|expected)|labels\[\d+\]\.expected',
     "the same values and review answers (beside the answer a person expected), returned to the person who saves, labels or reviews the AI-generated property"),
    # Not let through by route any more (D-1 sweep, 2026-12-08): a cell of a type's objects, of the explorer's table or object, of a list a query found and of a
    # low-code page's object view (its column says model_written: _marked clears that column only); a group of a chart, a board card, a page's card, an Ask or
    # Query answer, a thread's turn (its result says groups_model_written when it groups by a column the model wrote or an AI-generated property: LABELS).
    ('http', r'POST /api/workspace/case-sets/draft|GET /api/workspace/case-sets',
     r'set\.(cases\[\d+\]\.(purpose|to_be_confirmed\[\d+\])|coverage\.((contradictions|decisions|not_automatable)\[\d+\]|claimed\.cannot_read\[\d+\]\.why|figures_read\[\d+\]\.shows))',
     "a case set the model drafted (case_drafter): a set at level drafted, shown under the model's name and prompt version; each case's purpose and open points, "
     "the coverage report's sentences and what it says a figure shows (text the model read from an image) are its words, and code's own counts (uncovered "
     "clauses, defaults, citations) are shown beside them"),
    ('http', r'GET /api/workspace/case-sets/export', r'cells\.OntoPoc (note|provenance)!.+',
     "a drafted case set written into a lab's template (case_template): OntoPoc's own two sheets, the note (level drafted, the model and the prompt) and the "
     "provenance of every cell written, may quote the model beside their labels; the cells the drafter wrote are cleared by the drafted label "
     "(file_payload), and every other cell of the lab's template is checked"),
    ('http', r'POST /api/workspace/dashboards/draft',
     r'title|spec\.components\[\d+\]\.(title|text)|components\[\d+\]\.(title|query_text)|dropped\[\d+\]\.title|preview\.(components\[\d+\]\.(title|result\.text)|headline\.(text|grey\[\d+\]|waiting\[\d+\]|unavailable\[\d+\]))',
     "a board draft (board_drafter): its title and captions are the model's, shown as the draft; each query_text is code's own text of the spec the board saves and runs (a chart's view and every statistic included), and nothing is saved until the person presses Apply"),
    # a board made from the chat (board_chat): the model proposes changes, each shown to the person before it is applied. A proposal's caption, title and summary
    # (code's sentence around the model's caption) are the model's; the query_text and sources are code's own reading of what would be saved. In the board as it
    # stands, the titles of tiles marked model_written (and the board's own name, title_model_written) are the model's until a person edits them or saves the board.
    ('http', r'POST /api/workspace/dashboards/chat/propose', r'proposals\[\d+\]\.(caption|title|summary|change\.(caption|title))',
     "a change the model proposes to a board in the chat: its caption, title and the sentence that quotes them are the model's, shown as a proposal the person accepts or leaves"),
    ('http', r'POST /api/workspace/dashboards/chat/apply', r'title|spec\.components\[\d+\]\.title|tiles\[\d+\]\.title|preview\.(components\[\d+\]\.title|headline\.(text|grey\[\d+\]|waiting\[\d+\]|unavailable\[\d+\]))',
     "a board in the chat: titles accepted from the model keep the mark in `marked` (title_model_written for the board's name) until a person edits them or saves the board; each query_text is code's own text of the spec the board saves and runs"),
    # a board a person saved from a draft (board_drafter, board_chat): the captions the model proposed were shown as the model's, and saving the board is the person's
    # acceptance of them (a board is theirs; nothing saves it but their own press), so the saved board shows them as its own
    ('http', r'(POST /api/workspace/dashboards(/(update|data))?|GET /api/workspace/dashboards(/\d+(/sources)?)?)',
     r'(dashboards\[\d+\]\.name|name|(spec\.)?components\[\d+\]\.title|sources\[\d+\]\.title|headline\.(text|grey\[\d+\]|waiting\[\d+\]|unavailable\[\d+\]))',
     "a saved board's name and captions: the person who saved a draft accepted what the model proposed by saving it, and a board is shown as its owner made it"),
    # ...and exactly these fields of it: the queries a saved board's tiles read, and the values in their conditions (accepted with the change that put them there)
    ('http', r'GET /api/workspace/dashboards/\d+/sources', r'sources\[\d+\]\.query_text',
     "the query each tile of a saved board reads, as code wrote it from what the person accepted in the chat before saving"),
    ('http', r'(POST /api/workspace/dashboards(/update)?|GET /api/workspace/dashboards/\d+)', r'spec\.components\[\d+\]\.(text|query\.filters\[\d+\]\.value(\[\d+\])?)',
     "a value in a saved board's tile condition (in the tile's query text, or in a filter): accepted with the change that put it there, then saved by the person (the save answers with the board as saved)"),
    ('http', r'POST /api/workspace/dashboards/data', r'components\[\d+\]\.result\.(text|answer\.(share\.equals|query\.where\[\d+\]\..+)|query\.filters\[\d+\]\.value(\[\d+\])?)',
     "the same value, in the saved board's tile as it is worked out when opened"),
]


# Known findings (tests only): a test marked with tests.known_leak names one, and while it runs a leak that matches is
# counted, not raised, so the rest of the test still checks what it checks. Each entry says which kind it is: a defect
# on main, or a gap against the D-1 rule that is deliberate today. Neither is an allowance; each wants fixing. None is
# open: D1 (a reason that is the model's reading), D2 (an action draft that quotes the model) and D3 (an empty lookup
# that quotes the model's key) are labelled (reason_from_model, quotes_model) on every surface the checks reach.
DEFECTS: dict[str, tuple[str, str, str, str]] = {}   # id: (exit, path, key, what it is), all three matched in full
TOLERATED: list[str] = []   # the defect ids of the test now running
TOLERATED_SEEN: list[str] = []


def enable(mode: str = '1') -> None:
    """Turn the check on after import (the tests do, whatever imported the product first). '1' raises; 'collect' lists."""
    global _MODE, ENABLED
    _MODE, ENABLED = mode, mode in ('1', 'collect')


class ModelTextLeak(AssertionError):
    """Model text reached an exit that has not said it may show it."""


_lock = threading.Lock()
_whole: dict[str, str] = {}    # a short noted sentence -> itself
_runs: dict[str, str] = {}     # a 12-character or 6-word run of a longer one -> the sentence
SEEN_ALLOWED: list[tuple[str, str, str]] = []   # (exit, where, key) of each hit an allowance or a label let through: the tests read it
LEAKS: list[str] = []   # every leak raised, so a test harness can fail a test whose leak a broad except swallowed

_CJK = re.compile(r'[㐀-鿿]')
_REFERENCE = re.compile(r'[A-Za-z0-9_㐀-鿿-]{1,12}(?:[.=:][A-Za-z0-9_㐀-鿿-]{1,12})+')   # order.status=已取消: a name code resolves (a "." with CJK is prose: _prose)
_SPLIT = re.compile(r'[。！？；!?;\n]+|\.(?=\s|$)')
CHARS, WORDS = 12, 6


def _flat(text: str) -> str:
    return ' '.join(text.split())


_PUNCTUATION = {c: None for c in range(0x10000) if unicodedata.category(chr(c)).startswith('P')}   # every punctuation mark of the basic plane, any script


def normal(text: str) -> str:
    """Text as the check and the re-upload match compare it: NFKC (full-width letters and digits are the plain ones), casefolded, punctuation taken out and
    runs of spaces read as one. Commas put between the model's words, capitals or a full-width copy do not hide a sentence. Sentences and prose are still
    told on the text as written (sentences, _prose); only the comparison is of normal text."""
    return ' '.join(unicodedata.normalize('NFKC', text).casefold().translate(_PUNCTUATION).split())


def _prose(piece: str) -> bool:
    """A sentence, not a label: a dotted name or a short code the model echoes or proposes is checked by the feature's own code. A piece joined by
    an ASCII "." with CJK in a segment of it is Chinese prose with a full stop and no space (按周分组不支持.请改为按月分组), not a dotted name."""
    if not piece or (_REFERENCE.fullmatch(piece) and not ('.' in piece and _CJK.search(piece))):
        return False
    return len(_CJK.findall(piece)) >= 6 or (len(piece) >= 20 and len(piece.split()) >= 4)


def _cjk(piece: str) -> bool:
    return len(_CJK.findall(piece)) >= 6


def _windows(text: str, cjk: bool):
    if cjk:
        for i in range(len(text) - CHARS + 1):
            yield text[i:i + CHARS]
    else:
        words = text.split(' ')
        for i in range(len(words) - WORDS + 1):
            yield ' '.join(words[i:i + WORDS])


def _strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for v in value.values():
            yield from _strings(v)
    elif isinstance(value, (list, tuple)):
        for v in value:
            yield from _strings(v)


# Reply fields that hold prose by their contract: a short sentence there is followed; elsewhere (name, field, as, id...)
# only a sentence long enough for a run is.
PROSE_KEYS = frozenset({'reasoning', 'reason', 'basis', 'summary', 'text', 'meaning', 'definition', 'description', 'explanation',
                        'note', 'said', 'why', 'question', 'questions', 'answer', 'ask', 'facts', 'data_gaps', 'gaps', 'open'})


def _keyed(value, key=None):
    """(the key a string sits under, the string); a string in a list sits under the list's key."""
    if isinstance(value, str):
        yield key, value
    elif isinstance(value, dict):
        for k, v in value.items():
            yield from _keyed(v, k)
    elif isinstance(value, (list, tuple)):
        for v in value:
            yield from _keyed(v, key)


def sentences(text: str) -> list[str]:
    return [p for p in (_flat(x) for x in _SPLIT.split(text)) if _prose(p)]


def noted_runs(text: str) -> tuple[list[str], list[str]]:
    """(the runs of `text` the check notes, the sentences too short for a run), both in normal text: a sentence's 6-word runs, or a CJK sentence's 12-character runs with at least 8 CJK
    characters (a CJK run is CJK prose, not code around it). The check notes a model's reply by these (note), and the carry of a model-written mark to a person's
    re-upload matches by them (workspace_store.carry_model_marks), so the two cannot drift apart."""
    runs, short = [], []
    for piece in sentences(text):
        flat = normal(piece)
        cjk = _cjk(flat)
        mine = [run for run in _windows(flat, cjk) if not cjk or len(_CJK.findall(run)) >= 8]
        runs.extend(mine) if mine else short.append(flat)
    return runs, short


def text_runs(text: str) -> set[str]:
    """Every window of `text` a noted run could equal: what the check looks for at an exit (_found), and what a re-uploaded cell is matched by."""
    flat = normal(text)
    return {*_windows(flat, True), *_windows(flat, False)}


def note(reply, *sent) -> None:
    """At the door: remember the sentences of a parsed reply, less what the model was sent (a run it was given is not the model's)."""
    given = normal('\n'.join(_strings(list(sent))))
    whole, found = {}, {}
    for key, text in _keyed(reply):
        for piece in sentences(text):
            mine, short = noted_runs(piece)
            if short:   # shorter than a run: found only whole, and only from a field that holds prose (a short name is the feature's to check)
                if key in PROSE_KEYS and short[0] not in given:
                    whole[short[0]] = piece   # normal text -> the sentence as the model wrote it
                continue
            found.update((run, piece) for run in mine if run not in given)
    with _lock:
        _whole.update(whole)
        _runs.update(found)


def owned(texts) -> None:
    """At the named action (POST /api/workspace/datasets/own): the cells a person said are their own words are theirs from then on, as if they had typed them."""
    with _lock:
        for text in (t for t in texts if isinstance(t, str)):
            _forget(text)


def typed(payload) -> None:
    """At an entry: words a person typed in a free-text field at the top of the request are theirs, even where the model wrote the same."""
    texts = [payload[k] for k in TYPED if isinstance(payload, dict) and isinstance(payload.get(k), str)]
    if not texts:
        return
    with _lock:
        for text in texts:
            _forget(text)


def _forget(text: str) -> None:
    """Under the lock: the noted sentences and runs `text` holds are a person's from now on."""
    flat = normal(text)
    for piece in [w for w in _whole if w in flat]:
        del _whole[piece]
    for run in text_runs(flat):
        _runs.pop(run, None)


def reset(to=None) -> None:
    with _lock:
        _whole.clear()
        _runs.clear()
        if to:
            _whole.update(to[0])
            _runs.update(to[1])


def noted() -> tuple:
    with _lock:
        return dict(_whole), dict(_runs)


def _found(text: str, whole: dict, runs: dict) -> str | None:
    """The noted sentence `text` holds, whole or by a run of it; None if none."""
    flat = normal(text)
    for piece, said in whole.items():
        if piece in flat:
            return said
    if runs:
        for run in text_runs(flat):
            if run in runs:
                return runs[run]
    return None


def _marked(table: dict) -> list[int]:
    """A table ({columns, rows: [[cell, ...], ...]}, or one object's {columns, row: [cell, ...]}) labels its cells by column: the positions of the columns that say model_written (a column dict with
    model_written true, or a column the table's own model_written list names). Nothing for any other dict."""
    columns, named = table.get('columns'), table.get('model_written')
    if not isinstance(columns, list) or not (isinstance(table.get('rows'), list) or isinstance(table.get('row'), list)):
        return []
    named = named if isinstance(named, list) else ()
    return [j for j, c in enumerate(columns) if (isinstance(c, dict) and (c.get('model_written') is True or c.get('name') in named)) or (isinstance(c, str) and c in named)]


def _hits(value, whole, runs, path: str = '', labels: tuple = ()):
    """(dotted key, sentence, labelled) for each string that holds a noted sentence. `labels`: (prefix, pattern) of the
    labelled dicts above, each clearing only the keys its pattern names below it."""
    if isinstance(value, str):
        found = _found(value, whole, runs)
        if found is not None:
            key = path or '.'
            yield key, found, any(key.startswith(prefix) and re.fullmatch(pattern, key[len(prefix):]) for prefix, pattern in labels)
    elif isinstance(value, dict):
        here = f'{path}.' if path else ''
        mine = labels + tuple((here, LABELS[k]) for k in LABELS if value.get(k) is True)
        cells = _marked(value)
        if cells:
            mine += ((here, rf'rows\[\d+\]\[({"|".join(map(str, cells))})\]|row\[({"|".join(map(str, cells))})\]'),)   # a table's rows, or one object's row
        for k, v in value.items():
            yield from _hits(v, whole, runs, f'{here}{k}', mine)
    elif isinstance(value, (list, tuple)):
        for i, v in enumerate(value):
            yield from _hits(v, whole, runs, f'{path}[{i}]', labels)


DRAFTED_HEADER = 'X-OntoPoc-Drafted-By-Model'   # a download of a dataset version the case drafter wrote carries its origin here (workspace_datasets.download_headers)
MODEL_WRITTEN_HEADER = 'X-OntoPoc-Model-Written-Columns'   # a download names the columns that hold what a model wrote here, URL-quoted JSON (download_headers)
_TAG = re.compile(r'<[^>]*>')
_XLSX = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
_CELL_PARTS = re.compile(r'xl/(sharedStrings\.xml|worksheets/sheet\d+\.xml)')   # an .xlsx's cells: read cell by cell where cells are told apart


def file_payload(content_type: str, body: bytes, headers: dict | None = None):
    """A downloaded file as the check reads it: a zip (an .xlsx is one) member by member, each member's name as its key and an XML tag read as a line break (a
    cell's text is not run into the tag before it); a CSV cell by cell ([row][column]); anything else as its text. A file whose headers carry DRAFTED_HEADER
    is read as {drafted_by_model: true, file: ...}: the file says it is the model's, and only its contents are cleared by that (LABELS). A CSV or a workbook whose
    headers carry MODEL_WRITTEN_HEADER is read as a table {columns: its first row, rows, model_written: the columns named}: only those columns' cells are cleared.
    A drafted set in a lab's template is read cell by cell (_template_cells): only the cells its provenance sheet says the drafter wrote, in a column its
    MODEL_WRITTEN_HEADER names, are cleared. A workbook read as a table, and a download with provenance (downloads: its provenance sheet), is read every
    sheet cell by cell: the first as the table, the others under sheets (nothing in them cleared), and the file's other parts under parts."""
    headers = headers or {}
    named = headers.get(MODEL_WRITTEN_HEADER)
    workbook = content_type == _XLSX and not headers.get(DRAFTED_HEADER) and (named or _with_provenance(body))
    if workbook or (named and not headers.get(DRAFTED_HEADER) and content_type.startswith('text/csv')):
        from urllib.parse import unquote
        out = {}
        if workbook:
            from openpyxl import load_workbook
            book = load_workbook(io.BytesIO(body), read_only=True)
            sheets = {ws.title: [['' if v is None else str(v) for v in row] for row in ws.iter_rows(values_only=True)] for ws in book.worksheets}
            table = next(iter(sheets.values()), [])
            with zipfile.ZipFile(io.BytesIO(body)) as z:
                parts = {n: _TAG.sub('\n', z.read(n).decode('utf-8', 'replace')) for n in z.namelist() if not _CELL_PARTS.fullmatch(n)}
            out = {'sheets': dict(list(sheets.items())[1:]), 'parts': parts}
        else:
            table = [list(row) for row in csv.reader(io.StringIO(body.decode('utf-8-sig', 'replace')))]
        return {'columns': table[0] if table else [], 'rows': table[1:], 'model_written': json.loads(unquote(named)) if named else [], **out}
    if content_type.startswith('application/zip') or content_type == _XLSX:
        with zipfile.ZipFile(io.BytesIO(body)) as z:
            read = {n: z.read(n).decode('utf-8', 'replace') for n in z.namelist()}
        read = {n: _TAG.sub('\n', t) if n.endswith('.xml') else t for n, t in read.items()}
    elif content_type.startswith('text/csv'):
        read = [list(row) for row in csv.reader(io.StringIO(body.decode('utf-8-sig', 'replace')))]
    else:
        read = body
    if not headers.get(DRAFTED_HEADER):
        return read
    return (content_type == _XLSX and _template_cells(body, read, named)) or {'drafted_by_model': True, 'file': read}


def _with_provenance(body: bytes) -> bool:
    """Whether a workbook is a download with provenance (downloads.PROVENANCE_SHEETS names its last sheet)."""
    from ontology_poc_generator.downloads import PROVENANCE_SHEETS   # tests only: the download's own sheet
    try:
        with zipfile.ZipFile(io.BytesIO(body)) as z:
            listed = z.read('xl/workbook.xml').decode('utf-8', 'replace')
    except (zipfile.BadZipFile, KeyError):
        return False
    return any(f'name="{name}"' in listed for name in PROVENANCE_SHEETS)


def _template_cells(body: bytes, read: dict, named: str | None) -> dict | None:
    """A drafted set exported into a lab's template (case_template: the workbook has its provenance sheet), cell by cell as 'sheet!A1': under drafter_cells
    the cells its provenance sheet says the drafter wrote in a column `named` (MODEL_WRITTEN_HEADER) lists (case_template.drafter_cells), cleared by the
    drafted label; under cells every other one (the lab's own, its headers, code's, the note and provenance sheets: ALLOWED names only those two); under parts
    every other part of the file, as file_payload reads it. None for any other workbook."""
    import openpyxl
    from urllib.parse import unquote
    from ontology_poc_generator import case_template   # tests only: the export's own sheet and labels
    book = openpyxl.load_workbook(io.BytesIO(body))
    if case_template.PROVENANCE_SHEET not in book.sheetnames:
        return None
    columns = json.loads(unquote(named)) if named else []
    drafter = case_template.drafter_cells(book, columns if isinstance(columns, list) else [])
    out = {'drafted_by_model': True, 'drafter_cells': {}, 'cells': {}, 'parts': {n: t for n, t in read.items() if not _CELL_PARTS.fullmatch(n)}}
    for ws in book.worksheets:
        for line in ws.iter_rows():
            for cell in line:
                if cell.value is not None:
                    out['drafter_cells' if (ws.title, cell.coordinate) in drafter else 'cells'][f'{ws.title}!{cell.coordinate}'] = str(cell.value)
    return out


def allowed(exit: str, where: str, key: str) -> bool:
    return any(e == exit and re.fullmatch(p, where) and re.fullmatch(k, key) for e, p, k, _ in ALLOWED)


def check(exit: str, where: str, payload) -> None:
    """At an exit: raise when a noted sentence is in `payload` on a key neither `ALLOWED` nor a label in it names."""
    with _lock:
        whole, runs = dict(_whole), dict(_runs)
    if not whole and not runs:
        return
    if isinstance(payload, (bytes, bytearray)):
        payload = payload.decode('utf-8', 'replace')
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except ValueError:
            pass
    for key, sentence, labelled in _hits(payload, whole, runs):
        if labelled or allowed(exit, where, key):
            SEEN_ALLOWED.append((exit, where, key))
            continue
        known = [d for d in TOLERATED if re.fullmatch(DEFECTS[d][0], exit) and re.fullmatch(DEFECTS[d][1], where) and re.fullmatch(DEFECTS[d][2], key)]
        if known:
            TOLERATED_SEEN.extend(known)
            continue
        message = f'model text at {exit} {where} key {key}: {sentence[:120]!r}'
        LEAKS.append(message)
        if _MODE == '1':
            raise ModelTextLeak(message)
