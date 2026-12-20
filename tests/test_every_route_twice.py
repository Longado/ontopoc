"""Check D-2, "run every route twice": non-interference on every read route.

What a person is served must not depend on anything they may not see. Each workspace state below is built from scratch through the real service with the same
steps in the same order; a variant only adds one thing kept from the readers: a row their row rule leaves out (and one that also fails the relation check), an
object type they may not open, a builders-only and a waiting document, a pipeline on data they may not see. Then every read route (every GET in access.ROUTES,
the read POSTs a read-only token may make, the two POSTs worked out on a copy) and every read MCP tool is called as each reader, with the same inputs, in both
states; the bodies are compared after normalising only VOLATILE (times) and TIME_ORDERED (one list ordered by a one-second time). What the fake model was sent
while a reader asked is compared the same way; one question sends document passages, and one the model declines, so the refusal is compared too.

Writes run twice too, in the trace states (TRACE_WORLDS, card row-rule-checkpoint 2.4): four variants built from the row-rule leak class (a customer whose
one order is hidden, a hidden order holding values no visible row holds, a hidden order holding again a key lena deleted, a hidden row repeating a key she
reads), each compared with a state that differs only in those rows, or with a base* where the same write flips the same team state through the real _flag
(DECLASSIFIED says what a limited reader may learn that way). There the same script (run_trace) runs as lena and as a token of hers: every POST a limited
reader may call (POST_CLASSES: RUN or TRACE), every MCP tool that writes, the refusals of the routes that refuse her, then ann runs the watches and lena's
schedule runs; her answers, notices and e-mails (vera's too), her token's log and what the fake model, the outside MCP server and the write-back receiver
received are compared. In every state one row early in the orders (GAP_KEY) is taken out in place once it is built, so row numbers have a gap.

Every differing JSON path counts. KNOWN_LEAKS (leaks on main, not fixed here) and ALLOWED (deliberate disclosures, Leader ruling) each set aside exact paths of
one route, per variant and per reader; the rest of that body is still compared. test_<variant>_<reader>_no_new_differences fails on any other path, and each
known leak has its own expected failure, test_<variant>_<reader>_<route>_leak_closed, that starts passing once its paths stop differing.

Which routes: every GET pattern and read POST in the role table must have a call (test_every_read_route_...), every POST pattern must be classed (POST_CLASSES),
every read MCP tool must have a call, and each GET dispatcher under a wildcard pattern has its branch count fixed (DISPATCH_ARMS) and every path word and query
key its branches name must appear in a call (test_every_dispatcher_branch_has_a_call).

Limits, so the check is not read for more than it is:
- Only reads by a person from whom something is kept. The admin-only routes and the early screen (/api/ontology/runs, jobs, ask, and the 16 MCP tools of the early
  screen: every read tool but health and the six READ_TOOLS) refuse every such person (role, or auth_http.limited_anywhere); they are called and compared, but only
  as refusals.
- A refusal by role is compared too: vera (a viewer) is refused every builder route; lena (a limited builder) covers those with real bodies.
- The POSTs that preview or try a draft definition (POST_CLASSES, DRAFT) are not among the reads: they are traced, as lena only, in the trace states; nor is
  the assistant run twice by every reader (no turn is made, so turns/<n> is a 404).
- The trace states are read in one language, and by lena alone (readers_of): vera is compared there on her notices and e-mails. Bob's and ann's answers are
  not compared; the e-mail goes to a closed port, so what is compared is the message queued, not its delivery.
- The dispatcher check reads the source: a branch written another way (a lookup table, a condition on none of parts/url.path/query/first/asked/area) is not
  counted; get_route's own literal paths are held by the role table instead.
- The case check (GET /api/workspace/case-check, and its change-reach) is for a builder no rule limits, so both readers are refused it in every state: its own fail-closed rule (a
  run resting on a rule item the reader cannot see is not shown) is not reached here; tests/test_case_check.py holds the refusal. So is the last drafted case set
  (GET /api/workspace/case-sets, case_drafter), the past sets, the draft's choices, the export into a lab template and the templates (case_template).
- One row rule, one type list, one pair of documents, one pipeline, one fixture; column access and attribute row rules are not varied (a carried figure under a
  column kept from the model: tests/test_ask_follow_ups.py). Documents are hidden only
  from the viewer (a builder reads every document)."""
import base64
import contextlib
import csv
import functools
import hashlib
import inspect
import io
import json
import re
import sqlite3
import time
import types
import unittest
import zipfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest import mock
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request, urlopen

from ontology_poc_generator import access, accounts, mcp_server, notice_email, ontology_server, rule_items, sources_http, use_layer
from ontology_poc_generator import agent_access, ask_steps, dashboards, workspace_questions
from ontology_poc_generator.ask_steps import STEPS_SYSTEM_PROMPT
from ontology_poc_generator.recognition import ModelCompletion
from tests import docx_fixture
from tests.test_access import GOOD, Client
from tests.test_two_person import SigningTestCase

SAMPLE = Path(__file__).resolve().parents[1] / 'docs' / 'pilot' / 'sample'
READERS = ('vera', 'lena')   # vera: a viewer; lena: a builder. A row rule on order limits both to customer C012's orders.
HIDDEN_ROW = {'order_id': 'O9999', 'customer_id': 'C015', 'order_date': '2026-06-30', 'amount': '999', 'status_code': '3'}   # another customer's order: outside the row rule
BROKEN_ROW = {**HIDDEN_ROW, 'customer_id': 'C999'}   # outside the row rule too, and its customer does not exist: it breaks the relation check
HIDDEN_ROWS = {'row': HIDDEN_ROW, 'row_broken': BROKEN_ROW}
MEANINGS = [{'value': v, 'label': l} for v, l in (('0', 'New'), ('1', 'Paid'), ('2', 'Shipped'), ('3', 'Delivered'), ('4', 'Cancelled'), ('5', 'Refunded'))]
COUNT = {'reasoning': 'test', 'query': {'start': 'order', 'where': [], 'via': [], 'group_by': None, 'share': None, 'measure': None}, 'definitions_used': []}
VISIBLE_DOC = ('order-handling.md', '# Order handling\n\nA paid order is shipped within five working days.\n\nA cancelled order is never shipped and is refunded in full.\n')
HIDDEN_DOCS = (('pricing-memo.md', '# Pricing memo\n\nThe list price of an order above 5000 is reviewed by a second builder.\n', True, True),   # builders only, confirmed
               ('draft-returns.md', '# Returns draft\n\nA delivered order may be returned within thirty days.\n', False, False))   # waiting for a second person
# W4: a Word file with a figure, builders only and confirmed: its figure is document material and is hidden with it (tests/docx_fixture.py, invented)
HIDDEN_FIGURE_DOC = 'figure-memo.docx'
SECRETS = 'secret_id,customer_id,margin\nS1,C012,0.31\nS2,C015,0.12\n'
PIPELINE = {'steps': [{'id': 's', 'type': 'input', 'dataset': 'secrets'}, {'id': 'out', 'type': 'output', 'from': 's', 'name': 'secret_copy', 'key': {'columns': ['secret_id']}}]}
# A value type (shared_definitions) that customer.customer_id uses, and in the type variant the hidden secret.customer_id too. On customer, not on order: a reader
# whom a row rule limits has the rule counts of a ruled type worked out in Python over every row (object_types._rules_readout), which the heavy-work probe refuses.
VALID_AMOUNT = {'english_name': 'ValidAmount', 'name': 'Valid amount', 'type': 'order', 'agg': 'sum', 'column': 'amount', 'view': 'Valid orders',
                'time': {'column': 'order_date', 'grains': ['month']}, 'by': [{'column': 'status_code'}, {'via': ['order_customer'], 'column': 'city'}]}
CUSTOMER_CODE = {'kind': 'value_type', 'english_name': 'CustomerCode', 'name': 'Customer code', 'base': 'text', 'rules': [{'check': 'not_empty'}]}
QUESTION = 'How many orders are there?'
FOLLOW_QUESTION = 'And of those, how many are there?'   # a follow-up (W5): asked in the reader's own thread and conversation, so an earlier turn and its figures are carried
# Its words are in the visible document and in both hidden ones, so passages are sent in every state and a hidden one would be sent on a leak.
DOC_QUESTION = 'Is a paid order shipped within five working days, is the list price of an order reviewed, and may a delivered order be returned within thirty days?'
# The fake model declines this one (no query), so the refusal, which names waiting documents to those who may read them, is compared too.
DECLINE_QUESTION = 'May a delivered order be returned within thirty days?'
# The fake model answers this one with a list of the orders (V3): its table is downloaded as CSV and .xlsx, every row the reader may read.
LIST_QUESTION = 'Which orders are there?'
# Rule items (rule_items): a small vocabulary over the order words, one confirmed item citing the visible document in every state, and in the doc variant one
# citing the builders-only document, which the viewer must not see a trace of.
ORDER_TERMS = 'term,kind,values,unit\nstatus,input,paid|cancelled|delivered,\nshipped,output,0|1,\nrefunded,output,0|1,\nlist_price,input,0..100000,\nreviewed,output,0|1,\n'
VISIBLE_RULE = ('A paid order is shipped within five working days', {'kind': 'state', 'when': {'all': [{'form': 'value', 'term': 'status', 'equals': 'paid'}]},
                                                                      'then': [{'form': 'set', 'term': 'shipped', 'to': '1'}]})
HIDDEN_RULE = ('The list price of an order above 5000 is reviewed by a second builder', {'kind': 'state', 'when': {'all': [{'form': 'threshold', 'term': 'list_price', 'op': 'gt', 'value': 5000}]},
                                                                                         'then': [{'form': 'set', 'term': 'reviewed', 'to': '1'}]})
VISIBLE_PIPELINE = {'steps': [{'id': 'c', 'type': 'input', 'dataset': 'customers'}, {'id': 'out', 'type': 'output', 'from': 'c', 'name': 'customer_copy', 'key': {'columns': ['customer_id']}}]}
DERIVED = ({'type': 'order', 'english_name': 'gross', 'name': 'Gross', 'kind': 'function', 'expression': 'amount * 1.13'},
           {'type': 'customer', 'english_name': 'order_count', 'name': 'Order count', 'kind': 'statistic', 'path': ['order_customer'], 'measure': {'column': None}, 'fn': 'count', 'conditions': []})
PROFILE = {'english_name': 'desk', 'name': 'Order desk', 'instructions': 'Keep the reasoning short. Name amounts in EUR.',
           'scope': {'types': ['order', 'customer'], 'relations': ['order_customer'], 'views': ['Valid orders'], 'measures': ['order:gross', 'customer:order_count']},
           'style': {'language': 'en', 'brevity': 'short', 'units': 'EUR'}, 'skills': ['documents'], 'functions': ['valid_amounts']}
# A published function over the order type and its view (published_functions), granted by that profile: a call reads the rows the caller may read.
FUNCTION = {'english_name': 'valid_amounts', 'name': 'Valid order amounts', 'inputs': [{'name': 'orders', 'type': 'order'}, {'name': 'valid', 'view': 'Valid orders'}],
            'code': ("def process(tables):\n"
                     "    valid = {r['order_id'] for r in tables['valid']}\n"
                     "    rows = sorted(tables['orders'], key=lambda r: r['order_id'])\n"
                     "    return [{'order_id': r['order_id'], 'customer_id': r['customer_id'], 'amount': r.get('amount'), 'valid': r['order_id'] in valid} for r in rows]\n"),
            'columns': [{'name': 'order_id', 'type': 'text'}, {'name': 'customer_id', 'type': 'text'}, {'name': 'amount', 'type': 'text'}, {'name': 'valid', 'type': 'boolean'}]}
# A skill folder imported onto that profile before it is confirmed (skill_import): its text is in the prompt of every ask through the profile or its link.
SKILL_FILES = [{'path': 'order-desk/SKILL.md', 'content_base64': base64.b64encode(b'---\nname: order-desk\ndescription: How the desk words answers.\n---\n\nName the customer first.\n').decode()}]
# Pins of a live skill pack (agent_access.live_files) as another person's pack would carry them: the order type, and the type kept from the readers in the type
# variant (absent in the base state). The check must answer both states alike: a pin the reader cannot see is counted, never named.
FOREIGN_PINS = {'definitions': [{'id': 'objtype:order', 'kind': 'type', 'name': 'Order', 'version': 1, 'data_versions': {'orders': 1}},
                                {'id': 'objtype:secret', 'kind': 'type', 'name': 'Secret', 'version': 1, 'data_versions': {'secrets': 1}}]}
LIVE_PACK = '/api/workspace/agent/skill?mode=live'

# Normalised before comparing, each for its reason. Nothing else is.
VOLATILE = [
    (re.compile(r'\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(\.\d+)?(\+00:00|Z)?'), '<time>', 'a wall-clock time: the two states are built some seconds apart'),
    (re.compile(r'"staged": "[0-9a-f]{32}"'), '"staged": "<id>"', 'a staged file\'s id: random each time a file is staged'),
    (re.compile(r'"next_page_token": "[A-Za-z0-9+/=]+"'), '"next_page_token": "<sealed>"',
     'an /api/v1 page token: sealed with a fresh nonce under the key of each state\'s own data folder, so its bytes differ every time; its length is fixed (padded)'),
]

# The day the whole run is pinned to. Two states are built minutes apart, and a full run can span midnight: agent_access writes today's date into a skill pack ('导出于
# YYYY-MM-DD', 'exported'), so the two answers to GET /api/workspace/agent/skill would then differ for no reason of access. Pinning the date at its source (not
# normalising the text) leaves every other byte compared. Every place the product reads the calendar day and a route in CALLS can show it:
#   agent_access.date.today   GET /api/workspace/agent/skill and ?mode=live (the pack's 导出于 line, 'exported'), POST /api/workspace/agent/skill/live
#   dashboards.date.today     whether a board's expires_at has passed (a day change could turn a board expired between the two states)
#   workspace_questions._today  what `today` in a query stands for
# Full timestamps (YYYY-MM-DDTHH:MM:SS) elsewhere are normalised by VOLATILE; no other route in CALLS carries a bare calendar day read from the clock.
PINNED_DAY = date(2026, 6, 30)


class _PinnedDate(date):
    @classmethod
    def today(cls):
        return PINNED_DAY


@contextlib.contextmanager
def pinned_day():
    with (mock.patch.object(agent_access, 'date', _PinnedDate), mock.patch.object(dashboards, 'date', _PinnedDate),
          mock.patch.object(workspace_questions, '_today', lambda: (PINNED_DAY.isoformat(), 'UTC+00:00'))):
        yield


# Each variant: the state it is compared with, and the readers it keeps something from (a builder reads every document, so the documents are kept only from vera).
VARIANTS = {'row': ('base', READERS), 'row_broken': ('base', READERS), 'type': ('base', READERS), 'doc': ('base', ('vera',)), 'pipeline': ('type', READERS),
            # the leak class (card row-rule-checkpoint 2.4): compared with the trace state, or with base* (a flip of team state, declassified)
            'owner_alone': ('trace', READERS), 'value_alone': ('trace', READERS), 'regained': ('regained*', READERS), 'key_repeat': ('trace*', READERS)}
HIDDEN_KIND = {'row': 'a row outside the reader\'s row rule', 'row_broken': 'a row outside the reader\'s row rule whose customer does not exist (it fails the relation check)', 'type': 'an object type (and its dataset) the reader may not open',
               'doc': 'a builders-only document, a document waiting for confirmation and a builders-only Word file with a figure', 'pipeline': 'a pipeline reading a dataset the reader may not see',
               'owner_alone': 'the one order of a customer that has none the reader may read', 'value_alone': 'an order holding a key, an amount and a status code no row the reader reads holds, and a vocabulary term only a hidden row holds',
               'regained': 'an order holding again the key of one the reader deleted', 'key_repeat': 'a hidden row repeating the key of one the reader reads, which sends the order type to needs another look'}


def doc_id(name: str) -> str:
    return 'document:' + hashlib.sha256(name.encode()).hexdigest()[:16]   # document_answers._id_for: the id follows the name


def hidden_rule_id() -> str:
    """The id the rule item on the builders-only document gets (rule_items: the clause's anchor and the suffix), so its own address is called in every state."""
    text = HIDDEN_DOCS[0][1].split('\n\n')[1].strip()
    return rule_items.item_id(doc_id(HIDDEN_DOCS[0][0]), rule_items.clause_of(text, HIDDEN_RULE[0])[0], 'a')


# Every read route, called once per reader per state, in this order. {q}, {board} and {doc} are filled from what the reader was served earlier in the same run.
# (method, path, payload)
CALLS = [
    ('GET', '/api/ontology/health', None),
    ('GET', '/api/auth/me', None),
    ('GET', '/api/workspace/readiness', None),
    ('GET', '/api/workspace/datasets', None),
    ('GET', '/api/workspace/datasets/orders', None),
    ('GET', '/api/workspace/datasets/orders?version=1', None),
    ('GET', '/api/workspace/datasets/orders?format=csv', None),
    ('GET', '/api/workspace/datasets/orders?format=xlsx', None),
    ('GET', '/api/workspace/datasets/customers', None),
    ('GET', '/api/workspace/datasets/customers?page=2', None),
    ('GET', '/api/workspace/datasets/secrets', None),
    ('GET', '/api/workspace/types', None),
    ('GET', '/api/workspace/types/order', None),
    ('GET', '/api/workspace/types/order/objects', None),
    ('GET', '/api/workspace/types/order/objects?page=2', None),
    ('GET', '/api/workspace/types/order/log', None),
    ('GET', '/api/workspace/types/order/uses', None),
    ('GET', '/api/workspace/types/order/views', None),
    ('GET', '/api/workspace/types/order/derived', None),
    ('GET', '/api/workspace/types/customer', None),
    ('GET', '/api/workspace/types/customer/objects', None),
    ('GET', '/api/workspace/types/customer/derived', None),
    ('GET', '/api/workspace/types/customer/derived/order_count/log', None),
    ('GET', '/api/workspace/types/order/derived/gross/log', None),
    ('GET', '/api/workspace/types/secret', None),
    ('GET', '/api/workspace/types/secret/objects', None),
    ('GET', '/api/workspace/types/order/download', None),   # a type's rows as .xlsx with its provenance sheet: the reader's rows and columns only (downloads)
    ('GET', '/api/workspace/types/secret/download', None),
    ('GET', '/api/workspace/relations', None),
    ('GET', '/api/workspace/relations/order_customer', None),
    ('GET', '/api/workspace/relations/order_customer/log', None),
    ('GET', '/api/workspace/graph/relations', None),
    ('GET', '/api/workspace/graph/relations?group=1', None),   # the map filtered by a group (type_groups): its types and their neighbours, as the reader may see them
    ('GET', '/api/workspace/type-groups', None),   # the groups: in the type variant the hidden type is in Sales too, and must leave no trace
    ('GET', '/api/workspace/graph/lineage', None),
    ('GET', '/api/workspace/tasks', None),
    ('GET', '/api/workspace/relation-form', None),
    ('GET', '/api/workspace/queue', None),
    ('GET', '/api/workspace/queue?count=1', None),
    ('GET', '/api/workspace/queue/group?dataset=orders&version=1', None),
    ('GET', '/api/workspace/actions?type=order', None),
    ('GET', '/api/workspace/actions/nothing', None),
    ('GET', '/api/workspace/actions/expedite', None),
    ('GET', '/api/workspace/actions?type=customer', None),
    ('GET', '/api/workspace/writeback?action=expedite', None),   # an action's write-back settings and the sends the reader may read
    ('GET', '/api/workspace/writeback?action=nothing', None),
    ('GET', '/api/workspace/pipelines', None),
    ('GET', '/api/workspace/pipelines/options', None),
    ('GET', '/api/workspace/pipelines/customer_copy', None),
    ('GET', '/api/workspace/pipelines/customer_copy/versions', None),
    ('GET', '/api/workspace/pipelines/customer_copy/runs', None),
    ('GET', '/api/workspace/pipelines/customer_copy/runs/1', None),
    ('GET', '/api/workspace/pipelines/customer_copy/versions?from=1&to=1', None),
    ('GET', '/api/workspace/pipelines/customer_copy/log', None),
    ('GET', '/api/workspace/pipelines/secret_copy', None),
    ('GET', '/api/workspace/pipelines/secret_copy/versions', None),
    ('GET', '/api/workspace/pipelines/secret_copy/runs', None),
    ('GET', '/api/workspace/pipelines/secret_copy/log', None),
    ('GET', '/api/workspace/sources', None),
    ('GET', '/api/workspace/schedules', None),
    ('GET', '/api/workspace/schedules/1/runs', None),
    ('GET', '/api/workspace/sources/nothing', None),
    ('GET', '/api/workspace/sources/nothing/tables', None),
    ('GET', '/api/workspace/sources/nothing/runs', None),
    ('GET', '/api/workspace/documents', None),
    ('GET', '/api/workspace/documents/{doc}', None),
    ('GET', '/api/workspace/documents/' + quote(doc_id(HIDDEN_DOCS[0][0]), safe=''), None),
    ('GET', '/api/workspace/documents/' + quote(doc_id(HIDDEN_DOCS[1][0]), safe=''), None),
    ('GET', '/api/workspace/documents/{doc}/figures/fig-1', None),   # the visible document has no figure: the same 404 in every state
    ('GET', '/api/workspace/documents/' + quote(doc_id(HIDDEN_FIGURE_DOC), safe=''), None),
    ('GET', '/api/workspace/documents/' + quote(doc_id(HIDDEN_FIGURE_DOC), safe='') + '/figures/fig-1', None),
    ('GET', '/api/workspace/rule-items', None),
    ('GET', '/api/workspace/rule-items?document={doc}', None),
    ('GET', '/api/workspace/rule-items?document=' + quote(doc_id(HIDDEN_DOCS[0][0]), safe=''), None),
    ('GET', '/api/workspace/rule-items/vocabularies', None),
    ('GET', '/api/workspace/rule-items/{rule}', None),
    ('GET', '/api/workspace/rule-items/' + quote(hidden_rule_id(), safe=''), None),
    ('GET', '/api/workspace/change-walk?document={doc}', None),
    ('GET', '/api/workspace/change-walk?document=' + quote(doc_id(HIDDEN_DOCS[0][0]), safe=''), None),
    ('GET', '/api/workspace/change-walk?document=' + quote(doc_id(HIDDEN_DOCS[1][0]), safe=''), None),
    ('GET', '/api/workspace/change-walk/history?document={doc}', None),
    ('GET', '/api/workspace/change-walk/history?document=' + quote(doc_id(HIDDEN_DOCS[0][0]), safe=''), None),
    ('GET', '/api/workspace/case-check', None),   # case_check: for a builder no rule limits, so both readers are refused it (a limit, see the docstring)
    ('GET', '/api/workspace/case-check?document={doc}', None),
    ('GET', '/api/workspace/case-check/change-reach?document={doc}&cases=orders', None),   # case_reach: for a builder no rule limits, as the case check
    ('GET', '/api/workspace/case-sets', None),   # case_drafter: the last drafted case set, for a builder no rule limits, as the case check
    ('GET', '/api/workspace/case-sets?document={doc}', None),
    ('GET', '/api/workspace/case-sets?id=1', None),   # a past set reopened (case_drafter), as the last one
    ('GET', '/api/workspace/case-sets/history', None),   # the past sets, counts and names only, as the case check
    ('GET', '/api/workspace/case-sets/choices?document={doc}', None),   # the clauses, vocabularies and state maps a draft may pick, as the case check
    ('GET', '/api/workspace/case-sets/export?set=1&template=x', None),   # a drafted set in a lab's template (case_template), as the case check
    ('GET', '/api/workspace/case-templates', None),   # the lab templates and their column mappings (case_template), as the case check
    ('GET', '/api/workspace/questions-queue', None),   # question_queue: only on documents the reader may read and rule items they may see
    ('GET', '/api/workspace/questions-queue?document={doc}', None),
    ('GET', '/api/workspace/questions-queue?document=' + quote(doc_id(HIDDEN_DOCS[0][0]), safe=''), None),
    ('GET', '/api/workspace/questions-queue?document=' + quote(doc_id(HIDDEN_DOCS[1][0]), safe=''), None),
    ('POST', '/api/workspace/ask', {'question': QUESTION}),
    ('POST', '/api/workspace/ask', {'question': DOC_QUESTION}),
    ('POST', '/api/workspace/ask', {'question': DECLINE_QUESTION}),
    ('POST', '/api/workspace/ask', {'question': QUESTION, 'profile': 'desk'}),   # through a confirmed agent profile (agent_profiles): its scope, cut to the reader's
    ('GET', '/api/workspace/profiles', None),
    ('GET', '/api/workspace/profiles/desk', None),
    ('GET', '/api/workspace/functions', None),   # published functions: what each reader may call, and a call over the rows they may read (published_functions)
    ('GET', '/api/workspace/functions/valid_amounts', None),
    ('POST', '/api/workspace/functions/call', {'function': 'valid_amounts'}),
    ('POST', '/api/workspace/functions/call', {'function': 'valid_amounts', 'profile': 'desk'}),
    ('GET', '/api/workspace/functions/runs/{run}', None),
    ('POST', '/api/workspace/functions/rerun', {'record': '{run}'}),
    ('GET', '/api/workspace/skills', None),   # the skill library: what each reader may use, and the runs they asked (skill_library)
    ('GET', '/api/workspace/skills/desk-tone', None),
    ('GET', '/api/workspace/skills/~desk-tone', None),
    ('GET', '/api/workspace/skills/runs', None),
    ('GET', '/api/workspace/memory', None),   # memory items: the ones a reader may read, with their own switch and the counts (memory_items)
    ('GET', '/api/workspace/memory/1', None),
    ('GET', '/api/workspace/memory/2', None),
    ('GET', '/api/workspace/memory/3', None),   # the held one
    ('GET', '/api/workspace/memory/999', None),
    ('GET', '/api/workspace/profiles/nothing', None),
    ('GET', '/api/workspace/shared', None),   # value types and shared properties (shared_definitions): a type kept from the reader is not named, nor its counts
    ('GET', '/api/workspace/shared/valuetype:CustomerCode', None),
    ('GET', '/api/workspace/shared/valuetype:Nothing', None),
    ('POST', '/api/workspace/shared/reach', {'id': 'valuetype:CustomerCode', 'rules': []}),
    ('GET', '/api/workspace/measures', None),   # confirmed measures (measures): the confirmation's whole-data value only to a reader no rule limits
    ('GET', '/api/workspace/measures/measure:ValidAmount', None),
    ('GET', '/api/workspace/measures/measure:Nothing', None),
    ('POST', '/api/workspace/query', {'text': 'SELECT c.city, measure(ValidAmount) FROM (o:order)-[:order_customer]->(c:customer) GROUP BY c.city'}),   # the one door: over the reader's rows
    ('GET', '/api/workspace/agent-requests', None),   # agent_requests: the log of agents' action requests, values of rows and columns kept from the reader left out
    ('GET', '/api/workspace/agent-requests/1', None),
    ('GET', '/api/workspace/agent-requests/999', None),
    # /api/v1 (api_v1): the same reads through the versioned layer, with their standing, versions and sealed page tokens. 14 calls a language: under the burst of 20
    ('GET', '/api/v1/ontology', None),
    ('GET', '/api/v1/types/order', None),
    ('GET', '/api/v1/types/secret', None),
    ('POST', '/api/v1/objects/load', {'object_set': {'object_type': 'order'}, 'page_size': 4}),
    ('POST', '/api/v1/objects/load', {'object_set': {'object_type': 'order'}, 'page_size': 4, 'page_token': '{cursor}'}),   # the next page of the one before
    ('POST', '/api/v1/objects/load', {'object_set': {'object_type': 'customer', 'linked': {'link': 'order_customer', 'object_set': {'object_type': 'order', 'view': 'Valid orders'}}}}),
    ('POST', '/api/v1/objects/load', {'object_set': {'object_type': 'secret'}}),
    ('POST', '/api/v1/objects/aggregate', {'object_set': {'object_type': 'order'}, 'fn': 'sum', 'measure': 'amount', 'group_by': 'status_code'}),
    ('POST', '/api/v1/objects/aggregate', {'object_set': {'object_type': 'customer'}, 'fn': 'count', 'group_by': 'customer_id'}),
    ('POST', '/api/v1/functions/call', {'function': 'valid_amounts', 'profile': 'desk'}),
    ('GET', '/api/v1/functions/runs/{run}', None),
    ('GET', '/api/v1/actions/requests', None),
    ('GET', '/api/v1/actions/requests/1', None),
    ('GET', '/api/v1/openapi.json', None),
    ('GET', '/api/workspace/mcp-servers', None),   # outside MCP servers (outside_mcp): their tools for a builder, the connection details for an admin only
    ('GET', '/api/workspace/mcp-servers/nothing', None),
    ('GET', '/api/workspace/outside-calls', None),   # the log of outside tool calls: a viewer's own, every line for a builder (inputs only to one no rule limits)
    ('GET', '/api/workspace/audit', None),   # the workspace log (audit_log): a viewer's own lines, a builder's the elements they may open and their own, each as its element page reads it
    ('GET', '/api/workspace/audit?element=objtype:order', None),
    ('GET', '/api/workspace/audit?element=objtype:secret', None),   # the type the type variant keeps from the readers: answered as one that is not there
    ('GET', '/api/workspace/audit?kind=confirmed&from=2000-01-01&to=2100-01-01', None),
    ('GET', '/api/workspace/audit?who=1&token=1', None),
    ('GET', '/api/workspace/audit/export', None),   # the same lines as CSV
    ('GET', '/api/workspace/audit/verify', None),   # the chain check: an admin's, refused to both readers
    ('GET', '/api/workspace/model', None),   # the Model page: an admin's, refused to both readers
    ('GET', '/api/workspace/model/calls?format=json', None),   # the record of model calls as a download (model_export): an admin's, refused to both readers
    ('GET', '/api/workspace/profile-links', None),   # agent links (profile_links): the ones shared with the reader, and for a builder every link with its readers and uses
    ('POST', '/api/workspace/ask', {'question': QUESTION, 'link': '{link}'}),   # through the link the profile was published with, to both readers: their own ask through it
    ('GET', '/api/workspace/ask', None),
    ('GET', '/api/workspace/ask/tally', None),
    ('GET', '/api/workspace/ask/tasks/1', None),   # a question run in the background (ask_tasks): its asker's, or an admin's; no task 1 here: the same answer to both readers
    ('GET', '/api/workspace/ask/{q}', None),
    ('GET', '/api/workspace/ask/{q}?page=1', None),
    ('POST', '/api/workspace/ask', {'question': QUESTION, 'thread': 'new'}),   # a shared thread of the reader's own (ask_threads)
    ('POST', '/api/workspace/ask', {'question': QUESTION, 'thread': 1}),   # vera's thread continued: its earlier turns carried under the reader's access
    ('POST', '/api/workspace/ask', {'question': FOLLOW_QUESTION, 'thread': '{t}'}),   # the reader's own thread continued, nothing changed since: its turn and figures carried (W5)
    ('POST', '/api/workspace/ask', {'question': QUESTION, 'writes': 'steps', 'conversation': 'd2'}),   # an ask in steps in a conversation of the reader's own
    ('POST', '/api/workspace/ask', {'question': FOLLOW_QUESTION, 'writes': 'steps', 'conversation': 'd2'}),   # its follow-up: the turn before, with its figures, carried (W5)
    ('GET', '/api/workspace/ask/threads', None),
    ('GET', '/api/workspace/ask/threads/1', None),   # vera's thread: her turn (asked before the row rule) re-checked for her and worked out again for lena, never the stored count
    ('GET', '/api/workspace/ask/threads/{t}', None),
    ('GET', '/api/workspace/checked/question/{q}', None),
    ('POST', '/api/workspace/ask', {'question': LIST_QUESTION}),   # a list of the orders the reader may read, kept with its id (V3)
    ('GET', '/api/workspace/ask/{q}/download?format=csv', None),   # its table, every row: a GET that writes nothing (downloads)
    ('GET', '/api/workspace/ask/{q}/download?format=xlsx', None),   # ...and as .xlsx with its provenance sheet
    ('POST', '/api/workspace/query', {'text': 'SELECT count(o) FROM (o:order)'}),
    ('POST', '/api/workspace/query', {'text': 'SELECT LIST o FROM (o:order)'}),
    ('POST', '/api/workspace/query', {'text': 'SELECT c.customer_id, count(o) FROM (o:order)-[:order_customer]->(c:customer) GROUP BY c.customer_id'}),
    ('POST', '/api/workspace/query/text', {'query': COUNT['query']}),
    ('GET', '/api/workspace/explore/order', None),
    ('GET', '/api/workspace/explore/order/object/1', None),
    ('GET', '/api/workspace/explore/customer', None),
    ('GET', '/api/workspace/explore/secret', None),
    ('POST', '/api/workspace/explore/table', {'query': {'type': 'order'}}),
    ('POST', '/api/workspace/explore/table', {'query': {'type': 'customer'}}),
    ('POST', '/api/workspace/explore/chart', {'query': {'type': 'order'}, 'chart': {'kind': 'bar', 'group': 'status_code', 'measure': 'amount', 'fn': 'sum'}}),
    ('POST', '/api/workspace/explore/chart', {'query': {'type': 'customer'}, 'chart': {'kind': 'number'}}),
    ('GET', '/api/workspace/dashboards', None),
    ('GET', '/api/workspace/dashboards/{board}', None),
    ('GET', '/api/workspace/dashboards/{board}/sources', None),
    ('POST', '/api/workspace/dashboards/data', {'id': '{board}'}),
    ('POST', '/api/workspace/dashboards/preview', {'name': 'Preview', 'spec': {'components': [{'id': 'n', 'title': 'Orders', 'query': {'type': 'order'}, 'chart': {'kind': 'number'}}], 'filters': []}}),
    ('GET', '/api/workspace/pages', None),   # low-code pages (app_pages): each part worked out for whoever opens it, over what they may read
    ('GET', '/api/workspace/pages/parts', None),
    ('GET', '/api/workspace/pages/{page}', None),
    ('GET', '/api/workspace/agent', None),
    ('GET', '/api/workspace/agent/skill', None),
    ('GET', LIVE_PACK, None),   # the live skill pack: pins only (agent_access.live_files); a reader's own pins fill {pins} below
    ('POST', '/api/workspace/agent/skill/live', {'pins': '{pins}'}),   # the reader's own pack checked, as an agent holding it would
    ('POST', '/api/workspace/agent/skill/live', {'pins': FOREIGN_PINS}),
    ('GET', '/api/workspace/agent/definitions', None),
    ('GET', '/api/workspace/agent/unconfirmed', None),
    ('GET', '/api/workspace/agent/standing', None),
    ('GET', '/api/workspace/agent/standing?id=objtype:order', None),
    ('GET', '/api/workspace/agent/standing?id=objtype:secret', None),
    ('GET', '/api/workspace/agent/standing?id={rule}', None),   # a rule item's standing carries its level (rule_levels)
    ('GET', '/api/workspace/agent/standing?id=' + quote(hidden_rule_id(), safe=''), None),
    ('GET', '/api/workspace/agent/standing?format=csv', None),
    ('GET', '/api/workspace/agent/schema', None),
    ('GET', '/api/workspace/agent/schema?file=ontology', None),
    ('GET', '/api/workspace/agent/schema?file=shapes', None),
    ('GET', '/api/workspace/agent/derived', None),
    ('POST', '/api/workspace/agent/derived', {'type': 'order', 'name': 'nothing'}),
    ('POST', '/api/workspace/agent/derived', {'type': 'order', 'name': 'gross'}),
    ('POST', '/api/workspace/agent/derived', {'type': 'customer', 'name': 'order_count'}),
    ('POST', '/api/workspace/agent/derived', {'type': 'customer', 'name': 'order_count', 'key': {'customer_id': 'C015'}}),
    ('POST', '/api/workspace/explore/chart', {'query': {'type': 'customer'}, 'chart': {'kind': 'number', 'measure': 'derived:order_count', 'fn': 'sum'}}),
    ('POST', '/api/workspace/query', {'text': 'SELECT sum(c.`Order count`) FROM (c:customer)'}),
    ('GET', '/api/workspace/receipt', None),
    ('GET', '/api/workspace/receipt?element=objtype:order', None),
    ('POST', '/api/workspace/receipt', {'elements': ['objtype:order']}),
    ('POST', '/api/workspace/receipt', {'elements': ['objtype:order', 'objtype:customer', 'derived:customer:order_count', 'relation:order_customer']}),
    ('POST', '/api/workspace/impact', {'element': 'objtype:order', 'version': 1}),
    ('GET', '/api/workspace/needed', None),
    ('GET', '/api/workspace/notices', None),
    ('GET', '/api/workspace/watches', None),   # watches: a reader's own last number, over the rows they may read
    ('GET', '/api/workspace/watches/1', None),
    ('GET', '/api/workspace/watches/999', None),
    ('GET', '/api/workspace/ask-schedules', None),   # scheduled questions: the ones of what a reader may read, with the counts of those shown (ask_schedules)
    ('GET', '/api/workspace/ask-schedules/1', None),
    ('GET', '/api/workspace/ask-schedules/999', None),
    ('GET', '/api/workspace/report-templates', None),   # report templates: the ones a reader may open (report_templates)
    ('GET', '/api/workspace/report-templates/1', None),
    ('GET', '/api/workspace/report-templates/999', None),
    ('GET', '/api/workspace/assistant/turns', None),
    ('GET', '/api/workspace/assistant/turns/1', None),
    ('GET', '/api/workspace/permissions', None),
    ('GET', '/api/users', None),
    ('GET', '/api/users/roles', None),   # custom roles: an admin's, so refused to both readers
    ('GET', '/api/users/tokens', None),
    ('GET', '/api/workspace/editors?kind=type&id=order', None),   # who may edit a type: a hidden one answers as one that is not there
    ('GET', '/api/workspace/editors?kind=board&id=1', None),
    ('GET', '/api/settings', None),
    ('GET', '/api/auth/tokens', None),
    ('GET', '/api/ontology/runs', None),
    ('GET', '/api/ontology/runs/nothing.json', None),
    ('GET', '/api/ontology/jobs/nothing', None),
    ('GET', '/api/ontology/library', None),
    ('GET', '/api/ontology/library/cosmic-coffee', None),
]
LANGUAGES = ({}, {'Accept-Language': 'en'})   # every call in both languages: a sentence may name what a number does not

# The POSTs that read: the ones a read-only token may make, and the two worked out on a copy of the workspace that is thrown away.
READ_POSTS = (*access.READ_TOKEN_POSTS, '/api/workspace/receipt', '/api/workspace/impact', '/api/workspace/shared/reach')
EXEMPT_ROUTES = {}   # (method, pattern) -> why it is not run twice. None so far.

# Every POST pattern in the role table, classed: RUN (its read members are in READ_POSTS and run twice), TRACE (a person a row rule limits, or her token, may
# call it: the write trace calls every path it names as lena or her token in every trace state, and compares what she is told), or, for a route that refuses
# every limited reader (an admin's, the early screen's, one for a builder no rule limits: REFUSES_LIMITED), why; that refusal is called as lena and as her
# token in every trace state too. A POST route added to the table without a line here fails test_every_post_route_is_classed, so a new route cannot go
# unnoticed, and one a limited reader may call cannot keep a reason.
RUN_TWICE = 'run twice'
TRACE = 'traced'
WRITES = 'writes: changes what is stored (data, definitions, confirmations, records, accounts or settings)'
SESSION = 'signs in or out, or changes one\'s own password or tokens: no workspace content'
EARLY = 'early screen, for an unlimited builder only: refused to every reader from whom anything is kept, so it cannot differ (see the GET runs calls)'
DRAFT = 'also a builder\'s preview or trial of a definition still being written (its input is the draft): traced, not among the reads'

POST_CLASSES = {
    '/api/auth/login': TRACE + '; ' + SESSION, '/api/auth/demo': TRACE + '; ' + SESSION, '/api/auth/setup': TRACE + '; ' + SESSION + ' (the first admin, made with the setup code before any account exists; once one does, it answers 404 to everyone)', '/api/auth/(logout|password)': TRACE + '; ' + SESSION, '/api/auth/tokens(/revoke)?': TRACE + '; ' + SESSION,
    '/api/workspace/explore/(table|chart)': RUN_TWICE, '/api/workspace/dashboards/data': RUN_TWICE, '/api/workspace/agent/derived': RUN_TWICE, '/api/workspace/ask': RUN_TWICE,
    '/api/workspace/ask/threads/delete': TRACE + '; ' + WRITES + ' (a shared thread and its kept answers, deleted by the person who started it or an admin: ask_threads)',
    '/api/workspace/query(/text)?': RUN_TWICE, '/api/workspace/impact': RUN_TWICE, '/api/workspace/receipt': RUN_TWICE, '/api/workspace/agent/skill/live': RUN_TWICE,
    '/api/workspace/dashboards(/(update|delete|preview))?': RUN_TWICE + ' (preview); the others: ' + TRACE + '; ' + WRITES,
    '/api/workspace/pages(/(update|delete|submit))?': TRACE + '; ' + WRITES + ' (a page made, changed or deleted; submit makes a pending action record through the action\'s own path)',
    '/api/workspace/dashboards/draft': TRACE + '; ' + 'a board drafted from one sentence: asks the model at most 3 times, started by a person at the page, and saves nothing (board_drafter): ' + DRAFT,
    '/api/workspace/dashboards/chat/(start|propose|apply)': TRACE + '; ' + 'a board made from the chat: start takes her own answer\'s query, propose asks the model once, apply checks one accepted change; each worked out on what she may read, started by a person at the page, and nothing is saved (board_chat): ' + DRAFT,
    '/api/ontology/ask': EARLY,
    '/api/workspace/documents/(upload|confirm|send-back|remove)': TRACE + '; ' + WRITES,
    '/api/workspace/rule-items(/(confirm|choose))?': TRACE + '; ' + WRITES,
    '/api/workspace/rule-items/draft': TRACE + '; ' + WRITES + '; asks the model at most 3 times, started by a person at the page (rule_drafter)',
    '/api/workspace/profiles(/(update|confirm))?': TRACE + '; ' + WRITES + ' (an agent profile, put forward by a person at the page and confirmed by another: agent_profiles)',
    '/api/workspace/profile-links(/revoke)?': TRACE + '; ' + WRITES + ' (an agent link published, extended or revoked by a person at the page: profile_links)',
    '/api/workspace/model/choose': WRITES + ' (an admin at the page chooses the active model of a place from the configured list; no credential is touched: model_choice)',
    '/api/workspace/model/limits': WRITES + ' (an admin at the page sets the month\'s cap on model tokens, the share one person may use, and the off switch: model_ledger)',
    '/api/workspace/mcp-servers(/(update|delete|test))?': WRITES + '; test reaches an outside MCP server (an admin at the page: outside_mcp)',
    '/api/workspace/profiles/skills(/delete)?': TRACE + '; ' + WRITES + ' (a skill folder imported onto an agent profile, replaced or deleted by a person at the page, which puts the profile forward again: skill_import)',
    '/api/workspace/change-walk': TRACE + '; ' + 'the walk a new version of a document would make, worked out on a copy of the workspace that is thrown away: ' + DRAFT,
    '/api/workspace/case-check/run': WRITES + ' (a case check run is kept, to say later which verdicts need another look)',
    '/api/workspace/case-sets/draft': WRITES + '; asks the model at most 3 times, started by a person at the page, keeps the set and its case check (case_drafter)',
    '/api/workspace/functions(/(update|confirm|debug))?': TRACE + '; ' + WRITES + ' (a function put forward, edited or published by another person: published_functions); debug ' + DRAFT,
    '/api/workspace/measures(/(update|confirm|delete))?': TRACE + '; ' + WRITES + ' (a measure put forward, edited, confirmed by another person or deleted: measures)',
    '/api/workspace/shared(/(update|confirm|delete|reach))?': RUN_TWICE + ' (reach: what an edit would do, nothing written); the others: ' + TRACE + '; ' + WRITES + ' (a value type or a shared property put forward, edited, confirmed by another person or deleted: shared_definitions)',
    '/api/workspace/skills(/(update|confirm))?': TRACE + '; ' + WRITES + ' (a library skill put forward, edited or confirmed by another person: skill_library)',
    '/api/workspace/skills/run': TRACE + '; ' + WRITES + ' (a skill script run, or asked to run: each keeps a run record of its own, read as the person who asked)',
    '/api/workspace/memory/propose': TRACE + '; ' + WRITES + '; asks the model once, started by a person at the page, from the person\'s own thread (memory_items): candidates, never used as fact',
    '/api/workspace/memory/edit': TRACE + '; ' + WRITES + ' (a memory item edited by its proposer or a builder: it goes back to a candidate; memory_items)',
    '/api/workspace/memory/decide': TRACE + '; ' + WRITES + ' (a memory item confirmed against a document version, rejected, replaced or kept by a builder who did not write it: memory_items)',
    '/api/workspace/memory/switch': TRACE + '; ' + WRITES + ' (one\'s own memory switch: memory_items)',
    '/api/workspace/skills/decide': TRACE + '; ' + WRITES + ' (a waiting script run approved or rejected by a person who did not ask for it)',
    '/api/workspace/functions/(call|rerun)': RUN_TWICE + ' (each call and re-run keeps a run record of its own)',
    '/api/workspace/case-templates(/(update|confirm))?': WRITES + ' (a lab template\'s column mapping, a convention: put forward with its demo file, edited, confirmed by another person: case_template)',
    '/api/workspace/questions-queue/rule': TRACE + '; ' + WRITES + ' (a ruling, or an owner named, is kept; a two-reading question is ruled through choose)',
    '/api/workspace/assistant/turns(/[0-9]+/(outcome|delete))?': TRACE + '; ' + WRITES + '; a turn asks the model on a builder\'s own draft',
    '/api/workspace/datasets/(upload(/preview)?|delete)': TRACE + '; ' + WRITES + '; upload/preview ' + DRAFT,
    '/api/workspace/datasets/stage': TRACE + '; ' + WRITES + ' (a file kept on disk for the person who sent it, until their upload names it or an hour passes: workspace_datasets.stage_file)',
    '/api/workspace/datasets/stage/discard': TRACE + '; ' + WRITES + ' (removes the asker\'s own staged files the page no longer needs: workspace_datasets.discard_staged)',
    '/api/workspace/datasets/own': TRACE + '; ' + WRITES + ' (the uploader of a version asks to own the model-written words of columns they changed: a request, logged, D-1)',
    '/api/workspace/datasets/own/confirm': TRACE + '; ' + WRITES + ' (another person confirms that request: the mark comes off those columns and the log keeps who asked and who confirmed, D-1)',
    '/api/workspace/types(/(update|meanings|meanings-draft|confirm|key-check|suggest|privacy|views(/(update|confirm))?|derived(/(update|confirm|trial|shape|expression))?|conflict-note(/confirm)?))?':
        TRACE + '; ' + WRITES + '; key-check, suggest, meanings-draft, derived/trial, shape and expression ' + DRAFT,
    '/api/workspace/types/derived/ai(/(update|draw|label|review|recompute))?': TRACE + '; ' + WRITES + '; review and recompute ask the model, started by a person at the page; draw ' + DRAFT,
    '/api/workspace/types/dbt-import': TRACE + '; ' + WRITES + '; its preview ' + DRAFT,
    '/api/workspace/relations(/(update|confirm|preview))?': TRACE + '; ' + WRITES + '; preview ' + DRAFT,
    '/api/workspace/queue/(confirm|confirm-group|send-back)': TRACE + '; ' + WRITES,
    '/api/workspace/actions(/(update|confirm|submit|decide|withdraw|undo|notify))?': TRACE + '; ' + WRITES,
    '/api/workspace/actions/notify/(preview|test|resend)': TRACE + '; ' + WRITES + ' (test and resend queue an e-mail to a person); preview fills a notice for a chosen object and ' + DRAFT,
    '/api/workspace/actions/batch(/(decide|withdraw|undo))?': TRACE + '; ' + WRITES + ' (one action over an object set, read as her rows: a batch of pending records, decided, withdrawn and undone as a whole: action_batches)',
    '/api/workspace/agent-requests': TRACE + '; ' + WRITES + ' (an agent\'s action request: a pending record and a line of the append-only log, refused or not)',
    '/api/v1/objects/load': RUN_TWICE, '/api/v1/objects/aggregate': RUN_TWICE, '/api/v1/functions/call': RUN_TWICE + ' (each call keeps a run record of its own)',
    '/api/v1/actions/request': TRACE + '; ' + WRITES + ' (the agent request route\'s own submit: a pending record and a line of the append-only log, refused or not)',
    '/api/workspace/writeback(/(preview|test|resend))?': TRACE + '; ' + WRITES + ' (test and resend queue a send to an outside host); preview renders a test send from a chosen row and ' + DRAFT,
    '/api/workspace/notices/read': TRACE + '; ' + WRITES,
    '/api/workspace/watches(/(update|delete|run))?': TRACE + '; ' + WRITES + ' (run works a watch out again and writes its run record and the notices it sends)', '/api/workspace/watches/subscribe': TRACE + '; ' + WRITES,
    '/api/workspace/ask-schedules(/(update|delete|pause|resume))?': TRACE + '; ' + WRITES + ' (a schedule of a question or board: its clock, its subscribers and a line of the log; a person at the page, never a token)',
    '/api/workspace/ask-schedules/subscribe': TRACE + '; ' + WRITES,
    '/api/workspace/report-templates(/(update|delete))?': TRACE + '; ' + WRITES + ' (a template of sections: a person at the page, never a token; a line of the log)',
    '/api/workspace/report-templates/run': TRACE + '; ' + DRAFT + ' (a report filled in for the reader, kept nowhere; a question section asks the model and takes one ask of the hourly allowance)',
    '/api/workspace/pipelines(/(update|confirm|preview|summary|columns|review|run|format-guess|expression/(check|trial)|llm/(state|trial|label|review|clear-cache)|ai/(parse|draft|explain)))?':
        TRACE + '; ' + WRITES + '; preview, summary, columns, review, format-guess, expression/*, llm/* and ai/* ' + DRAFT,
    '/api/workspace/sources/(pull|refresh)': TRACE + '; ' + WRITES, '/api/workspace/sources(/(update|delete|test))?': WRITES + '; test reaches an outside database',
    '/api/workspace/schedules(/(update|delete))?': TRACE + '; ' + WRITES, '/api/workspace/row-rules': WRITES, '/api/workspace/column-access': WRITES,
    '/api/ontology/library/import': TRACE + '; ' + WRITES,
    '/api/ontology/(build|jobs|preview|compare|variants|requery)': EARLY, '/api/ontology/reference/(preview|confirm)': EARLY,
    '/api/ontology/(confirm|acceptance|card|derived|bulk-approve|repeat-rules|views|rules|form|pipelines/run)': EARLY,
    '/api/ontology/(form|code-meanings)/draft': EARLY, '/api/ontology/code-meanings(/(dismiss|withdraw))?': EARLY, '/api/ontology/review/confirm': EARLY,
    '/api/users(/(update|disable|reset-password))?': WRITES, '/api/users/tokens(/revoke)?': WRITES,
    '/api/users/roles(/(update|delete))?': WRITES + ' (a custom role made, changed or deleted by an admin at the page: rights)',
    '/api/workspace/editors': TRACE + '; ' + WRITES + ' (an asset\'s edit list or its owner, set by its owner or an admin at the page: rights)', '/api/settings': WRITES, '/api/workspace/permissions': WRITES,
    '/api/workspace/type-groups': TRACE + '; ' + WRITES + ' (types put in a group or moved: a line of each moved type\'s log; renamed: a line of the group\'s; a group grants nothing: type_groups)',
    '/api/workspace/checked': TRACE + '; ' + WRITES, '/api/workspace/needed(/(update|delete|confirm|run))?': WRITES + '; run asks the model many times, started by a person at the page',
}

# The read MCP tools (annotated read only, or offered to an outside agent), with their arguments (a list: one call each). The early screen's tools ask for a run this reader may not open.
RUN = {'saved_as': 'nothing.json'}
MCP_CALLS = {
    'health': {}, 'list_runs': {}, 'preview_upload': {'files': [str(SAMPLE / 'orders.csv')]}, 'run_overview': RUN, 'list_objects': RUN, 'object_fields': {**RUN, 'type': 'order'},
    'object_rows': {**RUN, 'type': 'order'}, 'list_relations': RUN, 'suggest_relations': RUN, 'find_instances': {**RUN, 'type': 'order', 'query': 'C012'},
    'instance_neighbourhood': {**RUN, 'node': 'order:O0001'}, 'list_rules': RUN, 'data_layout': RUN, 'data_check': RUN, 'list_questions': RUN,
    'get_card': RUN, 'list_proposed_views': RUN,
    'describe_definitions': {}, 'ask': [{'question': QUESTION}, {'question': DOC_QUESTION}, {'question': DECLINE_QUESTION}], 'ontopoc_query': {'text': 'SELECT count(o) FROM (o:order)'}, 'list_unconfirmed': {},
    'definition_standing': {}, 'read_derived_property': {'type': 'customer', 'name': 'order_count'}, 'use_live_skill': {'pins': FOREIGN_PINS},
    'action_request_status': [{}, {'id': 1}],
    'list_functions': {}, 'call_function': [{'function': 'valid_amounts', 'profile': 'desk'}, {'function': 'valid_amounts'}],
    'list_threads': {}, 'read_thread': {'id': 1},   # a read token lists only the threads it started: ann's is not its own
}
MCP_EXEMPT = {}   # tool name -> why it is not run twice. None so far.

# Known leaks on main, found by this check and not fixed here (tests only). Each names its variant, its route and, per reader it reaches, the exact set of JSON
# paths that differ (in both languages); only those paths are set aside, every other byte of the route is still compared, and each entry has its own expected
# failure that starts passing once its paths stop differing; 'item' names the open item that owns it. Fixed, and now held shut by test_<variant>_<reader>_no_new_differences: the import
# line of the type log (counts omitted for a row-limited reader), the numbers kept at a relation's confirmation (counted on the reader's rows), in both row
# variants, and the receipt's check counts (omitted for a row-limited reader, in row_broken).
# Found by the write trace and the gap (card row-rule-checkpoint 2.4), all closed on this branch: the gap (reader_rows names rows by number), O5 (an approval
# reaching rows the submitter did not see is held for the approver), and the ambiguous key (in key_repeat a hidden row repeats the key of one of lena's orders;
# the write-back preview, and a submit, used to answer 409 "more than one row holds the key"; they now read only her rows, and the conflict surfaces at
# the approval: test_row_rule_approvals). None is open.
KNOWN_LEAKS = []

# Allowed on purpose (Leader ruling), with the reason: one path of one route, in the listed variants only, and only while both values are whole numbers. Every other
# byte of the body is still compared, so a hidden type's name, key or row counts showing anywhere else still fails, and so would a list of names in that field.
HIDDEN_COUNT = 'the count of types the reader cannot open is shown on purpose so the page can point to an admin; names and contents stay hidden'
ALLOWED = [
    {'variants': ('type',), 'route': 'GET /api/workspace/types', 'path': '$.hidden', 'why': HIDDEN_COUNT},
    {'variants': ('type',), 'route': 'GET /api/workspace/graph/relations', 'path': '$.hidden_types', 'why': HIDDEN_COUNT},
    {'variants': ('type',), 'route': 'GET /api/workspace/graph/lineage', 'path': '$.hidden_types', 'why': HIDDEN_COUNT},
]


# A list whose order follows a wall-clock time stamped to the second, normalised to the order of its entries' content, with the reason. The entries themselves
# are still compared, and nothing hidden can move a visible entry's time.
TIME_ORDERED = {
    'GET /api/workspace/receipt': ('confirmations', 'sorted newest first by confirmed_at, which has one-second resolution; confirmations made in the same second '
                                                    'keep element-id order, those a second apart do not, so the order depends on how fast the state was built '
                                                    '(workspace_receipt.summary: no tiebreak by confirmation id)'),
}


def route_of(key: str) -> str:
    """'zh GET /api/x {payload}' -> 'GET /api/x'; a step of the write trace, 'trace 012 relation preview' -> 'trace relation preview'."""
    if key.startswith('trace ') and key[6:9].isdigit():
        return 'trace ' + key[10:]
    parts = key.split(' ')
    return ' '.join(parts[1:3]) if len(parts) >= 3 else key


def canonical(key: str, seen):
    """The response with a time-ordered list put in a fixed order (TIME_ORDERED); anything else as it is."""
    ordered = TIME_ORDERED.get(route_of(key))
    if seen is None or seen[0] != 200 or ordered is None:
        return seen
    body = json.loads(seen[1])
    if isinstance(body.get(ordered[0]), list):
        body[ordered[0]] = sorted(body[ordered[0]], key=lambda e: json.dumps(e, ensure_ascii=False, sort_keys=True))
    return seen[0], json.dumps(body, ensure_ascii=False)


# Withheld on purpose (Leader ruling, C7 review 3): a member kept from any type or column reads no other member's words in a team thread, so the type variant
# (a type kept from both readers) turns another member's turns into "not visible". Allowed only where the variant shows less: on the two thread routes, a path
# whose value in the variant is absent or one of the fixed withheld markers; and in the model's input, a follow-up carrying fewer earlier turns, all of
# them ones the plain state carried, with every other byte the same. Anything the variant shows that the plain state did not still fails.
WITHHELD_ROUTES = ('GET /api/workspace/ask/threads', 'GET /api/workspace/ask/threads/1')


def _withheld_markers() -> set:
    from ontology_poc_generator import ask_threads, lang
    marks = {'<absent>', 'hidden'}   # True only on a turn's own .hidden flag (withheld): any other flag that turns true still fails
    for code in ('zh', 'en'):
        with lang.speaking(code):
            marks |= {ask_threads.QUESTION_HIDDEN(), ask_threads.HIDDEN()}
    return marks


def withheld(variant: str, key: str, path: str, values) -> bool:
    if variant != 'type' or route_of(key) not in WITHHELD_ROUTES:
        return False
    if values[1] is True:
        return re.fullmatch(r'\$\.turns\[\d+\]\.hidden', path) is not None
    return not isinstance(values[1], bool) and values[1] in _withheld_markers()


def _calls(seen) -> list | None:
    try:
        calls = [json.loads(line) for line in seen[1].split('\n')] if seen and seen[1] else []
        return [{**c, 'user': json.loads(c['user'])} if isinstance(c.get('user'), str) and c['user'].startswith('{') else c for c in calls]
    except (ValueError, TypeError, KeyError):
        return None


def carries_less(variant: str, key: str, plain, other) -> bool:
    """The model's input in the variant is the plain state's with some earlier thread turns left out, and nothing else changed."""
    if variant != 'type' or not key.endswith('model input') or plain is None or other is None or plain[0] != other[0]:
        return False
    a, b = _calls(plain), _calls(other)
    if a is None or b is None or len(a) != len(b):
        return False
    for x, y in zip(a, b):
        ux, uy = x.get('user'), y.get('user')
        if not (isinstance(ux, dict) and isinstance(uy, dict)):
            if x != y:
                return False
            continue
        then, now = ux.get('earlier', []), uy.get('earlier', [])
        if {k: v for k, v in ux.items() if k != 'earlier'} != {k: v for k, v in uy.items() if k != 'earlier'} or {**x, 'user': None} != {**y, 'user': None}:
            return False
        if any(e not in then for e in now) or len(now) > len(then):
            return False
    return True


# A step's run time in milliseconds (ask_steps: trace[n].ms, on a fresh ask in steps and on a thread turn worked out again) is the machine's speed, not content:
# skipped only at that path and only while both values are whole numbers. An ms anywhere else is still compared.
STEP_MS = re.compile(r'\$(\.[^.\[\]]+|\[\d+\])*\.trace\[\d+\]\.ms')


def step_time(path: str, values) -> bool:
    return STEP_MS.fullmatch(path) is not None and all(isinstance(v, int) and not isinstance(v, bool) for v in values)


# A function run's time in milliseconds (published_functions: a run record's ms, and the ms of each read, step and model call in its trace) is the machine's
# speed too: skipped only at those paths of a function route or the call_function tool, and only while both values are whole numbers.
RUN_MS = re.compile(r'\$(\.result\.(structuredContent|content\[0\]\.text<json>))?(\.data)?(\.record)?(\.trace(\.\w+(\[\d+\])?)*)?\.ms')   # and the times a trace keeps for each read, step and model call


def run_time(key: str, path: str, values) -> bool:
    return ((' /api/workspace/functions' in key or ' /api/v1/functions' in key or key.startswith('mcp call_function')) and RUN_MS.fullmatch(path) is not None
            and all(isinstance(v, int) and not isinstance(v, bool) for v in values))


# In the write trace, an outside tool call's time and a pipeline run's (outside_mcp: calls[].ms; pipelines: duration_ms) are the machine's speed too: skipped
# only at those paths of a trace step or an MCP reply, and only while both values are whole numbers.
TRACE_MS = re.compile(r'\$(\.result\.(structuredContent|content\[0\]\.text<json>))?(\.outside)?\.calls\[\d+\]\.ms|\$\.duration_ms')


def trace_time(key: str, path: str, values) -> bool:
    return (key.startswith('trace ') and (TRACE_MS.fullmatch(path) is not None or (key.endswith(' skill run') and path == '$.record.ms')) and all(isinstance(v, int) and not isinstance(v, bool) for v in values))   # a skill script run's own time too


def compared(key: str, a, b) -> dict:
    """Every differing path of two responses to the same call, a step's, a function run's or a trace's time left out."""
    return {p: v for p, v in all_paths(canonical(key, a), canonical(key, b)).items() if not step_time(p, v) and not run_time(key, p, v) and not trace_time(key, p, v)}


def allowed(variant: str, key: str, path: str, values) -> bool:
    return any(variant in a['variants'] and route_of(key) == a['route'] and path == a['path']
               and all(isinstance(v, int) and not isinstance(v, bool) for v in values) for a in ALLOWED)


# The GET dispatchers under the role table's wildcard patterns, and how many branches each has on its path or query (counted from the source by BRANCH). A
# branch added to one (a new sub-route or a new parameter) changes its count and fails test_every_dispatcher_branch_has_a_call until a call for the new shape is
# in CALLS and the count here is updated; every path word and query key its branches name must also appear in a call under its prefix.
DISPATCH_ARMS = {'workspace_get': 4, 'types_get': 9, 'pipelines_get': 7, 'ask_get': 7, 'actions_get': 2, 'relations_get': 8, 'documents_route': 3, 'assistant_get': 2,
                 'graph_get': 0, 'use_layer.get': 32, 'sources_http.sources_get': 4, 'sources_http.schedules_get': 2, 'rule_items_route': 3,
                 'case_check_route': 2, 'questions_route': 1, 'case_sets_route': 4, 'case_templates_route': 1, 'profiles_route': 2, 'agent_requests_route': 2, 'profile_links_route': 1,
                 'outside_route': 3, 'functions_route': 3, 'audit_route': 2}
DISPATCH_PREFIX = {'workspace_get': '/api/workspace/', 'types_get': '/api/workspace/types', 'pipelines_get': '/api/workspace/pipelines', 'ask_get': '/api/workspace/ask',
                   'actions_get': '/api/workspace/actions', 'relations_get': '/api/workspace/', 'documents_route': '/api/workspace/documents',
                   'assistant_get': '/api/workspace/assistant/turns', 'graph_get': '/api/workspace/graph', 'use_layer.get': '/api/workspace/',
                   'sources_http.sources_get': '/api/workspace/sources', 'sources_http.schedules_get': '/api/workspace/schedules', 'rule_items_route': '/api/workspace/rule-items',
                   'case_check_route': '/api/workspace/case-check', 'questions_route': '/api/workspace/questions-queue', 'case_sets_route': '/api/workspace/case-sets',
                   'case_templates_route': '/api/workspace/case-templates',
                   'profiles_route': '/api/workspace/profiles', 'agent_requests_route': '/api/workspace/agent-requests',
                   'profile_links_route': '/api/workspace/profile-links', 'outside_route': '/api/workspace/', 'functions_route': '/api/workspace/functions',
                   'audit_route': '/api/workspace/audit'}
BRANCH = re.compile(r'^\s*(el)?if\b(?!.*method == .POST.)(?=.*\b(parts|url\.path|query|first\(|asked|area)\b)')
LITERAL = re.compile(r"""(?<![rR])'([^'\s\[\]{}()|\\]{1,40})'""")
QUERY_KEY = re.compile(r"""(?:\.get|first|number)\('([a-z_]+)'\)|'([a-z_]+)' in parse_qs""")


def dispatcher_source(name: str) -> str:
    if name == 'use_layer.get':
        return inspect.getsource(use_layer.get)
    if name.startswith('sources_http.'):
        return inspect.getsource(getattr(sources_http, name.split('.', 1)[1]))
    text = Path(ontology_server.__file__).read_text(encoding='utf-8')   # a method of the handler class inside make_server
    start = text.index(f'\n        def {name}(')
    return text[start:text.find('\n        def ', start + 1)]


def dispatcher_shape(name: str) -> tuple[int, set]:
    """How many branches on the path or query, and the path words and query keys they name."""
    source = dispatcher_source(name)
    branches = [line for line in source.splitlines() if BRANCH.match(line)]
    words = {w for line in branches for w in LITERAL.findall(line)} | {a or b for a, b in QUERY_KEY.findall(source)}
    return len(branches), words - {'GET'}


def read_routes() -> list[tuple[str, str]]:
    """Every read route the role table lists: each GET pattern, and each read POST."""
    return [(m, p) for m, p, _ in access.ROUTES if m == 'GET'] + [('POST', p) for p in READ_POSTS]


def read_tools() -> list[str]:
    return [t['name'] for t in mcp_server.TOOLS if t['annotations']['readOnlyHint'] or t['name'] in mcp_server.READ_TOOLS]


def normalised(text: str) -> str:
    for pattern, put, _ in VOLATILE:
        text = pattern.sub(put, text)
    return text


MEMORY_ITEMS = [{'kind': 'knowledge', 'about': 'order counts', 'text': 'Orders are counted once per order number.'},
                {'kind': 'fact', 'about': 'order total', 'text': 'The team has a fixed number of orders in all.'}]


MEMORY_CONFLICT = [{'kind': 'knowledge', 'about': 'order counts', 'text': 'Orders are counted once per customer.'}]


class RecordingModel:
    """The fake model: answers every question with a count of orders but DECLINE_QUESTION, which it declines, and keeps exactly what it was sent."""

    def __init__(self):
        self.calls = []
        self.memory_calls = 0

    def complete_json(self, *, system_prompt, user_prompt, timeout_seconds=None):
        self.calls.append(json.dumps({'system': system_prompt, 'user': user_prompt}, ensure_ascii=False))
        try:
            sent = json.loads(user_prompt)
        except ValueError:
            sent = None
        if isinstance(sent, dict) and 'turns' in sent and 'asked' not in sent:   # memory items proposed from a thread (memory_items): one note and one figure
            self.memory_calls += 1
            return ModelCompletion('test', 'test-model', json.dumps({'items': MEMORY_ITEMS if self.memory_calls == 1 else MEMORY_CONFLICT}))   # the second proposal says it otherwise
        asked = sent.get('asked') if isinstance(sent, dict) else None
        item = ({'reasoning': 'test', 'query': None, 'missing': 'ontology'} if asked == DECLINE_QUESTION
                else {**COUNT, 'query': {**COUNT['query'], 'list': {}}} if asked == LIST_QUESTION else COUNT)
        if isinstance(sent, dict) and isinstance(sent.get('clauses'), list) and 'vocabulary' in sent:   # the rule drafter (the trace): an item on each clause naming the probe term
            return ModelCompletion('test', 'test-model', json.dumps({'items': [drafted_item(c) for c in sent['clauses'] if isinstance(c, dict)]}, ensure_ascii=False))
        if system_prompt.startswith(STEPS_SYSTEM_PROMPT[:200]):   # a plan in steps (a shared thread is asked so): the same count, as one step
            if OUTSIDE_TOOL in system_prompt + user_prompt and not (isinstance(sent, dict) and 'outside' in sent):   # through the trace's profile with a tool: call it first
                return ModelCompletion('test', 'test-model', json.dumps({'reasoning': 'test', 'steps': [], 'tools': [{'tool': OUTSIDE_TOOL, 'arguments': OUTSIDE_ARGUMENTS}]}))
            return ModelCompletion('test', 'test-model', json.dumps({'reasoning': 'test', 'steps': [{'purpose': 'count', 'query': 'SELECT count(o) FROM (o:order)'}]}))
        return ModelCompletion('test', 'test-model', json.dumps({'questions': [{'question': asked, **item}]}, ensure_ascii=False))


def csv_part(name: str, text: str, **more) -> dict:
    return {'filename': name, 'content_base64': base64.b64encode(text.encode('utf-8')).decode(), **more}


def orders_text(hidden_row: dict | None) -> str:
    text = (SAMPLE / 'orders.csv').read_text(encoding='utf-8')
    if hidden_row:
        out = io.StringIO()
        csv.DictWriter(out, fieldnames=list(hidden_row), lineterminator='\n').writerow(hidden_row)
        text = text.rstrip('\n') + '\n' + out.getvalue()
    return text


def raw_call(base: str, path: str, payload: dict, headers: dict) -> tuple[int, str]:
    """One POST with these headers and no cookie (a token's call)."""
    try:
        with urlopen(Request(base + path, data=json.dumps(payload).encode(), headers=headers, method='POST'), timeout=60) as response:
            return response.status, response.read().decode('utf-8')
    except HTTPError as exc:
        with exc:
            return exc.code, exc.read().decode('utf-8')


def raw(client, method: str, path: str, payload=None, headers=None) -> tuple[int, str]:
    """One call as this person, the body as text: JSON as the service wrote it, a CSV or an OWL file as it is, a zip (an .xlsx is one) as its members in order."""
    head = {'Content-Type': 'application/json', **(headers or {})}
    if method == 'POST':
        head['Origin'] = client.base
    if client.cookie:
        head['Cookie'] = f'{client.cookie_name}={client.cookie}'
    request = Request(client.base + path, data=None if method == 'GET' else json.dumps(payload or {}).encode(), headers=head, method=method)
    try:
        with urlopen(request, timeout=60) as response:
            status, kind, data = response.status, response.headers.get('Content-Type', ''), response.read()
    except HTTPError as exc:
        with exc:
            status, kind, data = exc.code, exc.headers.get('Content-Type', ''), exc.read()
    if 'zip' in kind or 'spreadsheetml' in kind:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            return status, json.dumps({i.filename: z.read(i).decode('utf-8', 'replace') for i in z.infolist()}, ensure_ascii=False)
    return status, data.decode('utf-8', 'replace')


class _Harness(SigningTestCase):
    def build(self):
        pass


@contextlib.contextmanager
def outside_server(variant: str):
    """For a trace state: the fake outside MCP server of tests/test_outside_mcp.py, and a write-back receiver (tests/test_writeback.py, as fake.hook), on this
    machine and on their allow lists while the state is built and read."""
    if variant not in TRACE_WORLDS:
        yield None
        return
    from tests.test_outside_mcp import ENV, FakeMcp as Fake
    from tests.test_writeback import ENV as HOOK_ENV, Receiver
    fake = Fake()
    try:
        with Receiver() as fake.hook, mock.patch.dict('os.environ', {ENV: f'127.0.0.1:{fake.port}', HOOK_ENV: f'127.0.0.1:{fake.hook.port}'}):
            yield fake
    finally:
        fake.close()


@functools.lru_cache(maxsize=None)
def readout(variant: str) -> dict:
    """Builds one state and reads it as each reader: {reader: {route key: (status, normalised body)}}, with the model's input under 'model' per reader. In a
    trace state the write trace then runs, its answers kept under lena's 'trace ...' keys, and its steps under 'trace steps'."""
    harness = _Harness('build')
    held, make = {}, ontology_server.make_server

    def keep(*args, **kwargs):
        held['server'] = make(*args, **kwargs)
        return held['server']
    with (mock.patch.object(accounts, 'SCRYPT_N', 2 ** 10), outside_server(variant) as fake, mock.patch.object(ontology_server, 'make_server', keep),
          pinned_day(), mock.patch.object(notice_email, 'TRIES', 1)):   # one try: nothing listens at the mail port, and a try again would wait a minute (retries: tests/test_notice_templates.py)
        model = RecordingModel()
        with harness.service(gateway=model) as (base, out):
            team = harness.people(base, 'ann', 'bob', 'vera', 'lena', roles={'vera': 'viewer'})
            link = build_state(team, variant, fake)
            settled(out)
            states = flags(out)
            gapped(out)
            seen = {reader: read_as(team[reader], base, model, link, LANGUAGES[:1] if variant in TRACE_WORLDS else LANGUAGES) if reader in readers_of(variant) else {}
                    for reader in READERS}
            seen['states'] = states
            if fake is not None:
                seen['trace steps'] = run_trace(team, variant, base, out, held['server'], model, fake, seen['lena'], seen['vera'])
            return seen

# The gap (the scale-step2 leak class): in every state, once it is built, the row of GAP_KEY is taken out of the orders table in place, as
# tests/test_store_queries.MadeWorld does, so every later row's row number is one more than its place in row order. In AHEAD the variant's hidden order stands
# right after it, before every row lena reads: code that takes a place for a row number reads that hidden row in the variant and no row in base*.
GAP_KEY = 'O0001'
AHEAD = ('value_alone',)


def flags(out: Path) -> dict:
    """{element id: (state, its cause, what it went back through)} of every element not confirmed once the state is built: not served to anyone, but what
    base* must share with its variant (test_each_base_star_flips_what_its_variant_flips)."""
    conn = sqlite3.connect(out / 'workspace.sqlite')
    try:
        return {e: (s, c, v) for e, s, c, v in conn.execute("SELECT element_id, state, cause, via FROM element_state WHERE state != 'confirmed' ORDER BY element_id")}
    finally:
        conn.close()


def readers_of(state: str) -> tuple:
    """Who reads every route in this state. In a trace state lena alone, in one language: vera, a viewer under the same row rule, is compared there on her
    notices and e-mails (the trace's 'trace notices' and 'trace mails'); her reads of every route are compared in the other variants."""
    return ('lena',) if state in TRACE_WORLDS else READERS


def gapped(out: Path) -> None:
    from ontology_poc_generator.workspace_store import _quote
    conn = sqlite3.connect(out / 'workspace.sqlite')
    try:
        table, = conn.execute("SELECT d.table_name FROM dataset d JOIN current_dataset c ON c.dataset_id = d.id WHERE d.name = 'orders'").fetchone()
        conn.execute('BEGIN IMMEDIATE')
        gone = conn.execute(f'DELETE FROM {_quote(table)} WHERE {_quote("order_id")} = ?', (GAP_KEY,)).rowcount
        conn.execute('COMMIT')
        assert gone == 1, gone
    finally:
        conn.close()


def must(response, what):
    status, body = response
    if status != 200:
        raise AssertionError(f'{what}: {status} {body}')
    return body


def confirm_type(bob, type_id, column=None):
    page = must(bob.get(f'/api/workspace/types/{type_id}'), type_id)
    node = next(p for p in page['properties'] if p['column'] == column)['meanings'] if column else page
    must(bob.post('/api/workspace/types/confirm', {'id': type_id, 'version': node['version'], 'seen': node['seen'], **({'column': column} if column else {})}), f'confirm {type_id}')


def put_doc(ann, bob, name, text, builders_only=False, confirm=True):
    doc = must(ann.post('/api/workspace/documents/upload', csv_part(name, text, builders_only=builders_only)), name)
    if confirm:
        must(bob.post('/api/workspace/documents/confirm', {'id': doc['id'], 'version': doc['version']}), f'confirm {name}')
    return doc


def put_rule(ann, bob, doc_id_: str, rule: tuple):
    """A rule item on the order words citing this document, put forward by ann and confirmed by bob."""
    quoted, item = rule
    passages = must(ann.get('/api/workspace/documents/' + quote(doc_id_, safe='')), 'document')['passages']
    payload = {'document': doc_id_, 'passage': next(p['id'] for p in passages if quoted in p['text']), 'quote': quoted, 'vocabulary': 'order_term', **item}
    made = must(ann.post('/api/workspace/rule-items', payload), 'rule item')
    must(bob.post('/api/workspace/rule-items/confirm', {'id': made['id'], 'version': made['version'], 'answered': []}), 'confirm rule item')


def build_state(team, variant: str, fake=None):
    """The same steps in every state; the variant's one hidden addition at the end, or the hidden row inside the one orders upload."""
    admin, ann, bob = team['admin'], team['ann'], team['bob']
    ids = {u['username']: u['id'] for u in must(admin.get('/api/users'), 'users')['users']}
    must(ann.post('/api/workspace/datasets/upload', {'files': [csv_part('orders.csv', orders_upload_text(variant)),
                                                             csv_part('customers.csv', customers_text(variant)),
                                                             csv_part('order_terms.csv', terms_text(variant))]}), 'upload')   # one upload of three datasets: tasks, newest first even within a second (workspace_tasks)
    code = must(ann.post('/api/workspace/shared', CUSTOMER_CODE), 'value type')
    must(bob.post('/api/workspace/shared/confirm', {'id': code['id'], 'version': code['version']}), 'confirm value type')
    must(ann.post('/api/workspace/types', {'english_name': 'order', 'name': 'Order', 'dataset': 'orders', 'key': ['order_id'],
                                           'properties': [{'column': c, **({'enum': True} if c == 'status_code' else {})} for c in ('order_id', 'customer_id', 'order_date', 'amount', 'status_code')],
                                           'enums': {'status_code': MEANINGS}}), 'order')
    confirm_type(bob, 'order', 'status_code')
    confirm_type(bob, 'order')
    must(ann.post('/api/workspace/types', {'english_name': 'customer', 'name': 'Customer', 'dataset': 'customers', 'key': ['customer_id'],
                                           'properties': [{'column': c, **({'value_type': 'CustomerCode'} if c == 'customer_id' else {})} for c in ('customer_id', 'name', 'city', 'tier')]}), 'customer')
    confirm_type(bob, 'customer')
    must(ann.post('/api/workspace/type-groups', {'name': 'Sales', 'types': ['order', 'customer']}), 'group')   # a group on the types the readers see (type_groups)
    must(ann.post('/api/workspace/relations', {'english_name': 'order_customer', 'name': 'Order belongs to customer', 'from': 'order', 'to': 'customer',
                                               'cardinality': 'many_to_one', 'from_column': 'customer_id', 'to_column': 'customer_id'}), 'relation')
    relation = must(bob.get('/api/workspace/relations/order_customer'), 'relation page')
    must(bob.post('/api/workspace/relations/confirm', {'id': 'order_customer', 'version': relation['version'], 'seen': relation['check']['signature']}), 'confirm relation')
    must(ann.post('/api/workspace/types/views', {'name': 'Valid orders', 'type': 'order', 'filters': [{'column': 'status_code', 'op': 'is_not', 'label': l} for l in ('New', 'Cancelled', 'Refunded')]}), 'view')
    view = next(v for v in must(bob.get('/api/workspace/types/order/views'), 'views')['views'] if v['name'] == 'Valid orders')
    must(bob.post('/api/workspace/types/views/confirm', {'id': 'Valid orders', 'version': view['version'], 'seen': view['seen']}), 'confirm view')
    valid, every = {'type': 'order', 'view': 'Valid orders'}, {'type': 'order'}
    board = must(ann.post('/api/workspace/dashboards', {'name': 'Orders overview', 'scope': 'everyone', 'spec': {'components': [
        {'id': 'valid_amount', 'title': 'Valid order amount', 'query': valid, 'chart': {'kind': 'number', 'measure': 'amount', 'fn': 'sum'}},
        {'id': 'all_count', 'title': 'All orders', 'query': every, 'chart': {'kind': 'number'}},
        {'id': 'by_status', 'title': 'Amount by status', 'query': every, 'chart': {'kind': 'bar', 'group': 'status_code', 'measure': 'amount', 'fn': 'sum'}}], 'filters': []}}), 'board')
    must(ann.post('/api/workspace/pages', {'name': 'Order desk', 'scope': 'everyone', 'spec': {'columns': 2, 'components': [   # a board card and object views, by key and by filter
        {'id': 'amount', 'kind': 'board', 'board': board['id'], 'component': 'valid_amount', 'span': 1},
        {'id': 'one', 'kind': 'object', 'title': 'Order O0001', 'type': 'order', 'key': {'order_id': 'O0001'}, 'span': 1},
        {'id': 'valid', 'kind': 'object', 'title': 'Valid orders', 'type': 'order', 'view': 'Valid orders', 'filters': [{'field': 'amount', 'op': 'gt', 'value': '0'}], 'span': 2},
        {'id': 'customers', 'kind': 'object', 'title': 'Customers', 'type': 'customer', 'span': 2}]}}), 'page')
    put_doc(ann, bob, *VISIBLE_DOC)
    must(ann.post('/api/workspace/types', {'english_name': 'order_term', 'name': 'Order term', 'dataset': 'order_terms', 'key': ['term'],
                                           'properties': [{'column': c} for c in ('term', 'kind', 'values', 'unit')]}), 'order term')
    confirm_type(bob, 'order_term')
    put_rule(ann, bob, doc_id(VISIBLE_DOC[0]), VISIBLE_RULE)
    for derived in DERIVED:   # one on each order, one counting a customer's orders through the relation (rows outside the row rule must not count)
        must(ann.post('/api/workspace/types/derived', derived), derived['english_name'])
        line = next(d for d in must(bob.get(f'/api/workspace/types/{derived["type"]}/derived'), 'derived')['derived'] if d['id'] == derived['english_name'])
        must(bob.post('/api/workspace/types/derived/confirm', {'type': derived['type'], 'english_name': derived['english_name'], 'version': line['version'], 'seen': line['seen']}), 'confirm derived')
    must(admin.post('/api/settings', {'python_steps': True}), 'python switch')   # the function below is published before the profile that grants it
    made = must(ann.post('/api/workspace/functions', FUNCTION), 'function')
    must(bob.post('/api/workspace/functions/confirm', {'id': made['id'], 'version': made['version']}), 'publish function')
    skill = must(ann.post('/api/workspace/skills', LIB_SKILL), 'library skill')
    must(bob.post('/api/workspace/skills/confirm', {'id': skill['id'], 'version': skill['version']}), 'confirm library skill')
    profile = must(ann.post('/api/workspace/profiles', PROFILE), 'agent profile')   # proposed by ann, confirmed by bob; it covers only what every state holds
    profile = must(ann.post('/api/workspace/profiles/skills', {'profile': profile['id'], 'version': profile['version'], 'files': SKILL_FILES}), 'imported skill')
    profile = must(bob.post('/api/workspace/profiles/confirm', {'id': profile['id'], 'version': profile['version']}), 'confirm agent profile')
    link = must(ann.post('/api/workspace/profile-links', {'profile': profile['id'], 'readers': [ids['vera'], ids['lena']], 'days': 7}), 'agent link')['token']   # both readers named
    must(ann.post('/api/workspace/actions', {'name': 'expedite', 'type': 'order', 'properties': ['status_code'], 'description': 'waiting for a second person'}), 'action')
    agent = must(ann.post('/api/auth/tokens', {'label': 'desk agent', 'scope': 'all'}), 'agent token')['token']   # an agent's request, refused (the action waits): a line of the log in every state
    head = {'Content-Type': 'application/json', 'Authorization': f'Bearer {agent}'}
    status, text = raw_call(ann.base, '/api/workspace/agent-requests', {'action': 'expedite', 'key': {'order_id': 'O0001'}, 'params': {'status_code': '3'}, 'reason': 'asked', 'profile': 'desk'}, head)
    assert status == 409 and json.loads(text)['code'] == 'confirmed', text
    must(ann.post('/api/workspace/pipelines', {'name': 'customer_copy', 'description': '', 'spec': VISIBLE_PIPELINE}), 'visible pipeline')
    measure = must(ann.post('/api/workspace/measures', VALID_AMOUNT), 'measure')   # confirmed over every row: the value it keeps is the team's, never a limited reader's
    must(bob.post('/api/workspace/measures/confirm', {'id': measure['id'], 'version': measure['version']}), 'confirm measure')
    # thread 1, asked by a reader before the row rule: its kept count holds the rows kept from the readers. Asked by a reader, not a builder, because a
    # member kept from more of the workspace than the asker reads none of the asker's words (ask_threads._question_shown): the type variant would change
    # that on purpose, and the words are not what this compares. QuestionTextTests in test_ask_threads cover that rule.
    must(team['vera'].post('/api/workspace/ask', {'question': QUESTION, 'thread': 'new'}), 'thread')
    kept_thread = must(ann.post('/api/workspace/ask', {'question': QUESTION, 'thread': 'new'}), 'memory thread')   # ann's own, after the reader's thread (which stays thread 1), before the row rule: a note and a figure proposed from it and confirmed by bob (memory_items)
    for item in must(ann.post('/api/workspace/memory/propose', {'thread': kept_thread['thread']['id']}), 'memory propose')['items']:
        dataset = sorted(kept_thread['datasets'])[0]
        must(bob.post('/api/workspace/memory/decide', {'id': item['id'], 'version': must(bob.get(f'/api/workspace/memory/{item["id"]}'), 'memory item')['version'], 'decision': 'confirm', 'against': {'dataset': dataset, 'version': kept_thread['datasets'][dataset]}}), 'memory confirm')
    for item in must(ann.post('/api/workspace/memory/propose', {'thread': kept_thread['thread']['id']}), 'memory propose again')['items']:   # says it otherwise: held, for a builder who sees both to decide
        assert item['state'] == 'conflict', item
    must(admin.post('/api/workspace/row-rules', {'type': 'order', 'rules': [{'column': 'customer_id', 'value': 'C012', 'user_ids': [ids['vera'], ids['lena']]}]}), 'row rule')
    watch = must(ann.post('/api/workspace/watches', {'name': 'Valid order amount', 'type': 'order', 'view': 'Valid orders', 'measure': 'amount', 'fn': 'sum',
                                                   'when': {'op': 'gt', 'value': 0}, 'channel': 'in_app', 'recipients': [ids['vera'], ids['lena'], ids['bob']]}), 'watch')
    must(ann.post('/api/workspace/watches/run', {'id': watch['id']}), 'watch run')   # each reader's number over the rows they may read, in their notice
    must(ann.post('/api/workspace/report-templates', {'name': 'Orders report', 'scope': 'everyone', 'sections': [   # published to everyone, over what every state holds: a reader's list, detail and run
        {'heading': 'Orders', 'query': 'SELECT count(o) FROM (o:Order)'}, {'heading': 'Customers', 'query': 'SELECT count(c) FROM (c:Customer)'}]}), 'report template')
    if variant in TRACE_WORLDS:
        build_trace(team, variant, ids, fake)
    # the hidden additions
    if variant in ('type', 'pipeline'):
        must(ann.post('/api/workspace/datasets/upload', {'files': [csv_part('secrets.csv', SECRETS)]}), 'secrets')
        must(ann.post('/api/workspace/types', {'english_name': 'secret', 'name': 'Secret', 'dataset': 'secrets', 'key': ['secret_id'],
                                               'properties': [{'column': c, **({'value_type': 'CustomerCode'} if c == 'customer_id' else {})} for c in ('secret_id', 'customer_id', 'margin')]}), 'secret')
        confirm_type(bob, 'secret')
        must(admin.post('/api/workspace/permissions', {'type': 'secret', 'visible_to': [ids['ann'], ids['bob']]}), 'permissions')
        sales = next(g['id'] for g in must(ann.get('/api/workspace/type-groups'), 'groups')['groups'] if g['name'] == 'Sales')
        must(ann.post('/api/workspace/type-groups', {'group': sales, 'types': ['order', 'customer', 'secret']}), 'secret in the group')   # counted for ann, absent for the readers
    if variant == 'pipeline':
        must(ann.post('/api/workspace/pipelines', {'name': 'secret_copy', 'description': '', 'spec': PIPELINE}), 'pipeline')
    if variant == 'doc':
        for name, text, builders_only, confirm in HIDDEN_DOCS:
            put_doc(ann, bob, name, text, builders_only, confirm)
        put_rule(ann, bob, doc_id(HIDDEN_DOCS[0][0]), HIDDEN_RULE)
        figured = must(ann.post('/api/workspace/documents/upload', {'filename': HIDDEN_FIGURE_DOC, 'content_base64': base64.b64encode(docx_fixture.spec_docx()).decode(),
                                                                    'builders_only': True}), HIDDEN_FIGURE_DOC)
        must(bob.post('/api/workspace/documents/confirm', {'id': figured['id'], 'version': figured['version']}), f'confirm {HIDDEN_FIGURE_DOC}')
    return link


def read_as(client, base: str, model: RecordingModel, link: str, languages=LANGUAGES) -> dict:
    seen, fill = {}, {'doc': 'none', 'q': '0', 't': '0', 'board': '0', 'page': '0', 'rule': 'none', 'run': '0', 'cursor': 'none', 'link': link, 'pins': json.dumps(FOREIGN_PINS)}
    for headers in languages:
        lang = headers.get('Accept-Language', 'zh')
        before = len(model.calls)
        for method, path, payload in CALLS:
            concrete = path.format(**fill)
            body = json.loads(json.dumps(payload).replace('"{board}"', fill['board']).replace('{link}', fill['link']).replace('"{pins}"', fill['pins']).replace('"{t}"', fill['t']).replace('"{run}"', fill['run']).replace('{cursor}', fill['cursor'])) if payload is not None else None
            status, text = raw(client, method, concrete, body, headers)
            seen[f'{lang} {method} {path} {json.dumps(payload, ensure_ascii=False) if payload else ""}'.rstrip()] = (status, normalised(text))
            if status == 200 and text.startswith('{'):
                got = json.loads(text)
                if path == '/api/workspace/ask' and method == 'POST' and 'id' in got:
                    fill['q'] = str(got['id'])
                    if (payload or {}).get('thread') == 'new' and 'thread' in got:
                        fill['t'] = str(got['thread']['id'])
                elif path == '/api/workspace/functions/call' and 'record' in got:
                    fill['run'] = str(got['record']['id'])
                elif path == '/api/v1/objects/load' and not (payload or {}).get('page_token'):
                    fill['cursor'] = got['data']['next_page_token'] or 'none'
                elif path == '/api/workspace/dashboards' and got.get('dashboards'):
                    fill['board'] = str(got['dashboards'][0]['id'])
                elif path == '/api/workspace/pages' and got.get('pages'):
                    fill['page'] = str(got['pages'][0]['id'])
                elif path == '/api/workspace/documents':
                    fill['doc'] = next((quote(d['id'], safe='') for d in got.get('documents', []) if d.get('name') == VISIBLE_DOC[0]), 'none')
                elif path == '/api/workspace/rule-items':
                    fill['rule'] = next((quote(i['id'], safe='') for i in got.get('items', [])), 'none')
                elif path == LIVE_PACK:   # the zip's members as {name: text}: the reader's own pins
                    fill['pins'] = got['ontopoc-definitions-live/pins.json']
        seen[f'{lang} model input'] = (0, normalised('\n'.join(model.calls[before:])))
    # the MCP tools, as an agent holding this person's read token
    _, made = client.post('/api/auth/tokens', {'label': 'd2', 'scope': 'read'})
    for path in ('/api/workspace/audit', '/api/workspace/audit/export'):   # the workspace log as the token reads it: the lines written with it (audit_log)
        try:
            with urlopen(Request(base + path, headers={'Authorization': f'Bearer {made["token"]}'}), timeout=60) as response:
                status, text = response.status, response.read().decode('utf-8')
        except HTTPError as exc:
            with exc:
                status, text = exc.code, exc.read().decode('utf-8')
        seen[f'token GET {path}'] = (status, normalised(text))
    service = mcp_server.LocalService(base, token=made['token'])
    before = len(model.calls)
    for name in read_tools():
        if name in MCP_EXEMPT:
            continue
        calls = MCP_CALLS[name] if isinstance(MCP_CALLS[name], list) else [MCP_CALLS[name]]
        for n, arguments in enumerate(calls):
            reply = mcp_server.handle({'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call', 'params': {'name': name, 'arguments': arguments}}, service)
            seen[f'mcp {name}' + (f' {n + 1}' if n else '')] = (0, normalised(json.dumps(reply, ensure_ascii=False)))
    seen['mcp model input'] = (0, normalised('\n'.join(model.calls[before:])))
    return seen



# --- the write trace (card row-rule-checkpoint 2.4) ---------------------------------------------------------------------------------------------------
# Writes, drafts, notices and e-mails are run twice too (card row-rule-checkpoint 2.4). Seven more states share one build: the base steps, then a customer
# with no orders (C041), a row rule on the vocabulary type (vera and lena read its five terms), four actions that tell lena and vera in-app and by e-mail,
# lena's two deletes (O0014, O0077, both approved by bob), an order admin adds in another customer's name (hidden from both readers), an outside MCP server
# and a write-back receiver on this machine, a profile that may call the server's one read-only tool, a watch that tells by e-mail, and the visible pipeline
# confirmed. 'trace' is that; the four variants differ from the state they are compared with (STARRED) only in rows kept from lena and vera. Two variants flip
# team state through a write (SELF_FLIPPED), so theirs is a base*: the same write, the same element sent to needs another look by the real _flag with a
# placeholder reason (regained*: admin's order; trace*: a refresh of the orders). After the reads, the same script (run_trace) runs in each state, as lena at
# the page and as a token of hers, and what she is told is compared.
BASE_STAR = 'trace*'
TRACE_VARIANTS = ('owner_alone', 'value_alone', 'regained', 'key_repeat')
STARRED = {'owner_alone': 'trace', 'value_alone': 'trace', 'regained': 'regained*', 'key_repeat': BASE_STAR}   # the state each is compared with
TRACE_WORLDS = (*TRACE_VARIANTS, *dict.fromkeys(STARRED.values()))
LONE = {'customer_id': 'C041', 'name': 'Customer 041', 'city': 'Wuhan', 'tier': 'C'}   # an owner with no orders in every trace state
PROBE_KEY, PROBE_AMOUNT, PROBE_CODE, PROBE_TERM = 'O7001', '4242', '7', 'probe_secret'   # values only a hidden row holds, in value_alone
OWNER_ORDER = {'order_id': 'O8802', 'customer_id': LONE['customer_id'], 'order_date': '2026-06-29', 'amount': '777', 'status_code': '3'}   # owner_alone: the lone owner's one order, hidden
VALUE_ORDER = {'order_id': PROBE_KEY, 'customer_id': 'C015', 'order_date': '2026-06-29', 'amount': PROBE_AMOUNT, 'status_code': PROBE_CODE}   # value_alone
DELETED = ('O0014', 'O0077')   # two of lena's orders (C012), deleted by her in the build of every trace state, both approved
FRESH_KEY = 'O8801'   # the key admin's hidden order takes, but in regained, where it takes DELETED[0] again
EDITED = 'O0139'   # one of lena's orders: her edit, and the row her write-back test is sent from
REPEAT_KEY = 'O0081'   # key_repeat: a refresh brings a hidden row (another customer's) holding this key of one of lena's orders
VISIBLE_TERMS = ('status', 'shipped', 'refunded', 'list_price', 'reviewed')
NEW_ORDER = {'name': 'New order', 'type': 'order', 'kind': 'create', 'properties': ['customer_id', 'order_date', 'amount', 'status_code'], 'description': 'An order taken by phone'}
DROP = {'name': 'Drop order', 'type': 'order', 'kind': 'delete', 'properties': [], 'description': 'An order entered twice'}
SET_AMOUNT = {'name': 'Set amount', 'type': 'order', 'properties': ['amount'], 'description': 'A price corrected'}
CLOSE = {'name': 'Close customer', 'type': 'customer', 'kind': 'chain', 'description': 'Rename the customer and set its orders\' status',
         'steps': [{'op': 'set', 'properties': ['name']}, {'op': 'edit', 'relation': 'order_customer', 'properties': ['status_code']}]}
RENAME = {'name': 'Rename customer', 'type': 'customer', 'properties': ['name'], 'description': 'A customer renamed'}
TRACE_ACTIONS = (NEW_ORDER, DROP, SET_AMOUNT, CLOSE)
# Two more in every trace state (card all-row-facts): a chain whose one step creates an order of its customer, which lena submits on the key only a hidden row
# holds (PROBE_KEY: value_alone) and on the key a hidden row repeats (REPEAT_KEY: key_repeat), and withdraws; and a derived property whose definition has a
# problem (the relation it goes through was turned onto the customer type itself), whose condition reads the code column only a hidden row holds a value of
# (PROBE_CODE: value_alone). Each submit and each read of it is the same in a variant and in the state it is compared with, and the reader probe is on.
OPEN_ORDER = {'name': 'Open order', 'type': 'customer', 'kind': 'chain', 'description': 'An order opened from the customer',
              'steps': [{'op': 'create', 'relation': 'order_customer', 'properties': ['order_id', 'order_date', 'amount', 'status_code']}]}
OPEN_PARAMS = {'1:order_date': '2026-07-02', '1:amount': '90', '1:status_code': '1'}
BUYER = {'english_name': 'order_buyer', 'name': 'Order bought by', 'from': 'order', 'to': 'customer', 'cardinality': 'many_to_one', 'from_column': 'customer_id', 'to_column': 'customer_id'}
BUYER_TURNED = {'from': 'customer'}   # what ann changes it to once the property is put forward, and bob confirms: a relation of the customer type to itself
OPEN_COUNT = {'type': 'customer', 'english_name': 'open_count', 'name': 'Open count', 'kind': 'statistic', 'path': [BUYER['english_name']], 'measure': {'column': None}, 'fn': 'count',
              'conditions': [{'column': 'status_code', 'op': 'is_not', 'label': 'Paid'}]}
OUTSIDE_TOOL = 'depot:depot_note'
OUTSIDE_ARGUMENTS = {'amount': PROBE_AMOUNT, 'line': LONE['customer_id'], 'code': PROBE_CODE}   # the probe values, sent to the outside tool
OUTSIDE_PROFILE = {'english_name': 'outside', 'name': 'Depot desk', 'instructions': 'Ask the depot first.',
                   'scope': {'types': ['order', 'customer'], 'relations': [], 'views': [], 'measures': []},
                   'style': {'language': 'en', 'brevity': 'short', 'units': 'EUR'}, 'skills': ['ask_steps'], 'tools': [OUTSIDE_TOOL]}
MAIL_PORT = 9   # the mail server named in the trace states: nothing listens there, so a queued e-mail fails to send and its row keeps its subject and text
NEW_PARAMS = {'customer_id': 'C012', 'order_date': '2026-07-01', 'amount': '120', 'status_code': '1'}
# Two variants flip a team check: key_repeat's refresh (the key of order no longer holds) and regained's admin order (the pairs the relation links moved).
# Their base* makes the same write and sends the same element to needs another look by the real object_types._flag, through the write's own recheck, with a
# placeholder reason; what reads it follows as it does in the variant.
SELF_FLIPPED = {'key_repeat': ('objtype:order',), 'regained': ('relation:order_customer',)}
# The outcome of a review lena reads through bob is declassified (review_bit). Bob rejects at once, with the same note, every request one of the variants'
# hidden rows keeps from being approved, in every trace state but one: in that variant he tries to approve its own first, and rejects it when that does not
# come out approved. So the outcome lena reads is the same in the variant and in the state it is compared with, and how he got there is not.
REVIEW_BIT = {'owner_alone': ('chain',), 'value_alone': ('create again',), 'regained': (f'undo delete {DELETED[0]}',)}
REVIEW_NOTE = 'Not this one: ask me'
PLACEHOLDER = 'a placeholder reason: base* (the reason itself is never shown to a row-limited reader)'

# What a row-limited person may still learn about hidden rows, on purpose (card 2.4 item 3, ops D40): compared through base*, never set aside path by path.
# docs/ACCOUNTS.md and its twin list the same items, by these keys.
DECLASSIFIED = {
    'state': "a definition's state, cause word, via and version, and what follows from them alone: a refusal that says it is not confirmed, a watch's waiting notice",
    'versions': 'dataset version numbers and refresh times',
    'model_label': "a column's model-written label (D-1, D36), carried over every cell of a new version and shown to anyone who reads the column",
    'hidden_types': 'the count of types the reader cannot open (ALLOWED)',
    'review_bit': 'the outcome of a reviewed create, chain or undo, through a person (O5, O7)',
}


def hidden_orders(variant: str) -> list[dict]:
    return [r for r in (HIDDEN_ROWS.get(variant), OWNER_ORDER if variant == 'owner_alone' else None, VALUE_ORDER if variant == 'value_alone' else None) if r]


def orders_upload_text(variant: str) -> str:
    """The sample orders with the variant's hidden orders: at the end, or in AHEAD right after the gap's row, so it stands before every row lena reads."""
    lines = orders_text(None).rstrip('\n').split('\n')
    for row in hidden_orders(variant):
        out = io.StringIO()
        csv.DictWriter(out, fieldnames=list(row), lineterminator='').writerow(row)
        at = next(i for i, line in enumerate(lines) if line.startswith(GAP_KEY + ',')) + 1 if variant in AHEAD else len(lines)
        lines.insert(at, out.getvalue())
    return '\n'.join(lines) + '\n'


def customers_text(variant: str) -> str:
    text = (SAMPLE / 'customers.csv').read_text(encoding='utf-8')
    return text.rstrip('\n') + '\n' + ','.join(LONE.values()) + '\n' if variant in TRACE_WORLDS else text


def terms_text(variant: str) -> str:
    return ORDER_TERMS + (f'{PROBE_TERM},input,0|1,\n' if variant == 'value_alone' else '')


def drafted_item(clause: dict) -> dict:
    """The fake rule drafter's item for a clause: its first words quoted, a condition on the probe term (a term only a hidden row of the vocabulary holds)."""
    quote_ = ' '.join(str(clause.get('text') or '').split()[:4])
    return {'clause': clause.get('id'), 'quote': quote_, 'kind': 'state', 'when': {'all': [{'form': 'value', 'term': PROBE_TERM, 'equals': '1'}]},
            'then': [{'form': 'set', 'term': 'shipped', 'to': '1'}]}


def propose_and_confirm(ann, bob, action: dict):
    must(ann.post('/api/workspace/actions', action), action['name'])
    shown = must(bob.get('/api/workspace/actions/' + quote(action['name'])), 'action page')
    must(bob.post('/api/workspace/actions/confirm', {'id': action['name'], 'version': shown['version']}), f'confirm {action["name"]}')


def approved(submitter, approver, payload: dict) -> int:
    record = must(submitter.post('/api/workspace/actions/submit', payload), 'submit')['record']
    decided = must(approver.post('/api/workspace/actions/decide', {'id': record, 'decision': 'approve'}), 'approve')
    assert decided.get('state') == 'approved', decided
    return record


def build_trace(team, variant: str, ids: dict, fake) -> None:
    """What every trace state adds to the base steps, the variant's admin order and its refresh included."""
    admin, ann, bob = team['admin'], team['ann'], team['bob']
    readers = [ids['vera'], ids['lena']]
    must(admin.post('/api/workspace/row-rules', {'type': 'order', 'rules': [{'column': 'customer_id', 'value': 'C012', 'user_ids': readers},   # ann and bob read every order: bob reviews
                                                                          {'column': '', 'value': '', 'user_ids': [ids['ann'], ids['bob']]}]}), 'all rows')
    must(admin.post('/api/workspace/row-rules', {'type': 'order_term', 'rules': [{'column': 'term', 'value': t, 'user_ids': readers} for t in VISIBLE_TERMS]}), 'term rule')
    for action in TRACE_ACTIONS:
        propose_and_confirm(ann, bob, action)
    propose_and_confirm(ann, bob, OPEN_ORDER)
    must(ann.post('/api/workspace/relations', BUYER), 'buyer relation')
    buyer = must(bob.get('/api/workspace/relations/' + BUYER['english_name']), 'buyer relation page')
    must(bob.post('/api/workspace/relations/confirm', {'id': BUYER['english_name'], 'version': buyer['version'], 'seen': buyer['check']['signature']}), 'confirm buyer relation')
    must(ann.post('/api/workspace/types/derived', OPEN_COUNT), OPEN_COUNT['english_name'])
    buyer = must(ann.get('/api/workspace/relations/' + BUYER['english_name']), 'buyer relation page')
    must(ann.post('/api/workspace/relations/update', {**BUYER, **BUYER_TURNED, 'id': BUYER['english_name'], 'version': buyer['version']}), 'buyer relation turned')
    buyer = must(bob.get('/api/workspace/relations/' + BUYER['english_name']), 'buyer relation page')
    must(bob.post('/api/workspace/relations/confirm', {'id': BUYER['english_name'], 'version': buyer['version'], 'seen': buyer['check']['signature']}), 'confirm buyer relation turned')
    put_doc(ann, bob, *RULES_DOC)
    for action in (NEW_ORDER, DROP, SET_AMOUNT):   # every approved change of these tells lena and vera, in-app and by e-mail, when they may read the row
        must(ann.post('/api/workspace/actions/notify', {'action': action['name'], 'recipients': [{'kind': 'people', 'user_ids': readers}], 'channel': 'both'}), 'notify')
    must(admin.post('/api/settings', {'smtp': {'host': '127.0.0.1', 'port': MAIL_PORT, 'from_address': 'ontopoc@example.test', 'tls': 'none'}}), 'mail server')
    for name in ('vera', 'lena'):
        must(admin.post('/api/users/update', {'id': ids[name], 'attrs': {'email': f'{name}@example.test'}}), 'e-mail address')
    # a customer rename that tells, through order_customer, the people whose status_code is one of the customer's orders' (root: 3, the code of the lone
    # owner's one order, hidden from lena, which only owner_alone holds); lena approves bob's rename of that owner in her trace, so who it reached, and so the
    # run's outcome and counts on the action page, is worked out over orders she cannot all read (security review of be66b118)
    propose_and_confirm(ann, bob, RENAME)
    root = next(u['id'] for u in must(admin.get('/api/users'), 'users')['users'] if u['role'] == 'admin')
    must(admin.post('/api/users/update', {'id': root, 'attrs': {'status_code': OWNER_ORDER['status_code'], 'email': 'root@example.test'}}), 'root attribute')
    must(ann.post('/api/workspace/actions/notify', {'action': RENAME['name'], 'recipients': [{'kind': 'via', 'relation': 'order_customer', 'column': 'status_code',
                                                                                            'user_attr': 'status_code'}], 'channel': 'email'}), 'notify via')
    for key in DELETED:
        approved(team['lena'], bob, {'action': DROP['name'], 'key': {'order_id': key}, 'reason': 'entered twice'})
    south = {'customer_id': 'C015', 'order_date': '2026-06-30', 'amount': '55', 'status_code': '2'}
    with flipped(SELF_FLIPPED['regained'] if variant == STARRED['regained'] else ()):
        approved(admin, ann, {'action': NEW_ORDER['name'], 'key': {'order_id': DELETED[0] if variant == 'regained' else FRESH_KEY}, 'params': south, 'reason': 'phoned in'})
    view = next(v for v in must(bob.get('/api/workspace/types/order/views'), 'views')['views'] if v['name'] == 'Valid orders')   # the writes moved its counts: bob looks again
    must(bob.post('/api/workspace/types/views/confirm', {'id': 'Valid orders', 'version': view['version'], 'seen': view['seen']}), 'confirm view again')
    must(admin.post('/api/workspace/mcp-servers', {'name': 'depot', 'url': fake.base + '/mcp', 'transport': 'streamable', 'auth': 'none', 'timeout_seconds': 2,
                                                   'deadline_seconds': 5, 'max_bytes': 20000, 'read_only': ['depot_note']}), 'outside server')
    tested = must(admin.post('/api/workspace/mcp-servers/test', {'name': 'depot'}), 'test outside server')
    assert tested.get('status') == 'ok', tested
    made = must(ann.post('/api/workspace/profiles', OUTSIDE_PROFILE), 'outside profile')
    must(bob.post('/api/workspace/profiles/confirm', {'id': made['id'], 'version': made['version']}), 'confirm outside profile')
    must(ann.post('/api/workspace/watches', {'name': 'Order amount by mail', 'type': 'order', 'measure': 'amount', 'fn': 'sum', 'when': {'op': 'gt', 'value': 0},
                                            'channel': 'both', 'recipients': readers}), 'mail watch')
    shown = must(bob.get('/api/workspace/pipelines/customer_copy'), 'pipeline')
    must(bob.post('/api/workspace/pipelines/confirm', {'id': 'customer_copy', 'version': shown['version'], 'seen': {'inputs': shown['inputs_now']}}), 'confirm pipeline')
    if variant in ('key_repeat', BASE_STAR):   # a refresh of the orders: admin's hidden order changed, and in key_repeat one more row, hidden, holding a key lena reads
        rows = [r for r in csv.DictReader(io.StringIO(orders_upload_text(variant))) if r['order_id'] not in DELETED] + [{'order_id': FRESH_KEY, **south, 'amount': '56'}]
        if variant == 'key_repeat':
            rows.append({**next(r for r in rows if r['order_id'] == REPEAT_KEY), 'customer_id': 'C015'})
        out = io.StringIO()
        csv.DictWriter(out, fieldnames=list(rows[0]), lineterminator='\n').writerows([dict(zip(rows[0], rows[0]))] + rows)
        part = csv_part('orders.csv', out.getvalue(), target='orders', mode='overwrite')
        with flipped(SELF_FLIPPED['key_repeat'] if variant == BASE_STAR else ()):
            must(admin.post('/api/workspace/datasets/upload', {'files': [part]}), 'refresh')


@contextlib.contextmanager
def flipped(elements: tuple):
    """While a write is made: the checks of these elements (types and relations) fail with the placeholder reason, so the real recheck sends them, and what
    reads them, to needs another look through the real object_types._flag, as the variant's hidden row does."""
    if not elements:
        yield
        return
    from ontology_poc_generator import object_relations, object_types
    real_type, real_relation = object_types._type_problems, object_relations.relation_problems

    def type_problems(conn, content, *args, **kwargs):
        found = real_type(conn, content, *args, **kwargs)
        return ([PLACEHOLDER], *found[1:]) if object_types.type_id(content['english_name']) in elements else found

    def relation_problems(conn, row, *args, **kwargs):
        return [PLACEHOLDER] if row['element_id'] in elements else real_relation(conn, row, *args, **kwargs)
    with mock.patch.object(object_types, '_type_problems', type_problems), mock.patch.object(object_relations, 'relation_problems', relation_problems):
        yield


def masked(text: str) -> str:
    """A response with a token's secret, a link's token (random each time they are made) and the port of a fake server on this machine replaced: the rest is
    compared."""
    text = re.sub(r'127\.0\.0\.1:[0-9]+', '127.0.0.1:<port>', text)
    return re.sub(r'"token": "[0-9]+\.[A-Za-z0-9_\-]{20,}"', '"token": "<link>"', re.sub(r'otp_[A-Za-z0-9_\-]+', '<token>', text))


class Trace:
    """Runs one step as a person or a token and keeps what lena (or her token) is told under 'trace <n> <name>'; another person's step runs unrecorded."""

    def __init__(self, seen: dict, base: str, out: Path):
        self.seen, self.base, self.out, self.steps, self.n = seen, base, out, [], 0

    def __call__(self, name, who, method, path, payload=None, token=None, record=True, headers=None):
        client = who if token is None else types.SimpleNamespace(base=self.base, cookie=None, cookie_name=None)
        if method == 'GET':   # what an e-mail or a write-back came to is set by the service's senders after a request: read once they are done
            settled(self.out)
        head = {**(headers or {}), **({'Authorization': f'Bearer {token}'} if token else {})}
        status, text = raw(client, method, path, payload, head)
        if record:
            self.n += 1
            shown = masked(text)
            if path == '/api/workspace/writeback/preview':   # a hash of the method, address, headers and body shown beside it, whose address holds the fake port
                shown = re.sub(r'"digest": "[0-9a-f]+"', '"digest": "<digest>"', shown)
            self.seen[f'trace {self.n:03d} {name}'] = (status, normalised(shown))
            self.steps.append(('token' if token else 'lena', method, path.split('?')[0], status))
        try:
            return status, json.loads(text)
        except ValueError:
            return status, text

    def keep(self, name, value):
        settled(self.out)
        self.n += 1
        self.seen[f'trace {self.n:03d} {name}'] = (0, normalised(masked(json.dumps(value, ensure_ascii=False))))


def mails(out: Path, user_id: int) -> list:
    """The subject and text of every e-mail queued for this person (notify_delivery), in order: not their outcome, which the sender sets as it goes."""
    conn = sqlite3.connect(out / 'workspace.sqlite')
    try:
        return [list(r) for r in conn.execute("SELECT subject, text FROM notify_delivery WHERE user_id = ? AND channel = 'email' AND subject IS NOT NULL ORDER BY id", (user_id,))]
    finally:
        conn.close()


NOTES = 'note_id,text\nN1,call back\nN2,price asked\n'
RULES_DOC = ('order-rules.md', '# Order rules\n\n1.1 A paid order is shipped within five working days.\n\n1.2 A delivered order is closed after thirty days.\n')   # numbered clauses, for the drafter
LENA_FUNCTION = {**FUNCTION, 'english_name': 'lena_amounts', 'name': 'Lena amounts'}
LENA_PROFILE = {**PROFILE, 'english_name': 'lena_desk', 'name': 'Lena desk', 'skills': ['documents'], 'functions': [], 'scope': {**PROFILE['scope'], 'views': []}}
# A library skill (skill_library): the team's, with a script its policy lets run; and the ones Lena writes, a personal one that reads what she may read
LIB_SKILL = {'scope': 'space', 'files': [{'path': 'SKILL.md', 'text': '---\nname: desk-tone\ndescription: How the desk words answers.\n---\n\nName the customer first.\n'}],
             'script': {'code': FUNCTION['code'].replace("tables['valid']", "tables['orders']").replace("{r['order_id'] for r in tables['orders']}", "{r['order_id'] for r in tables['orders']}"),
                        'inputs': [{'name': 'orders', 'type': 'order'}], 'columns': FUNCTION['columns']}, 'policy': 'allowed'}
LENA_SKILL = {**LIB_SKILL, 'files': [{'path': 'SKILL.md', 'text': LIB_SKILL['files'][0]['text'].replace('desk-tone', 'lena-tone')}]}
LENA_MINE = {**LENA_SKILL, 'scope': 'personal', 'files': [{'path': 'SKILL.md', 'text': LIB_SKILL['files'][0]['text'].replace('desk-tone', 'lena-mine')}]}
LENA_BOARD = {'name': 'Lena board', 'scope': 'everyone', 'spec': {'components': [{'id': 'n', 'title': 'Orders', 'query': {'type': 'order'}, 'chart': {'kind': 'number'}},
                                                                               {'id': 'lone', 'title': 'Customer orders', 'query': {'type': 'customer'},
                                                                                'chart': {'kind': 'bar', 'group': 'customer_id', 'measure': 'derived:order_count', 'fn': 'sum'}}], 'filters': []}}
LENA_PAGE = {'name': 'Lena page', 'scope': 'everyone', 'spec': {'columns': 1, 'components': [{'id': 'one', 'kind': 'object', 'title': 'Lone', 'type': 'customer',
                                                                                             'key': {'customer_id': LONE['customer_id']}, 'span': 1}]}}
GUESSED = {'english_name': 'order_lone', 'name': 'Order of the lone customer', 'from': 'order', 'to': 'customer', 'cardinality': 'many_to_one',
           'from_column': 'customer_id', 'to_column': 'customer_id'}
PROBE_VIEW = {'name': 'Probe orders', 'type': 'order', 'filters': [{'column': 'status_code', 'op': 'is', 'label': 'Delivered'}]}
PROBE_DERIVED = {'type': 'customer', 'english_name': 'probe_count', 'name': 'Probe count', 'kind': 'statistic', 'path': ['order_customer'], 'measure': {'column': 'amount'},
                 'fn': 'max', 'conditions': [{'column': 'status_code', 'op': 'is', 'label': 'Delivered'}]}
OUTSIDE_QUESTION = f'How many orders does {LONE["customer_id"]} have, and is there an order with amount {PROBE_AMOUNT} and code {PROBE_CODE}?'   # every argument, name and value, in the asker's own words or the tool's schema (O4)


def early_arguments(tool: dict) -> dict:
    """Arguments for an early-screen tool: every required one filled with a harmless value of its type, the run one that is not there."""
    fill = {'string': 'nothing', 'array': [], 'object': {}, 'integer': 1, 'number': 1, 'boolean': False}
    schema = tool['inputSchema']
    kind = lambda k: (lambda t: t[0] if isinstance(t, list) else t)(schema['properties'].get(k, {}).get('type'))
    args = {k: fill.get(kind(k), 'nothing') for k in schema.get('required', [])}
    return {**args, **({'saved_as': 'nothing.json'} if 'saved_as' in schema['properties'] else {})}


def _json(response) -> dict:
    status, text = response
    try:
        body = json.loads(text)
    except ValueError:
        return {}
    return body if status == 200 and isinstance(body, dict) else {}


def run_trace(team, variant: str, base: str, out: Path, server, model: RecordingModel, fake, seen: dict, vera_seen: dict) -> list:
    """The write trace: the same script in every trace state, as lena at the page and as a token of hers. Bob, whom no rule limits, approves what she submits
    (his answers are not compared); then ann runs the watches and a schedule lena made runs. What is compared: every answer lena and her token are given, her
    notices and e-mails (vera's too), her token's agent-request log as she reads it, and everything the fake model and the outside server received."""
    lena, bob, ann, admin = team['lena'], team['bob'], team['ann'], team['admin']
    ids = {u['username']: u['id'] for u in must(admin.get('/api/users'), 'users')['users']}
    t = Trace(seen, base, out)
    model_from, outside_from = len(model.calls), len(fake.calls())
    get = lambda path: _json(raw(lena, 'GET', path))
    rejects = {tag for v, tags in REVIEW_BIT.items() if v != variant for tag in tags}

    def review(tag: str, answer):
        """Bob's look at what lena (or her token) submitted: he approves it, and rejects it with his note when it cannot be approved; what another variant's
        hidden rows keep from being approved he rejects at once (REVIEW_BIT), so the outcome lena reads through him is the same (DECLASSIFIED review_bit)."""
        if not (isinstance(answer, dict) and answer.get('record')):
            return
        if tag not in rejects and _json(raw(bob, 'POST', '/api/workspace/actions/decide', {'id': answer['record'], 'decision': 'approve'})).get('state') == 'approved':
            return
        raw(bob, 'POST', '/api/workspace/actions/decide', {'id': answer['record'], 'decision': 'reject', 'note': REVIEW_NOTE})
    # session: signing in again, the demo and setup doors, a token of her own
    t('login', Client(base), 'POST', '/api/auth/login', {'username': 'lena', 'password': GOOD})
    t('demo', lena, 'POST', '/api/auth/demo', {})
    t('setup', lena, 'POST', '/api/auth/setup', {'code': 'nothing', 'username': 'x', 'password': GOOD})
    _, made = t('token', lena, 'POST', '/api/auth/tokens', {'label': 'trace agent', 'scope': 'all'})
    token = made['token']
    # datasets: a preview that drops the lone customer, an upload of her own, its words
    rows = list(csv.DictReader(io.StringIO(customers_text(BASE_STAR))))
    t('upload preview', lena, 'POST', '/api/workspace/datasets/upload/preview', {'files': [csv_part('customers.csv', ''.join(
        [','.join(rows[0]) + '\n'] + [','.join(r.values()) + '\n' for r in rows if r['customer_id'] != LONE['customer_id']]), target='customers', mode='overwrite')]})
    t('upload', lena, 'POST', '/api/workspace/datasets/upload', {'files': [csv_part('notes.csv', NOTES)]})
    _, staged = t('stage', lena, 'POST', '/api/workspace/datasets/stage', NOTES, headers={'Content-Type': 'application/octet-stream', 'X-Filename': 'notes-again.csv'})
    t('stage discard', lena, 'POST', '/api/workspace/datasets/stage/discard', {'staged': [staged.get('staged') if isinstance(staged, dict) else '']})
    t('own words', lena, 'POST', '/api/workspace/datasets/own', {'name': 'notes', 'version': 1, 'columns': ['text']})
    t('own words confirm', lena, 'POST', '/api/workspace/datasets/own/confirm', {'name': 'notes', 'version': 1})
    # types: a type of her own, the meanings with the probe code, the checks and drafts
    note = {'english_name': 'note', 'name': 'Note', 'dataset': 'notes', 'key': ['note_id'], 'properties': [{'column': 'note_id'}, {'column': 'text'}]}
    t('type', lena, 'POST', '/api/workspace/types', note)
    t('type update', lena, 'POST', '/api/workspace/types/update', {**note, 'id': 'note', 'version': get('/api/workspace/types/note').get('version'), 'name': 'Note kept'})
    t('meanings', lena, 'POST', '/api/workspace/types/meanings', {'id': 'order', 'column': 'status_code', 'values': [*MEANINGS, {'value': PROBE_CODE, 'label': 'Probe'}]})
    t('meanings draft', lena, 'POST', '/api/workspace/types/meanings-draft', {'id': 'order', 'column': 'status_code'})
    order = get('/api/workspace/types/order')
    t('type confirm', lena, 'POST', '/api/workspace/types/confirm', {'id': 'order', 'version': order.get('version'), 'seen': order.get('seen')})
    t('key check', lena, 'POST', '/api/workspace/types/key-check', {'dataset': 'customers', 'key': ['customer_id']})
    t('key check orders', lena, 'POST', '/api/workspace/types/key-check', {'dataset': 'orders', 'key': ['order_id']})
    t('suggest', lena, 'POST', '/api/workspace/types/suggest', {'datasets': ['customers'], 'purpose': 'orders by customer'})
    t('view', lena, 'POST', '/api/workspace/types/views', PROBE_VIEW)
    mine = lambda name: next((v for v in get('/api/workspace/types/order/views').get('views', []) if v['name'] == name), {})
    t('view update', lena, 'POST', '/api/workspace/types/views/update', {**PROBE_VIEW, 'id': PROBE_VIEW['name'], 'version': mine(PROBE_VIEW['name']).get('version'),
                                                                         'filters': [{'column': 'status_code', 'op': 'is_not', 'label': 'New'}]})
    valid = mine('Valid orders')
    t('view confirm', lena, 'POST', '/api/workspace/types/views/confirm', {'id': 'Valid orders', 'version': valid.get('version'), 'seen': valid.get('seen')})
    t('derived', lena, 'POST', '/api/workspace/types/derived', PROBE_DERIVED)
    line = lambda name: next((d for d in get('/api/workspace/types/customer/derived').get('derived', []) if d['id'] == name), {})
    t('derived update', lena, 'POST', '/api/workspace/types/derived/update', {**PROBE_DERIVED, 'version': line('probe_count').get('version'), 'description': 'kept'})
    count = line('order_count')
    t('derived confirm', lena, 'POST', '/api/workspace/types/derived/confirm', {'type': 'customer', 'english_name': 'order_count', 'version': count.get('version'), 'seen': count.get('seen')})
    t('derived trial', lena, 'POST', '/api/workspace/types/derived/trial', {**PROBE_DERIVED, 'english_name': 'x'})
    t('derived trial lone', lena, 'POST', '/api/workspace/types/derived/trial', {**DERIVED[1], 'english_name': 'x', 'conditions': []})
    t('derived shape', lena, 'POST', '/api/workspace/types/derived/shape', {'type': 'customer', 'path': ['order_customer']})
    t('derived expression', lena, 'POST', '/api/workspace/types/derived/expression', {'type': 'order', 'expression': f'amount * 2 + {PROBE_AMOUNT}'})
    t('conflict note', lena, 'POST', '/api/workspace/types/conflict-note', {'id': 'order', 'key': {'order_id': REPEAT_KEY}, 'asked': 'Bob'})
    t('conflict note confirm', lena, 'POST', '/api/workspace/types/conflict-note/confirm', {'id': 'order', 'key': {'order_id': REPEAT_KEY}})
    ai = {'type': 'order', 'english_name': 'risk', 'name': 'Risk', 'instruction': 'Is the order risky?', 'inputs': ['amount', 'status_code'], 'output': {'kind': 'label', 'labels': ['low', 'high']}}
    for step in ('', '/update', '/draw', '/label', '/review', '/recompute'):
        t('ai property' + step, lena, 'POST', '/api/workspace/types/derived/ai' + step, ai)
    t('dbt import', lena, 'POST', '/api/workspace/types/dbt-import', {'manifest': json.dumps({'nodes': {}}), 'preview': True})
    # relations: a preview and a create on a guessed column, an edit, a confirmation; the queue
    t('relation preview', lena, 'POST', '/api/workspace/relations/preview', GUESSED)
    t('relation', lena, 'POST', '/api/workspace/relations', GUESSED)
    rel = get('/api/workspace/relations/' + GUESSED['english_name'])
    t('relation update', lena, 'POST', '/api/workspace/relations/update', {**GUESSED, 'id': GUESSED['english_name'], 'version': rel.get('version'), 'description': 'kept'})
    page = get('/api/workspace/relations/order_customer')
    t('relation confirm', lena, 'POST', '/api/workspace/relations/confirm', {'id': 'order_customer', 'version': page.get('version'), 'seen': (page.get('check') or {}).get('signature')})
    t('queue confirm', lena, 'POST', '/api/workspace/queue/confirm', {'element': 'relation:order_customer', 'version': page.get('version'), 'seen': (page.get('check') or {}).get('signature')})
    t('queue confirm group', lena, 'POST', '/api/workspace/queue/confirm-group', {'dataset': 'orders', 'version': 1, 'elements': ['objtype:order']})
    rel = get('/api/workspace/relations/' + GUESSED['english_name'])
    t('queue send back', lena, 'POST', '/api/workspace/queue/send-back', {'element': f'relation:{GUESSED["english_name"]}', 'version': rel.get('version'), 'reason': 'not this one'})
    # actions: her own definition; a create on the probe key, its view, the queue, withdraw and again; an edit; a chain from the lone owner; bob approves each
    tag = {'name': 'Lena tag', 'type': 'order', 'properties': ['amount'], 'description': 'A tag of hers'}
    t('action', lena, 'POST', '/api/workspace/actions', tag)
    t('action update', lena, 'POST', '/api/workspace/actions/update', {**tag, 'id': tag['name'], 'version': get('/api/workspace/actions/' + quote(tag['name'])).get('version'), 'description': 'Kept'})
    t('action confirm', lena, 'POST', '/api/workspace/actions/confirm', {'id': tag['name'], 'version': get('/api/workspace/actions/' + quote(tag['name'])).get('version')})
    # write-back on her own action: saved, shown from a row she reads, from the probe key and the repeated one, sent once as a test, and a resend
    wb = {'method': 'POST', 'url': fake.hook.url + '/hooks/orders', 'headers': [{'name': 'X-Source', 'value': 'trace'}], 'query': [], 'tries': 1, 'backoff_seconds': 0,
          'body': json.dumps({'order': '${row.order_id}', 'amount': '${row.amount}', 'by': '${person.name}'}), 'timeout_seconds': 2, 'deadline_seconds': 20}
    t('writeback', lena, 'POST', '/api/workspace/writeback', {'action': tag['name'], 'version': get('/api/workspace/actions/' + quote(tag['name'])).get('version'), 'writeback': wb})
    shown = {key: t(f'writeback preview {key}', lena, 'POST', '/api/workspace/writeback/preview', {'action': tag['name'], 'key': {'order_id': key}})[1] for key in (EDITED, PROBE_KEY, REPEAT_KEY)}
    _, sent = t('writeback test', lena, 'POST', '/api/workspace/writeback/test', {'action': tag['name'], 'key': {'order_id': EDITED}, 'digest': (shown[EDITED] or {}).get('digest')})
    settled(out)
    t('writeback resend', lena, 'POST', '/api/workspace/writeback/resend', {'id': (sent or {}).get('send', 0)})
    create = {'action': NEW_ORDER['name'], 'key': {'order_id': PROBE_KEY}, 'params': NEW_PARAMS, 'reason': 'phoned in'}
    _, first = t('create', lena, 'POST', '/api/workspace/actions/submit', create)
    view_of = lambda name: t(f'records {name}', lena, 'GET', '/api/workspace/actions/' + quote(name))
    view_of(NEW_ORDER['name'])
    t('queue', lena, 'GET', '/api/workspace/queue')
    t('withdraw', lena, 'POST', '/api/workspace/actions/withdraw', {'id': first.get('record') if isinstance(first, dict) else 0})
    _, again = t('create again', lena, 'POST', '/api/workspace/actions/submit', create)
    again = again if isinstance(again, dict) else {}
    t('decide own', lena, 'POST', '/api/workspace/actions/decide', {'id': again.get('record'), 'decision': 'approve'})
    review('create again', again)
    _, edit = t('edit', lena, 'POST', '/api/workspace/actions/submit', {'action': SET_AMOUNT['name'], 'key': {'order_id': EDITED}, 'params': {'amount': '1760'}, 'reason': 'price corrected'})
    edit = edit if isinstance(edit, dict) else {}
    review('edit', edit)
    _, chain = t('chain', lena, 'POST', '/api/workspace/actions/submit', {'action': CLOSE['name'], 'key': {'customer_id': LONE['customer_id']},
                                                                            'params': {'1:name': 'Closed', '2:status_code': '4'}, 'reason': 'closing'})
    review('chain', chain)
    for key in (PROBE_KEY, REPEAT_KEY):   # a chain's create step on a key hidden rows hold: over her rows at the submit, as if they were not there; withdrawn
        _, opened = t(f'chain create {key}', lena, 'POST', '/api/workspace/actions/submit', {'action': OPEN_ORDER['name'], 'key': {'customer_id': 'C012'},
                                                                                           'params': {**OPEN_PARAMS, '1:order_id': key}, 'reason': 'opened'})
        t(f'chain create {key} withdraw', lena, 'POST', '/api/workspace/actions/withdraw', {'id': opened.get('record') if isinstance(opened, dict) else 0})
    renamed = must(bob.post('/api/workspace/actions/submit', {'action': RENAME['name'], 'key': {'customer_id': LONE['customer_id']}, 'params': {'name': 'Renamed by bob'}}), 'rename')
    t('decide via notice', lena, 'POST', '/api/workspace/actions/decide', {'id': renamed['record'], 'decision': 'approve'})   # who it reached: over every order
    view_of(RENAME['name'])
    for action in TRACE_ACTIONS:
        view_of(action['name'])
    t('notify', lena, 'POST', '/api/workspace/actions/notify', {'action': NEW_ORDER['name'], 'recipients': [{'kind': 'people', 'user_ids': [ids['lena']]}], 'channel': 'in_app'})
    # the notice's own text (notices: templates): saved, filled for each key as she reads it, test-sent to herself, an e-mail of its log sent again
    t('notice template', lena, 'POST', '/api/workspace/actions/notify', {'action': NEW_ORDER['name'], 'recipients': [{'kind': 'people', 'user_ids': [ids['lena']]}], 'channel': 'both',
                                                                         'template': {'subject': 'Order {{order_id}}', 'body': 'Amount {{amount}} for {{recipient}}', 'link': {'label': 'Open'}}})
    for key in (EDITED, PROBE_KEY, REPEAT_KEY):
        t(f'notice preview {key}', lena, 'POST', '/api/workspace/actions/notify/preview', {'action': NEW_ORDER['name'], 'key': {'order_id': key}})
    t('notice test', lena, 'POST', '/api/workspace/actions/notify/test', {'action': NEW_ORDER['name'], 'key': {'order_id': EDITED}})
    # the undos: of each approved delete and of the create (lena), of the edit (her token); bob approves each at once
    records = {r['key'].get('order_id'): r for r in _json(raw(bob, 'GET', '/api/workspace/actions/' + quote(DROP['name']))).get('records', []) if r['state'] == 'approved'}
    for key in DELETED:
        review(f'undo delete {key}', t(f'undo delete {key}', lena, 'POST', '/api/workspace/actions/undo', {'id': (records.get(key) or {}).get('id', 0), 'reason': 'not twice after all'})[1])
    review('undo create', t('undo create', lena, 'POST', '/api/workspace/actions/undo', {'id': again.get('record'), 'reason': 'not needed'})[1])
    review('agent undo edit', t('agent undo edit', None, 'POST', '/api/workspace/actions/undo', {'id': edit.get('record'), 'reason': 'wrong price', 'profile': 'desk'}, token=token)[1])
    for action in TRACE_ACTIONS:
        view_of(action['name'])
    settled(out)   # an e-mail of an approved run, sent again (a test is not)
    sent_by = [(action['name'], d['id']) for action in (NEW_ORDER, DROP, SET_AMOUNT, RENAME)
               for run in must(ann.get('/api/workspace/actions/' + quote(action['name'])), 'action page')['notify']['runs'] if not run.get('test')
               for d in run.get('deliveries', []) if d['can_resend']]   # a row-limited reader is shown no counts of what a run reached (counts_readable): ann, whom no rule limits, sends one again
    t('notice resend', lena, 'POST', '/api/workspace/actions/notify/resend', {'delivery': sent_by[0][1] if sent_by else '1.1'})   # hers: nothing to send of those she is not shown
    if sent_by:
        must(ann.post('/api/workspace/actions/notify/resend', {'delivery': sent_by[0][1]}), 'notice resend')
    # a batch (action_batches): Set amount over her orders but the one a hidden row repeats in key_repeat, in each mode, its replay, her own approval refused,
    # bob's; the undo of it, withdrawn; her token's batch of one order, which bob rejects
    batch = {'action': SET_AMOUNT['name'], 'object_set': {'type': 'order', 'filters': [{'field': 'order_id', 'op': 'ne', 'value': REPEAT_KEY}]}, 'params': {'amount': '1750'},
             'reason': 'repriced', 'mode': 'each', 'idempotency_key': 'trace'}
    _, batched = t('batch', lena, 'POST', '/api/workspace/actions/batch', batch)
    batched = batched if isinstance(batched, dict) else {}
    t('batch replay', lena, 'POST', '/api/workspace/actions/batch', batch)
    t('batch decide own', lena, 'POST', '/api/workspace/actions/batch/decide', {'id': batched.get('id'), 'decision': 'approve'})
    raw(bob, 'POST', '/api/workspace/actions/batch/decide', {'id': batched.get('id'), 'decision': 'approve'})
    _, unbatched = t('batch undo', lena, 'POST', '/api/workspace/actions/batch/undo', {'id': batched.get('id'), 'reason': 'back again'})
    t('batch undo withdraw', lena, 'POST', '/api/workspace/actions/batch/withdraw', {'id': (unbatched if isinstance(unbatched, dict) else {}).get('id')})
    _, agent_batch = t('batch token', None, 'POST', '/api/workspace/actions/batch', {**batch, 'object_set': {'type': 'order', 'filters': [{'field': 'order_id', 'op': 'eq', 'value': EDITED}]},
                                                                                   'params': {'amount': '1800'}, 'mode': 'all', 'idempotency_key': None, 'profile': 'desk'}, token=token)
    raw(bob, 'POST', '/api/workspace/actions/batch/decide', {'id': (agent_batch if isinstance(agent_batch, dict) else {}).get('id'), 'decision': 'reject', 'note': REVIEW_NOTE})
    view_of(SET_AMOUNT['name'])
    # her token: an agent's request to create, and the MCP tools that write, with the probe values; an outside tool through the fake server
    t('agent request', None, 'POST', '/api/workspace/agent-requests', {'action': NEW_ORDER['name'], 'key': {'order_id': PROBE_KEY}, 'params': NEW_PARAMS, 'reason': 'agent', 'profile': 'desk'}, token=token)
    t('agent request v1', None, 'POST', '/api/v1/actions/request', {'action': NEW_ORDER['name'], 'key': {'order_id': PROBE_KEY}, 'params': NEW_PARAMS, 'reason': 'agent v1', 'profile': 'desk'}, token=token)
    service = mcp_server.LocalService(base, token=token)
    tool_calls = {'request_action': {'action': SET_AMOUNT['name'], 'key': {'order_id': 'O0148'}, 'params': {'amount': PROBE_AMOUNT}, 'reason': 'agent', 'profile': 'desk'},
                  'ask': {'question': OUTSIDE_QUESTION, 'profile': 'outside'}, 'call_function': {'function': 'valid_amounts', 'profile': 'desk'}, 'action_request_status': {}}
    for tool in mcp_server.TOOLS:   # the early screen's tools that write: refused to her token in every state
        if not tool['annotations']['readOnlyHint'] and tool['name'] not in tool_calls:
            tool_calls[tool['name']] = early_arguments(tool)
    for name, arguments in tool_calls.items():
        reply = mcp_server.handle({'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call', 'params': {'name': name, 'arguments': arguments}}, service)
        t.keep(f'mcp {name}', reply)
        t.steps.append(('mcp', 'tools/call', name, 'error' if (reply.get('result') or {}).get('isError') or 'error' in reply else 'ok'))
    t('ask outside', lena, 'POST', '/api/workspace/ask', {'question': OUTSIDE_QUESTION, 'profile': 'outside'})
    t('ask outside token', None, 'POST', '/api/workspace/ask', {'question': OUTSIDE_QUESTION, 'profile': 'outside'}, token=token)
    t('outside calls', lena, 'GET', '/api/workspace/outside-calls')
    # rules and documents: a rule item on the probe term, the drafter naming it, her own document
    docs = get('/api/workspace/documents').get('documents', [])
    rules = next(d for d in docs if d.get('name') == RULES_DOC[0])
    passages = get('/api/workspace/documents/' + quote(rules['id'], safe='')).get('passages', [])
    said = 'A paid order is shipped within five working days'
    probe_rule = {'document': rules['id'], 'passage': next((p['id'] for p in passages if said in p['text']), 'x'), 'quote': said, 'vocabulary': 'order_term', 'kind': 'state',
                  'when': {'all': [{'form': 'value', 'term': PROBE_TERM, 'equals': '1'}]}, 'then': [{'form': 'set', 'term': 'shipped', 'to': '1'}]}
    t('rule item', lena, 'POST', '/api/workspace/rule-items', probe_rule)
    _, ok_rule = t('rule item visible', lena, 'POST', '/api/workspace/rule-items', {**probe_rule, 'when': {'all': [{'form': 'value', 'term': 'status', 'equals': 'paid'}]}})
    ok_rule = ok_rule if isinstance(ok_rule, dict) else {}
    t('rule item confirm', lena, 'POST', '/api/workspace/rule-items/confirm', {'id': ok_rule.get('id'), 'version': ok_rule.get('version'), 'answered': []})
    t('rule item choose', lena, 'POST', '/api/workspace/rule-items/choose', {'id': ok_rule.get('id'), 'version': ok_rule.get('version'), 'reading': 0})
    t('rule draft', lena, 'POST', '/api/workspace/rule-items/draft', {'document': rules['id'], 'clauses': ['1.1', '1.2'], 'vocabulary': 'order_term'})
    t('change walk', lena, 'POST', '/api/workspace/change-walk', csv_part(RULES_DOC[0], RULES_DOC[1] + f'\n1.3 An order above {PROBE_AMOUNT} is reviewed.\n'))
    t('questions rule', lena, 'POST', '/api/workspace/questions-queue/rule', {'id': 'nothing', 'option': 'a', 'reason': 'x'})
    _, doc = t('document', lena, 'POST', '/api/workspace/documents/upload', csv_part('lena-notes.md', '# Notes\n\nA probe order is checked twice.\n'))
    doc = doc if isinstance(doc, dict) else {}
    t('document confirm', lena, 'POST', '/api/workspace/documents/confirm', {'id': doc.get('id'), 'version': doc.get('version')})
    t('document send back', lena, 'POST', '/api/workspace/documents/send-back', {'id': doc.get('id'), 'version': doc.get('version'), 'reason': 'not ready'})
    t('document remove', lena, 'POST', '/api/workspace/documents/remove', {'id': doc.get('id'), 'version': doc.get('version'), 'reason': 'not needed'})
    # groups on object types (type_groups): she puts the order type in a group of her own and renames it; a group grants nothing
    _, group = t('type group', lena, 'POST', '/api/workspace/type-groups', {'name': 'Lena desk', 'types': ['order']})
    lena_group = next((g.get('id') for g in (group.get('groups') or []) if g.get('name') == 'Lena desk'), 0) if isinstance(group, dict) else 0
    t('type group rename', lena, 'POST', '/api/workspace/type-groups', {'group': lena_group, 'new_name': 'Lena desk two'})
    # value types (shared_definitions): she puts one forward, edits it, tries to confirm her own (refused), and deletes it
    _, code = t('value type', lena, 'POST', '/api/workspace/shared', {**CUSTOMER_CODE, 'english_name': 'LenaCode', 'name': 'Lena code'})
    code = code if isinstance(code, dict) else {}
    _, code = t('value type update', lena, 'POST', '/api/workspace/shared/update', {'id': code.get('id'), 'version': code.get('version'), 'name': 'Lena code two'})
    code = code if isinstance(code, dict) else {}
    t('value type confirm', lena, 'POST', '/api/workspace/shared/confirm', {'id': code.get('id'), 'version': code.get('version')})
    t('value type delete', lena, 'POST', '/api/workspace/shared/delete', {'id': code.get('id'), 'version': code.get('version')})
    # measures (measures): she puts one forward on the orders she reads, edits it, tries to confirm it (refused: a row rule limits her), and deletes it
    _, made = t('measure', lena, 'POST', '/api/workspace/measures', {**VALID_AMOUNT, 'english_name': 'LenaAmount', 'name': 'Lena amount'})
    made = made if isinstance(made, dict) else {}
    _, made = t('measure update', lena, 'POST', '/api/workspace/measures/update', {'id': made.get('id'), 'version': made.get('version'), 'description': 'mine'})
    made = made if isinstance(made, dict) else {}
    t('measure confirm', lena, 'POST', '/api/workspace/measures/confirm', {'id': made.get('id'), 'version': made.get('version')})
    t('measure delete', lena, 'POST', '/api/workspace/measures/delete', {'id': made.get('id'), 'version': made.get('version')})
    # profiles, links, functions, the assistant
    t('profile', lena, 'POST', '/api/workspace/profiles', LENA_PROFILE)
    prof = lambda: get('/api/workspace/profiles/' + LENA_PROFILE['english_name'])
    t('profile update', lena, 'POST', '/api/workspace/profiles/update', {'id': LENA_PROFILE['english_name'], 'version': prof().get('version'), 'name': 'Lena desk two'})
    t('profile skills', lena, 'POST', '/api/workspace/profiles/skills', {'profile': LENA_PROFILE['english_name'], 'version': prof().get('version'), 'files': SKILL_FILES})
    t('profile skills delete', lena, 'POST', '/api/workspace/profiles/skills/delete', {'profile': LENA_PROFILE['english_name'], 'version': prof().get('version'), 'name': 'order-desk'})
    t('profile confirm', lena, 'POST', '/api/workspace/profiles/confirm', {'id': LENA_PROFILE['english_name'], 'version': prof().get('version')})
    _, link = t('profile link', lena, 'POST', '/api/workspace/profile-links', {'profile': 'desk', 'readers': [ids['vera']], 'days': 1})
    t('profile link revoke', lena, 'POST', '/api/workspace/profile-links/revoke', {'link': (link.get('link') or {}).get('id') if isinstance(link, dict) else 0})
    # library skills (skill_library): she puts one forward, edits it, tries to confirm her own (refused), runs a personal one that reads what she may read, and tries to decide a request
    _, skill = t('skill', lena, 'POST', '/api/workspace/skills', LENA_SKILL)
    skill = skill if isinstance(skill, dict) else {}
    _, skill = t('skill update', lena, 'POST', '/api/workspace/skills/update', {**LENA_SKILL, 'id': skill.get('id'), 'version': skill.get('version'), 'policy': 'ask'})
    skill = skill if isinstance(skill, dict) else {}
    t('skill confirm', lena, 'POST', '/api/workspace/skills/confirm', {'id': skill.get('id'), 'version': skill.get('version')})
    t('skill personal', lena, 'POST', '/api/workspace/skills', LENA_MINE)
    t('skill run', lena, 'POST', '/api/workspace/skills/run', {'skill': '~lena-mine'})
    t('skill decide', lena, 'POST', '/api/workspace/skills/decide', {'request': 1, 'decision': 'approve'})
    # memory items (memory_items): she turns hers off and on, proposes from a thread that holds no answer of hers (refused), edits the note and the figure, and decides them
    _, own = t('memory thread', lena, 'POST', '/api/workspace/ask', {'question': QUESTION, 'thread': 'new'})   # her own thread: a note proposed from it is hers to read (scoped to her rule)
    _, hers = t('memory propose own', lena, 'POST', '/api/workspace/memory/propose', {'thread': (own.get('thread') or {}).get('id', 1) if isinstance(own, dict) else 1})
    get('/api/workspace/memory')   # what she reads of it now
    t('memory switch off', lena, 'POST', '/api/workspace/memory/switch', {'on': False})
    t('memory switch on', lena, 'POST', '/api/workspace/memory/switch', {'on': True})
    t('memory propose', lena, 'POST', '/api/workspace/memory/propose', {'thread': 1})
    for number in (1, 2, 3):   # the note, the figure and the held one
        t(f'memory edit {number}', lena, 'POST', '/api/workspace/memory/edit', {'id': number, 'version': get(f'/api/workspace/memory/{number}').get('version', 1), 'text': 'Lena wrote this note.'})
        t(f'memory decide {number}', lena, 'POST', '/api/workspace/memory/decide', {'id': number, 'version': get(f'/api/workspace/memory/{number}').get('version', 1), 'decision': 'reject'})
    t('function', lena, 'POST', '/api/workspace/functions', LENA_FUNCTION)
    fn = lambda: get('/api/workspace/functions/' + LENA_FUNCTION['english_name'])
    t('function update', lena, 'POST', '/api/workspace/functions/update', {**LENA_FUNCTION, 'id': LENA_FUNCTION['english_name'], 'version': fn().get('version'), 'name': 'Lena amounts two'})
    listed = get(f'/api/workspace/editors?kind=function&id={LENA_FUNCTION["english_name"]}')   # who may edit her function (rights): she names bob
    t('function editors', lena, 'POST', '/api/workspace/editors', {'kind': 'function', 'id': LENA_FUNCTION['english_name'], 'version': listed.get('version', 0), 'people': [ids['bob']], 'roles': []})
    t('function confirm', lena, 'POST', '/api/workspace/functions/confirm', {'id': LENA_FUNCTION['english_name'], 'version': fn().get('version')})
    t('function debug', lena, 'POST', '/api/workspace/functions/debug', {'id': LENA_FUNCTION['english_name'], 'code': LENA_FUNCTION['code']})
    _, turn = t('assistant', lena, 'POST', '/api/workspace/assistant/turns', {'mode': 'pipeline', 'message': f'Copy the orders above {PROBE_AMOUNT}', 'scope': {}})
    turn_id = turn.get('id', 1) if isinstance(turn, dict) else 1
    t('assistant outcome', lena, 'POST', f'/api/workspace/assistant/turns/{turn_id}/outcome', {'outcome': 'kept'})
    t('assistant delete', lena, 'POST', f'/api/workspace/assistant/turns/{turn_id}/delete', {})
    # boards, pages, watches, notices; a checked number on her board card and on her own answer
    _, board = t('board', lena, 'POST', '/api/workspace/dashboards', LENA_BOARD)
    board = board if isinstance(board, dict) else {}
    t('board data', lena, 'POST', '/api/workspace/dashboards/data', {'id': board.get('id')})
    t('board update', lena, 'POST', '/api/workspace/dashboards/update', {**LENA_BOARD, 'id': board.get('id'), 'version': board.get('version'), 'name': 'Lena board two'})
    t('board draft', lena, 'POST', '/api/workspace/dashboards/draft', {'sentence': f'Orders of {LONE["customer_id"]} above {PROBE_AMOUNT}'})
    t('checked', lena, 'POST', '/api/workspace/checked', {'board': board.get('id'), 'component': 'n', 'note': 'counted by hand', 'trusted': 5})
    _, asked = t('ask', lena, 'POST', '/api/workspace/ask', {'question': QUESTION})
    t('checked answer', lena, 'POST', '/api/workspace/checked', {'question': asked.get('id') if isinstance(asked, dict) else 0, 'trusted': 5, 'note': 'counted by hand'})
    _, chat = t('board chat start', lena, 'POST', '/api/workspace/dashboards/chat/start', {'question_id': asked.get('id') if isinstance(asked, dict) else 0})
    chat = chat if isinstance(chat, dict) else {}
    t('board chat propose', lena, 'POST', '/api/workspace/dashboards/chat/propose', {'spec': chat.get('spec') or LENA_BOARD['spec'], 'title': chat.get('title') or 'Board', 'marked': [], 'message': 'Add the order count'})
    t('board chat apply', lena, 'POST', '/api/workspace/dashboards/chat/apply', {'spec': chat.get('spec') or LENA_BOARD['spec'], 'title': chat.get('title') or 'Board', 'marked': [],
                                                                                'change': {'op': 'rename_board', 'title': 'Renamed board'}})
    t('board delete', lena, 'POST', '/api/workspace/dashboards/delete', {'id': board.get('id')})
    _, pg = t('page', lena, 'POST', '/api/workspace/pages', LENA_PAGE)
    pg = pg if isinstance(pg, dict) else {}
    t('page update', lena, 'POST', '/api/workspace/pages/update', {**LENA_PAGE, 'id': pg.get('id'), 'version': pg.get('version'), 'name': 'Lena page two'})
    t('page submit', lena, 'POST', '/api/workspace/pages/submit', {'page': pg.get('id'), 'component': 'one', 'action': SET_AMOUNT['name'], 'key': {'order_id': 'O0148'}, 'params': {'amount': '600'}})
    t('page delete', lena, 'POST', '/api/workspace/pages/delete', {'id': pg.get('id')})
    watch = {'name': 'Lena watch', 'type': 'customer', 'measure': 'derived:order_count', 'fn': 'sum', 'when': {'op': 'gt', 'value': 0}, 'channel': 'both', 'recipients': [ids['lena']]}
    _, made_watch = t('watch', lena, 'POST', '/api/workspace/watches', watch)
    watch_id = made_watch.get('id') if isinstance(made_watch, dict) else 0
    t('watch update', lena, 'POST', '/api/workspace/watches/update', {**watch, 'id': watch_id, 'version': made_watch.get('version') if isinstance(made_watch, dict) else 1, 'name': 'Lena watch two'})
    t('watch run', lena, 'POST', '/api/workspace/watches/run', {'id': watch_id})
    t('watch subscribe', lena, 'POST', '/api/workspace/watches/subscribe', {'id': 1, 'on': True})
    t('watch delete', lena, 'POST', '/api/workspace/watches/delete', {'id': watch_id})
    # pipelines, sources, schedules, the library, a thread of her own
    mine_pipe = {'name': 'lena_copy', 'description': '', 'spec': {'steps': [{'id': 'c', 'type': 'input', 'dataset': 'customers'},
                                                                          {'id': 'out', 'type': 'output', 'from': 'c', 'name': 'lena_copy', 'key': {'columns': ['customer_id']}}]}}
    t('pipeline', lena, 'POST', '/api/workspace/pipelines', mine_pipe)
    pipe = lambda: get('/api/workspace/pipelines/lena_copy')
    t('pipeline update', lena, 'POST', '/api/workspace/pipelines/update', {**mine_pipe, 'id': 'lena_copy', 'version': pipe().get('version'), 'description': 'kept'})
    t('pipeline confirm', lena, 'POST', '/api/workspace/pipelines/confirm', {'id': 'lena_copy', 'version': pipe().get('version'), 'seen': {'inputs': pipe().get('inputs_now')}})
    orders_pipe = {'steps': [{'id': 'o', 'type': 'input', 'dataset': 'orders'}, {'id': 'out', 'type': 'output', 'from': 'o', 'name': 'order_copy', 'key': {'columns': ['order_id']}}]}
    for step in ('preview', 'summary', 'columns', 'review', 'run', 'format-guess', 'expression/check', 'expression/trial', 'llm/state', 'llm/trial', 'llm/label', 'llm/review',
                 'llm/clear-cache', 'ai/parse', 'ai/draft', 'ai/explain'):
        t('pipeline ' + step, lena, 'POST', '/api/workspace/pipelines/' + step, {'id': 'lena_copy', 'spec': orders_pipe, 'node': 'o', 'step': 'o', 'expression': f'amount > {PROBE_AMOUNT}',
                                                                              'column': 'amount', 'dataset': 'orders', 'examples': ['2026-06-29'], 'text': f'orders above {PROBE_AMOUNT}', 'kind': 'filter',
                                                                              'selected': ['o']})
    for step in ('pull', 'refresh'):
        t('source ' + step, lena, 'POST', '/api/workspace/sources/' + step, {'source': 'nothing', 'table': 'orders', 'dataset': 'orders'})
    _, schedule = t('schedule', lena, 'POST', '/api/workspace/schedules', {'name': 'Lena copy hourly', 'kind': 'pipeline', 'target': 'customer_copy', 'cadence': 'hourly',
                                                                          'minute': 0, 'tz': 'UTC'})
    schedule = schedule if isinstance(schedule, dict) else {}
    t('schedule update', lena, 'POST', '/api/workspace/schedules/update', {'id': schedule.get('id'), 'enabled': True})
    t('library import', lena, 'POST', '/api/ontology/library/import', {'id': 'cosmic-coffee'})
    _, thread = t('thread', lena, 'POST', '/api/workspace/ask', {'question': QUESTION, 'thread': 'new'})
    asked_id = asked.get('id') if isinstance(asked, dict) else 0   # a scheduled question of hers (ask_schedules): made, changed, paused, resumed, left and deleted
    _, ask_schedule = t('ask schedule', lena, 'POST', '/api/workspace/ask-schedules', {'kind': 'question', 'target': asked_id, 'cadence': 'hourly', 'minute': 0, 'tz': 'UTC', 'channel': 'in_app'})
    ask_schedule = ask_schedule if isinstance(ask_schedule, dict) else {}
    t('ask schedule update', lena, 'POST', '/api/workspace/ask-schedules/update', {'id': ask_schedule.get('id'), 'version': ask_schedule.get('version'), 'name': 'Lena asked', 'cadence': 'daily', 'time': '07:00', 'tz': 'UTC'})
    t('ask schedule pause', lena, 'POST', '/api/workspace/ask-schedules/pause', {'id': ask_schedule.get('id')})
    t('ask schedule resume', lena, 'POST', '/api/workspace/ask-schedules/resume', {'id': ask_schedule.get('id')})
    t('ask schedule subscribe', lena, 'POST', '/api/workspace/ask-schedules/subscribe', {'id': ask_schedule.get('id'), 'on': False})
    t('ask schedule delete', lena, 'POST', '/api/workspace/ask-schedules/delete', {'id': ask_schedule.get('id')})
    _, report = t('report template', lena, 'POST', '/api/workspace/report-templates', {'name': 'Lena report', 'scope': 'everyone', 'sections': [{'heading': 'Orders', 'query': 'SELECT count(o) FROM (o:Order)'}]})   # a report template (report_templates): made, changed, run and deleted
    report = report if isinstance(report, dict) else {}
    t('report template update', lena, 'POST', '/api/workspace/report-templates/update', {'id': report.get('id'), 'version': report.get('version'), 'name': 'Lena report 2', 'scope': 'everyone', 'sections': [{'heading': 'Orders', 'query': 'SELECT count(o) FROM (o:Order)'}]})
    t('report template run', lena, 'POST', '/api/workspace/report-templates/run', {'id': report.get('id')})
    t('report template delete', lena, 'POST', '/api/workspace/report-templates/delete', {'id': report.get('id')})
    t('thread delete', lena, 'POST', '/api/workspace/ask/threads/delete', {'id': (thread.get('thread') or {}).get('id') if isinstance(thread, dict) else 0})
    t('tally', lena, 'GET', '/api/workspace/ask/tally')
    t('privacy', lena, 'POST', '/api/workspace/types/privacy', {'id': 'order', 'column': 'order_date', 'hide_values': True})   # last: a don't-send mark changes what later asks send
    # the routes that refuse every limited reader: an admin's, the early screen's, and those for a builder no rule limits; as her and as her token
    for path in refusing_paths():
        t('refused ' + path, lena, 'POST', path, {'document': rules['id'], 'cases': 'orders', 'records': 'orders', 'question': QUESTION, 'id': 1})
        t('refused token ' + path, None, 'POST', path, {'document': rules['id'], 'cases': 'orders', 'records': 'orders', 'question': QUESTION, 'id': 1}, token=token)
    # then ann runs the watches, and the schedule lena made runs
    for w in _json(raw(ann, 'GET', '/api/workspace/watches')).get('watches', []):
        raw(ann, 'POST', '/api/workspace/watches/run', {'id': w['id']})
    runs = server.run_schedules(datetime.now(timezone.utc) + timedelta(hours=2))
    t.keep('schedule runs', [{k: v for k, v in r.items() if not k.endswith('_ms')} for r in runs])
    t('schedule runs seen', lena, 'GET', f'/api/workspace/schedules/{schedule.get("id")}/runs')
    t('schedule delete', lena, 'POST', '/api/workspace/schedules/delete', {'id': schedule.get('id')})
    t('dataset delete', lena, 'POST', '/api/workspace/datasets/delete', {'name': 'notes'})
    # what she is told in the end: her notices, her e-mails, her token's log as she reads it, her records; and vera's notices and e-mails
    _, notices = t('notices', lena, 'GET', '/api/workspace/notices')
    t('notices read', lena, 'POST', '/api/workspace/notices/read', {'ids': [n['id'] for n in (notices.get('notices') or [])][:3]} if isinstance(notices, dict) else {})
    t.keep('mails', mails(out, ids['lena']))
    t('agent log', lena, 'GET', '/api/workspace/agent-requests')
    t('agent log token', None, 'GET', '/api/workspace/agent-requests', token=token)
    for action in TRACE_ACTIONS:
        view_of(action['name'])
    t('queue end', lena, 'GET', '/api/workspace/queue')
    t('watches end', lena, 'GET', '/api/workspace/watches')
    vera_seen['trace notices'] = (lambda s: (s[0], normalised(s[1])))(raw(team['vera'], 'GET', '/api/workspace/notices'))
    vera_seen['trace mails'] = (0, normalised(json.dumps(mails(out, ids['vera']), ensure_ascii=False)))
    t('token revoke', lena, 'POST', '/api/auth/tokens/revoke', {'id': made.get('id')})
    t('password', lena, 'POST', '/api/auth/password', {'current': GOOD, 'new': GOOD + ' again'})
    t('logout', lena, 'POST', '/api/auth/logout', {})
    t.keep('model input', [json.loads(c) for c in model.calls[model_from:]])
    t.keep('outside input', [c['params'] for c in fake.calls()[outside_from:]])
    settled(out)
    t.keep('writeback received', [{'method': r['method'], 'path': r['path'], 'body': r['body'].decode('utf-8')} for r in fake.hook.requests])
    return t.steps


def settled(out: Path, within: float = 15.0) -> None:
    """Until the service's senders have dealt with every queued write-back (tests/test_writeback.py WritebackCase.settled) and e-mail (notice_email)."""
    end = time.monotonic() + within
    while time.monotonic() < end:
        conn = sqlite3.connect(out / 'workspace.sqlite')
        try:
            left = 0
            for query in ("SELECT COUNT(*) FROM writeback_send WHERE state IN ('queued', 'sending')", "SELECT COUNT(*) FROM notify_delivery WHERE outcome IN ('queued', 'sending')"):
                try:
                    left += conn.execute(query).fetchone()[0]
                except sqlite3.OperationalError:   # not made yet
                    pass
        finally:
            conn.close()
        if not left:
            return
        time.sleep(0.02)
    raise AssertionError('a write-back or an e-mail is still queued')


def alternatives(pattern: str) -> list[str]:
    """Every path a route pattern of the role table names, one per alternative: '/a(/(b|c))?' -> ['/a', '/a/b', '/a/c']; a run of digits ([0-9]+) is 1."""
    import re._parser as parser
    from re._constants import BRANCH as _BRANCH, IN, LITERAL as _LITERAL, MAX_REPEAT, SUBPATTERN
    def walk(items) -> list[str]:
        out = ['']
        for op, arg in items:
            if op is _LITERAL:
                got = [chr(arg)]
            elif op is SUBPATTERN:
                got = walk(arg[-1])
            elif op is _BRANCH:
                got = [s for branch in arg[1] for s in walk(branch)]
            elif op is MAX_REPEAT and arg[0] == 0 and arg[1] == 1:
                got = ['', *walk(arg[2])]
            elif op is MAX_REPEAT and arg[2][0][0] is IN:
                got = ['1']
            else:
                raise ValueError(f'{pattern}: {op}')
            out = [a + b for a in out for b in got]
        return out
    return walk(parser.parse(pattern))


# POST routes a builder may call that refuse, before anything is read, every person a type list, a row rule or a column rule limits (and their tokens): each
# works over every type and row, so it is for a builder no rule limits.
REFUSES_LIMITED = {
    '/api/workspace/case-check/run': 'a case check reads every type and row (case_check)',
    '/api/workspace/case-sets/draft': 'the case drafter checks the set it drafts over every type and row (case_drafter)',
    '/api/workspace/case-templates(/(update|confirm))?': 'a lab template maps cases checked over every type and row (case_template)',
    '/api/workspace/needed(/(update|delete|confirm|run))?': 'the questions to answer are asked over every row and type (needed_questions)',
}


def refuses_every_limited_reader(pattern: str) -> bool:
    """An admin's route, the early screen's, or one for a builder no rule limits: refused to every person from whom anything is kept, and to their tokens."""
    return pattern in REFUSES_LIMITED or next(role for m, p, role in access.ROUTES if m == 'POST' and p == pattern) in ('admin', access.UNLIMITED)


def refusing_paths() -> list[str]:
    return [a for m, p, _ in access.ROUTES if m == 'POST' and refuses_every_limited_reader(p) for a in alternatives(p)]


def differences(variant: str, reader: str) -> dict:
    """{route key: {JSON path: (value here, value there)}} for every path that differs between the variant and the state it is compared with, as this reader,
    the allowed ones left out."""
    plain, other = readout(VARIANTS[variant][0])[reader], readout(variant)[reader]
    found = {}
    for key in dict.fromkeys([*plain, *other]):
        if carries_less(variant, key, plain.get(key), other.get(key)):
            continue
        paths = {p: v for p, v in compared(key, plain.get(key), other.get(key)).items() if not allowed(variant, key, p, v) and not withheld(variant, key, p, v)}
        if paths:
            found[key] = paths
    return found


def all_paths(a, b) -> dict:
    """Every differing path of two responses (status, body): 'status', '$...' paths into JSON (into JSON held in a string too, marked <json>), or 'body'."""
    if a is None or b is None or a[0] != b[0]:
        return {} if a == b else {'status': (a and a[0], b and b[0])}
    if a[1] == b[1]:
        return {}
    try:
        x, y = json.loads(a[1]), json.loads(b[1])
    except ValueError:
        return {'body': (a[1][:200], b[1][:200])}
    return _paths(x, y, '$')


def _paths(x, y, at) -> dict:
    out = {}
    if isinstance(x, dict) and isinstance(y, dict):
        if list(x) != list(y) and set(x) == set(y):
            out[f'{at} (key order)'] = (list(x), list(y))
        for k in dict.fromkeys([*x, *y]):
            if k in x and k in y:
                out.update(_paths(x[k], y[k], f'{at}.{k}'))
            else:
                out[f'{at}.{k}'] = (x.get(k, '<absent>'), y.get(k, '<absent>'))
    elif isinstance(x, list) and isinstance(y, list):
        if len(x) != len(y):
            out[f'{at} (length)'] = (len(x), len(y))
        for i, (p, q) in enumerate(zip(x, y)):
            out.update(_paths(p, q, f'{at}[{i}]'))
    elif isinstance(x, str) and isinstance(y, str) and x != y and x.lstrip()[:1] in '{[' and y.lstrip()[:1] in '{[':
        try:
            out.update(_paths(json.loads(x), json.loads(y), at + '<json>'))
        except ValueError:
            out[at] = (x, y)
    elif x != y or type(x) is not type(y):
        out[at] = (x, y)
    return out


class RouteListTests(unittest.TestCase):
    def test_every_read_route_is_run_twice_or_exempt_with_a_reason(self):
        called = [(m, p.split('?')[0]) for m, p, _ in CALLS]
        missing = [(m, p) for m, p in read_routes() if (m, p) not in EXEMPT_ROUTES
                   and not any(cm == m and re.fullmatch(p, cp.replace('{doc}', 'document%3Ax').replace('{q}', '1').replace('{t}', '1').replace('{board}', '1').replace('{rule}', 'reqrule%3Ax').replace('{run}', '1')) for cm, cp in called)]
        self.assertEqual(missing, [], 'route has no twice-run entry in CALLS, or an exemption with its reason in EXEMPT_ROUTES')
        self.assertTrue(all(isinstance(why, str) and why for why in EXEMPT_ROUTES.values()))

    def test_every_call_is_a_read_route(self):
        routes = read_routes()
        for m, p, _ in CALLS:
            concrete = p.split('?')[0].replace('{doc}', 'document%3Ax').replace('{q}', '1').replace('{t}', '1').replace('{board}', '1').replace('{rule}', 'reqrule%3Ax').replace('{run}', '1')
            self.assertTrue(any(m == rm and re.fullmatch(rp, concrete) for rm, rp in routes), (m, p))

    def test_the_allow_list_sets_aside_only_the_count_of_hidden_types(self):
        key = 'zh GET /api/workspace/types'
        self.assertTrue(allowed('type', key, '$.hidden', (0, 1)))
        self.assertFalse(allowed('row', key, '$.hidden', (0, 1)))   # not in another variant
        self.assertFalse(allowed('type', key, '$.hidden', ([], ['secret'])))   # not a list of names
        self.assertFalse(allowed('type', key, '$.types (length)', (1, 2)))   # nothing else of the body
        self.assertFalse(allowed('type', 'zh GET /api/workspace/types/order', '$.hidden', (0, 1)))
        self.assertTrue(all(a['why'] for a in ALLOWED) and all(k['why'] for k in KNOWN_LEAKS))

    def test_every_dispatcher_branch_has_a_call(self):
        gets = [p for m, p, _ in CALLS if m == 'GET']
        for name, prefix in DISPATCH_PREFIX.items():
            arms, words = dispatcher_shape(name)
            self.assertEqual(arms, DISPATCH_ARMS[name], f'{name} has a branch more or less: add a call for its shape to CALLS, then set DISPATCH_ARMS')
            under = [p for p in gets if p.startswith(prefix)]
            pieces = {w for p in under for w in re.split(r'[/?&=]', p)}
            missing = sorted(w for w in words if w not in pieces and not any(p.split('?')[0] == w or p.startswith(w) for p in under))
            self.assertEqual(missing, [], f'{name}: no call names these path words or query keys')

    def test_every_post_route_is_classed(self):
        posts = [p for m, p, _ in access.ROUTES if m == 'POST']
        self.assertEqual(sorted(set(posts) - set(POST_CLASSES)), [], 'a POST route with no line in POST_CLASSES: run it twice (READ_POSTS and CALLS) or say why not')
        self.assertEqual(sorted(set(POST_CLASSES) - set(posts)), [])
        run = {p for p, why in POST_CLASSES.items() if why.startswith(RUN_TWICE)}
        self.assertEqual({p for p in posts if any(re.fullmatch(p, r) for r in READ_POSTS)}, run)   # each read POST is under a pattern classed RUN, and each such pattern has one
        reasons = sorted(p for p, why in POST_CLASSES.items() if not why.startswith((RUN_TWICE, TRACE)))
        self.assertEqual(reasons, sorted(p for p in posts if refuses_every_limited_reader(p)), 'a reason stays only for a route that refuses every limited reader')
        self.assertLessEqual(set(REFUSES_LIMITED), set(posts))

    def test_every_read_tool_is_run_twice_or_exempt_with_a_reason(self):
        self.assertEqual(sorted(set(read_tools()) - set(MCP_CALLS) - set(MCP_EXEMPT)), [], 'read MCP tool has no twice-run entry in MCP_CALLS, or an exemption in MCP_EXEMPT')
        self.assertEqual(sorted(set(MCP_CALLS) - set(read_tools())), [])


def known_paths(variant: str, reader: str, key: str) -> set:
    return set().union(*[k['paths'][reader] for k in KNOWN_LEAKS if k['variant'] == variant and reader in k['paths'] and route_of(key) == k['route']])


def _tests(variant: str, reader: str):
    def no_new(self):
        found = {key: {p: v for p, v in paths.items() if p not in known_paths(variant, reader, key)} for key, paths in differences(variant, reader).items()}
        self.assertEqual({k: v for k, v in found.items() if v}, {}, f'{reader} is served something that depends on {HIDDEN_KIND[variant]}')

    tests = {f'test_{variant}_{reader}_no_new_differences': no_new}
    for leak in KNOWN_LEAKS:
        if leak['variant'] != variant or reader not in leak['paths']:
            continue

        def closed(self, leak=leak):
            still = {key: sorted(set(paths) & leak['paths'][reader]) for key, paths in differences(variant, reader).items() if route_of(key) == leak['route']}
            self.assertEqual({k: v for k, v in still.items() if v}, {})

        closed.__doc__ = f'Known leak on main ({HIDDEN_KIND[variant]}): {leak["route"]} {sorted(leak["paths"][reader])}: {leak["why"]}'
        name = re.sub(r'[^a-z0-9]+', '_', leak['route'].split(' ', 1)[1].lower()).strip('_')
        tests[f'test_{variant}_{reader}_{name}_leak_closed'] = unittest.expectedFailure(closed)
    return tests


class WriteTraceTests(unittest.TestCase):
    """The write trace reaches what it says it does, in every trace state."""

    def steps(self, world: str) -> list:
        return readout(world)['trace steps']

    def test_every_post_path_a_limited_reader_may_call_is_traced_or_run_twice(self):
        for world in TRACE_WORLDS:
            called = {(who, path) for who, method, path, _ in self.steps(world) if method == 'POST'}
            for pattern, why in POST_CLASSES.items():
                if refuses_every_limited_reader(pattern):
                    continue
                for path in alternatives(pattern):
                    self.assertTrue(any(re.fullmatch(r, path) for r in READ_POSTS) or any((who, path) in called for who in ('lena', 'token')), (world, pattern, path))

    def test_every_refusing_post_path_refuses_lena_and_her_token_alike_in_every_state(self):
        paths = refusing_paths()
        self.assertGreater(len(paths), 40)
        statuses = {}
        for world in TRACE_WORLDS:
            for path in paths:
                for who in ('lena', 'token'):
                    found = [s for w, m, p, s in self.steps(world) if (w, m, p) == (who, 'POST', path)]
                    self.assertTrue(found and all(s >= 400 for s in found), (world, who, path, found))
                    self.assertEqual(statuses.setdefault((who, path), found), found, (world, who, path))

    def test_every_mcp_tool_that_writes_is_called_by_her_token_and_the_early_ones_refuse(self):
        writing = [t['name'] for t in mcp_server.TOOLS if not t['annotations']['readOnlyHint']]   # ask and call_function are run twice too (MCP_CALLS)
        self.assertIn('request_action', writing)
        for world in TRACE_WORLDS:
            called = {name: outcome for who, _, name, outcome in self.steps(world) if who == 'mcp'}
            self.assertEqual(sorted(set(writing) - set(called)), [], world)
            early = [n for n in writing if n not in mcp_server.AGENT_ACTION_TOOLS and n not in mcp_server.READ_TOOLS]
            self.assertGreater(len(early), 10)
            self.assertEqual([n for n in early if called[n] != 'error'], [], world)   # the early screen's: refused

    def test_each_base_star_flips_what_its_variant_flips(self):
        """base* is built with the real _flag through the same write: the same elements in the same states, causes and vias as its variant; the elements the
        variant's hidden rows flip themselves are SELF_FLIPPED's, and only those."""
        for variant, star in STARRED.items():
            self.assertEqual(readout(star)['states'], readout(variant)['states'], variant)
            own = tuple(e for e, (_, _, via) in readout(variant)['states'].items() if via == 'self')
            self.assertEqual(own, SELF_FLIPPED.get(variant, ()), variant)

    def test_the_trace_reaches_the_outside_server_the_mails_and_the_write_back(self):
        for world in TRACE_WORLDS:
            kept = {route_of(k): json.loads(v[1]) for k, v in readout(world)['lena'].items() if k.startswith('trace ') and v[0] == 0}
            if world not in ('key_repeat', BASE_STAR):   # there the order type waits for another look, so the outside profile is not asked
                self.assertIn(PROBE_AMOUNT, json.dumps(kept['trace outside input']), world)
            self.assertTrue(kept['trace mails'], world)
            self.assertEqual(len(kept['trace writeback received']), 1, world)
            self.assertTrue(kept['trace model input'], world)

    def test_the_declassified_set_is_written_in_the_accounts_page_and_its_twin(self):
        docs = Path(__file__).resolve().parents[1] / 'docs'
        for name in ('ACCOUNTS.md', 'ACCOUNTS.zh.md'):
            text = (docs / name).read_text(encoding='utf-8')
            self.assertEqual(sorted(k for k in DECLASSIFIED if f'`{k}`' not in text), [], name)


class EveryRouteTwiceTests(unittest.TestCase):
    """Every read route and read MCP tool, as each reader, in a state and in the same state with one thing kept from them."""

    def test_the_early_screen_tools_refuse_every_limited_reader(self):
        early = [n for n in read_tools() if n != 'health' and n not in mcp_server.READ_TOOLS and n not in mcp_server.AGENT_ACTION_TOOLS]   # an agent's own action requests are the team workspace's
        self.assertEqual(len(early), 16)
        for variant in ('base', *VARIANTS):
            for reader in readers_of(variant):
                for name in early:
                    reply = json.loads(readout(variant)[reader][f'mcp {name}'][1])['result']
                    self.assertTrue(reply['isError'], (variant, reader, name))

    def test_a_follow_up_carries_an_earlier_turn_with_its_figures_in_every_state(self):
        """W5 review: the carry must be exercised, or the comparison of the model's input says nothing about it. In every state each reader's own thread
        continued and own conversation followed up carry the turn before with its figures: their count of orders under their row rule, as the state's first
        answer gave it (lena deletes two of hers in the trace states; the first answers are compared between states like every other read)."""
        for variant in ('base', *(v for v in VARIANTS if 'objtype:order' not in readout(v)['states'])):   # key_repeat: the order type waits, nothing is answered
            for reader in readers_of(variant):
                calls = _calls(readout(variant)[reader]['zh model input'])
                carried = [e for c in calls if isinstance(c.get('user'), dict) and c['user'].get('asked') == FOLLOW_QUESTION for e in c['user'].get('earlier', []) if e.get('figures')]
                self.assertGreaterEqual(len(carried), 2, (variant, reader))   # the thread's own turn and the conversation's turn
                first = readout(variant)[reader]['zh POST /api/workspace/ask ' + json.dumps({'question': QUESTION, 'writes': 'steps', 'conversation': 'd2'}, ensure_ascii=False)]
                totals = {f['value'] for e in carried for f in e['figures'] if f['what'] == 'total'}
                self.assertEqual(totals, {json.loads(first[1])['answer']['total']}, (variant, reader))   # the reader's own count in this state, never one with rows kept from them

    def test_the_readers_get_answers_at_all(self):
        seen = readout('base')
        self.assertEqual(seen['vera']['zh GET /api/workspace/types'][0], 200)
        self.assertIn('"order"', seen['vera']['zh GET /api/workspace/types'][1])
        self.assertEqual(seen['lena']['zh GET /api/workspace/pipelines'][0], 200)
        self.assertNotEqual(seen['vera']['zh model input'][1], '')   # the question reached the fake model, so its input is compared
        receipt = json.loads(seen['lena']['zh GET /api/workspace/receipt'][1])   # a row rule limits lena: no check counts worked out on rows kept from her
        self.assertEqual((receipt['checks'], receipt['rows']), (None, None))
        self.assertGreater(receipt['definitions']['type']['confirmed'], 0)   # the rest of the receipt is hers
        for reader in READERS:   # the document question sends the visible document's passage in the base state, over HTTP and MCP; the hidden ones are not there to send
            for key in ('zh model input', 'en model input', 'mcp model input'):
                self.assertIn('shipped within five working days', seen[reader][key][1], (reader, key))
            self.assertIn('document_unconfirmed', readout('doc')['lena']['zh model input'][1] + json.dumps(readout('doc')['lena']['zh POST /api/workspace/ask ' + json.dumps({'question': DECLINE_QUESTION})], ensure_ascii=False))


for _variant, (_, _readers) in VARIANTS.items():
    for _reader in _readers:
        for _name, _fn in _tests(_variant, _reader).items():
            setattr(EveryRouteTwiceTests, _name, _fn)


if __name__ == '__main__':
    unittest.main()


def replies(base: str, method: str, path: str, payload=None, headers=None) -> list[int]:
    """The status of every HTTP response the service writes on one connection for one request, read off the raw socket: a route that answers and then falls
    through to the 404 at the end of the dispatch writes two."""
    import socket
    from urllib.parse import urlsplit
    where = urlsplit(base)
    data = b'' if method == 'GET' else json.dumps(payload or {}).encode()
    head = {'Host': where.netloc, 'Connection': 'close', 'Content-Type': 'application/json', 'Content-Length': str(len(data)), **(headers or {})}
    if method == 'POST':
        head['Origin'] = base
    request = f'{method} {path} HTTP/1.1\r\n' + ''.join(f'{k}: {v}\r\n' for k, v in head.items()) + '\r\n'
    with socket.create_connection((where.hostname, where.port), timeout=60) as sock:
        sock.sendall(request.encode('utf-8') + data)
        got = b''
        while chunk := sock.recv(65536):
            got += chunk
    statuses = []
    while got:
        top, _, rest = got.partition(b'\r\n\r\n')
        lines = top.decode('latin-1').split('\r\n')
        statuses.append(int(lines[0].split()[1]))
        length = next((int(l.split(':', 1)[1]) for l in lines[1:] if l.lower().startswith('content-length:')), len(rest))
        got = rest[length:]
    return statuses


class OneReplyTests(_Harness):
    """Every request gets exactly one response: each route in CALLS, each of the agent-request routes (A16) and the skill routes (A10), as a person and with a token."""

    def test_every_route_writes_exactly_one_response(self):
        with mock.patch.object(accounts, 'SCRYPT_N', 2 ** 10), self.service(gateway=RecordingModel()) as (base, _):
            team = self.people(base, 'ann')
            ann = team['ann']
            cookie = {'Cookie': f'{ann.cookie_name}={ann.cookie}'}
            token = must(ann.post('/api/auth/tokens', {'label': 'one reply', 'scope': 'all'}), 'token')['token']
            fill = {'doc': 'none', 'q': '1', 't': '1', 'board': '1', 'rule': 'none', 'link': '1.x', 'page': '1', 'run': '1'}
            calls = [(m, p.format(**fill), json.loads(json.dumps(b).replace('"{board}"', '1').replace('{link}', '1.x').replace('"{run}"', '1')) if b is not None else None, cookie) for m, p, b in CALLS]
            calls += [('GET', '/api/workspace/agent-requests', None, cookie), ('GET', '/api/workspace/agent-requests/1', None, cookie),
                      ('POST', '/api/workspace/agent-requests', {'action': 'none'}, cookie),
                      ('GET', '/api/workspace/agent-requests', None, {'Authorization': f'Bearer {token}'}),
                      ('POST', '/api/workspace/agent-requests', {'action': 'none'}, {'Authorization': f'Bearer {token}'}),
                      ('POST', '/api/workspace/actions/undo', {'id': 1}, {'Authorization': f'Bearer {token}'})]
            # the POSTs of low-code pages (app_pages, A13) and of outside MCP servers (outside_mcp, A3), as a person and with a token (refused before the body is read)
            for path in ('/api/workspace/pages', '/api/workspace/pages/update', '/api/workspace/pages/delete', '/api/workspace/pages/submit',
                         '/api/workspace/mcp-servers', '/api/workspace/mcp-servers/update', '/api/workspace/mcp-servers/delete', '/api/workspace/mcp-servers/test'):
                calls += [('POST', path, {'name': 'none'}, cookie), ('POST', path, {'name': 'none'}, {'Authorization': f'Bearer {token}'})]
            calls += [('GET', '/api/workspace/outside-calls', None, {'Authorization': f'Bearer {token}'})]
            for path in ('/api/workspace/profiles/skills', '/api/workspace/profiles/skills/delete'):   # A10: a skill imported or deleted, by a person and refused to a token
                calls += [('POST', path, {'profile': 'none', 'version': 1}, cookie), ('POST', path, {'profile': 'none', 'version': 1}, {'Authorization': f'Bearer {token}'})]
            calls += [('POST', '/api/workspace/agent/skill/live', {'pins': FOREIGN_PINS}, {'Authorization': f'Bearer {token}'})]   # A10: a live skill checked with a token
            for thread in (1, 999, 'x'):   # C7: a shared thread deleted, one that is not there, and a body that is not an id, as a person and with a token
                calls += [('POST', '/api/workspace/ask/threads/delete', {'id': thread}, cookie), ('POST', '/api/workspace/ask/threads/delete', {'id': thread}, {'Authorization': f'Bearer {token}'})]
            for method, path, payload, headers in calls:
                statuses = replies(base, method, path, payload, headers)
                self.assertEqual(len(statuses), 1, (method, path, statuses))

    def test_every_handler_the_dispatch_calls_is_followed_by_return(self):
        """The same, read from the source: an `if` whose last statement hands the request to a handler ends with `return`, so nothing after it answers too."""
        lines = Path(inspect.getsourcefile(ontology_server)).read_text(encoding='utf-8').split('\n')
        start = next(i for i, l in enumerate(lines) if l.startswith('        def do_GET('))
        found = []
        for i in range(start, len(lines)):
            opened = re.match(r'^(\s+)if .*:\s*$', lines[i])
            if not opened:
                continue
            body, j = [], i + 1
            while j < len(lines) and (lines[j].startswith(opened.group(1) + ' ') or not lines[j].strip()):
                if lines[j].strip():
                    body.append(lines[j].strip())
                j += 1
            ends_else = j < len(lines) and lines[j].strip().startswith(('else', 'elif'))
            if body and re.match(r'self\.\w+\(', body[-1]) and not body[-1].startswith('self.reply') and 'return' not in body and not ends_else:
                found.append((i + 1, body[-1]))
        self.assertEqual(found, [])


class DayChangeTests(_Harness):
    """The compare must not depend on the calendar day staying the same between the two states (a run that spans midnight)."""

    @staticmethod
    def midnight_between_calls():
        """A `date` whose today() is the next day at every call: the clock striking midnight between any two reads."""
        days = iter(range(1, 400))

        class Flipping(date):
            @classmethod
            def today(cls):
                return date(2026, 1, 1) + timedelta(days=next(days))
        return Flipping

    def skill_text(self, ann):
        status, body = raw(ann, 'GET', '/api/workspace/agent/skill')
        self.assertEqual(status, 200, body)
        return body

    def test_the_skill_pack_carries_the_day_so_a_changing_day_shows_in_the_answer(self):
        with mock.patch.object(accounts, 'SCRYPT_N', 2 ** 10), self.service(gateway=RecordingModel()) as (base, _):
            ann = self.people(base, 'ann')['ann']
            with mock.patch.object(agent_access, 'date', self.midnight_between_calls()):
                self.assertNotEqual(self.skill_text(ann), self.skill_text(ann))   # what a run over midnight would have seen without the pin

    def test_pinned_day_holds_the_skill_pack_still_while_the_clock_changes_day(self):
        with mock.patch.object(accounts, 'SCRYPT_N', 2 ** 10), self.service(gateway=RecordingModel()) as (base, _):
            ann = self.people(base, 'ann')['ann']
            with mock.patch.object(agent_access, 'date', self.midnight_between_calls()), pinned_day():
                first, second = self.skill_text(ann), self.skill_text(ann)
            self.assertEqual(first, second)
            self.assertIn(PINNED_DAY.isoformat(), first)   # the day it says is the pinned one, not masked out of the text


class TimingTests(unittest.TestCase):
    """A step's run time (trace[].ms) is a measurement, not content: the same state read on a slower machine must compare equal, wherever the field appears
    (a fresh ask in steps, a team thread's turn worked out again)."""

    def test_the_same_state_read_with_a_slow_clock_and_a_fast_one_has_no_differences(self):
        def clock(step):
            now, calls = [0.0], [0]

            def monotonic():
                calls[0] += 1
                now[0] += step
                return now[0]
            return types.SimpleNamespace(monotonic=monotonic), calls
        (fast, fast_calls), (slow, slow_calls) = clock(0.001), clock(0.250)
        with mock.patch.object(ask_steps, 'time', fast):
            quick = readout.__wrapped__('base')['lena']
        with mock.patch.object(ask_steps, 'time', slow):
            late = readout.__wrapped__('base')['lena']
        self.assertTrue(fast_calls[0] and slow_calls[0])   # the steps were timed by these clocks: each step 1 ms in one read, 250 ms in the other
        threads = [k for k in quick if '/ask/threads/' in k or ('POST /api/workspace/ask' in k and '"thread"' in k)]
        self.assertTrue(threads)
        found = {k: compared(k, quick.get(k), late.get(k)) for k in dict.fromkeys([*quick, *late])}
        self.assertEqual({k: v for k, v in found.items() if v}, {})
        raw = {k: all_paths(canonical(k, quick.get(k)), canonical(k, late.get(k))) for k in threads}
        self.assertTrue(any(p.endswith('.ms') for paths in raw.values() for p in paths))   # the clocks did make the run times differ

    def test_only_a_whole_number_at_a_steps_trace_ms_is_skipped(self):
        body = lambda x: (200, json.dumps(x))
        key = 'zh GET /api/workspace/ask/threads/1'
        self.assertEqual(compared(key, body({'turns': [{'trace': [{'ms': 1}]}]}), body({'turns': [{'trace': [{'ms': 250}]}]})), {})
        self.assertEqual(compared(key, body({'trace': [{'ms': 1}]}), body({'trace': [{'ms': 9}]})), {})
        self.assertEqual(compared(key, body({'foo': {'ms': 1}}), body({'foo': {'ms': 2}})), {'$.foo.ms': (1, 2)})   # an ms anywhere else still counts
        self.assertEqual(compared(key, body({'trace': [{'ms': 1}]}), body({'trace': [{'ms': 'Secret'}]})), {'$.trace[0].ms': (1, 'Secret')})
        self.assertEqual(compared(key, body({'trace': [{'ms': 1}]}), body({'trace': [{'ms': True}]})), {'$.trace[0].ms': (1, True)})
        self.assertEqual(compared(key, body({'trace': {'ms': 1}}), body({'trace': {'ms': 2}})), {'$.trace.ms': (1, 2)})

