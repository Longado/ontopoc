"""Check D-2, "run every route twice": non-interference on every read route.

What a person is served must not depend on anything they may not see. Each workspace state below is built from scratch through the real service with the same
steps in the same order; a variant only adds one thing kept from the readers: a row their row rule leaves out (and one that also fails the relation check), an
object type they may not open, a builders-only and a waiting document, a pipeline on data they may not see. Then every read route (every GET in access.ROUTES,
the read POSTs a read-only token may make, the two POSTs worked out on a copy) and every read MCP tool is called as each reader, with the same inputs, in both
states; the bodies are compared after normalising only VOLATILE (times) and TIME_ORDERED (one list ordered by a one-second time). What the fake model was sent
while a reader asked is compared the same way; one question sends document passages, and one the model declines, so the refusal is compared too.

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
- The POSTs that preview or try a draft definition (POST_CLASSES, DRAFT) are not run twice; nor is the assistant (no turn is made, so turns/<n> is a 404).
- The dispatcher check reads the source: a branch written another way (a lookup table, a condition on none of parts/url.path/query/first/asked/area) is not
  counted; get_route's own literal paths are held by the role table instead.
- The case check (GET /api/workspace/case-check, and its change-reach) is for a builder no rule limits, so both readers are refused it in every state: its own fail-closed rule (a
  run resting on a rule item the reader cannot see is not shown) is not reached here; tests/test_case_check.py holds the refusal. So is the last drafted case set
  (GET /api/workspace/case-sets, case_drafter), the past sets, the draft's choices, the export into a lab template and the templates (case_template).
- One row rule, one type list, one pair of documents, one pipeline, one fixture; column access and attribute row rules are not varied (a carried figure under a
  column kept from the model: tests/test_ask_follow_ups.py). Documents are hidden only
  from the viewer (a builder reads every document)."""
import base64
import csv
import functools
import hashlib
import inspect
import io
import json
import re
import types
import unittest
import zipfile
from pathlib import Path
from unittest import mock
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request, urlopen

from ontology_poc_generator import access, accounts, mcp_server, ontology_server, rule_items, sources_http, use_layer
from ontology_poc_generator import ask_steps
from ontology_poc_generator.ask_steps import STEPS_SYSTEM_PROMPT
from ontology_poc_generator.recognition import ModelCompletion
from tests import docx_fixture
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
]

# Each variant: the state it is compared with, and the readers it keeps something from (a builder reads every document, so the documents are kept only from vera).
VARIANTS = {'row': ('base', READERS), 'row_broken': ('base', READERS), 'type': ('base', READERS), 'doc': ('base', ('vera',)), 'pipeline': ('type', READERS)}
HIDDEN_KIND = {'row': 'a row outside the reader\'s row rule', 'row_broken': 'a row outside the reader\'s row rule whose customer does not exist (it fails the relation check)', 'type': 'an object type (and its dataset) the reader may not open',
               'doc': 'a builders-only document, a document waiting for confirmation and a builders-only Word file with a figure', 'pipeline': 'a pipeline reading a dataset the reader may not see'}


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
    ('GET', '/api/workspace/profiles/nothing', None),
    ('GET', '/api/workspace/shared', None),   # value types and shared properties (shared_definitions): a type kept from the reader is not named, nor its counts
    ('GET', '/api/workspace/shared/valuetype:CustomerCode', None),
    ('GET', '/api/workspace/shared/valuetype:Nothing', None),
    ('POST', '/api/workspace/shared/reach', {'id': 'valuetype:CustomerCode', 'rules': []}),
    ('GET', '/api/workspace/agent-requests', None),   # agent_requests: the log of agents' action requests, values of rows and columns kept from the reader left out
    ('GET', '/api/workspace/agent-requests/1', None),
    ('GET', '/api/workspace/agent-requests/999', None),
    ('GET', '/api/workspace/mcp-servers', None),   # outside MCP servers (outside_mcp): their tools for a builder, the connection details for an admin only
    ('GET', '/api/workspace/mcp-servers/nothing', None),
    ('GET', '/api/workspace/outside-calls', None),   # the log of outside tool calls: a viewer's own, every line for a builder (inputs only to one no rule limits)
    ('GET', '/api/workspace/profile-links', None),   # agent links (profile_links): the ones shared with the reader, and for a builder every link with its readers and uses
    ('POST', '/api/workspace/ask', {'question': QUESTION, 'link': '{link}'}),   # through the link the profile was published with, to both readers: their own ask through it
    ('GET', '/api/workspace/ask', None),
    ('GET', '/api/workspace/ask/tally', None),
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
    ('GET', '/api/workspace/assistant/turns', None),
    ('GET', '/api/workspace/assistant/turns/1', None),
    ('GET', '/api/workspace/permissions', None),
    ('GET', '/api/users', None),
    ('GET', '/api/users/tokens', None),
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

# Every POST pattern in the role table, classed: RUN (its read members are in READ_POSTS and run twice) or why it is not run twice. A POST route added to the
# table without a line here fails test_every_post_route_is_classed, so a new read POST cannot go unnoticed.
RUN_TWICE = 'run twice'
WRITES = 'writes: changes what is stored (data, definitions, confirmations, records, accounts or settings)'
SESSION = 'signs in or out, or changes one\'s own password or tokens: no workspace content'
EARLY = 'early screen, for an unlimited builder only: refused to every reader from whom anything is kept, so it cannot differ (see the GET runs calls)'
DRAFT = ('also a builder\'s preview or trial of a definition still being written (its input is the draft): reads, but not run twice here; a limit, see the '
         'docstring')
POST_CLASSES = {
    '/api/auth/login': SESSION, '/api/auth/demo': SESSION, '/api/auth/setup': SESSION + ' (the first admin, made with the setup code before any account exists; once one does, it answers 404 to everyone)', '/api/auth/(logout|password)': SESSION, '/api/auth/tokens(/revoke)?': SESSION,
    '/api/workspace/explore/(table|chart)': RUN_TWICE, '/api/workspace/dashboards/data': RUN_TWICE, '/api/workspace/agent/derived': RUN_TWICE, '/api/workspace/ask': RUN_TWICE,
    '/api/workspace/ask/threads/delete': WRITES + ' (a shared thread and its kept answers, deleted by the person who started it or an admin: ask_threads)',
    '/api/workspace/query(/text)?': RUN_TWICE, '/api/workspace/impact': RUN_TWICE, '/api/workspace/receipt': RUN_TWICE, '/api/workspace/agent/skill/live': RUN_TWICE,
    '/api/workspace/dashboards(/(update|delete|preview))?': RUN_TWICE + ' (preview); the others: ' + WRITES,
    '/api/workspace/pages(/(update|delete|submit))?': WRITES + ' (a page made, changed or deleted; submit makes a pending action record through the action\'s own path)',
    '/api/workspace/dashboards/draft': 'a board drafted from one sentence: asks the model at most 3 times, started by a person at the page, and saves nothing (board_drafter): ' + DRAFT,
    '/api/ontology/ask': EARLY,
    '/api/workspace/documents/(upload|confirm|send-back|remove)': WRITES,
    '/api/workspace/rule-items(/(confirm|choose))?': WRITES,
    '/api/workspace/rule-items/draft': WRITES + '; asks the model at most 3 times, started by a person at the page (rule_drafter)',
    '/api/workspace/profiles(/(update|confirm))?': WRITES + ' (an agent profile, put forward by a person at the page and confirmed by another: agent_profiles)',
    '/api/workspace/profile-links(/revoke)?': WRITES + ' (an agent link published, extended or revoked by a person at the page: profile_links)',
    '/api/workspace/mcp-servers(/(update|delete|test))?': WRITES + '; test reaches an outside MCP server (an admin at the page: outside_mcp)',
    '/api/workspace/profiles/skills(/delete)?': WRITES + ' (a skill folder imported onto an agent profile, replaced or deleted by a person at the page, which puts the profile forward again: skill_import)',
    '/api/workspace/change-walk': 'the walk a new version of a document would make, worked out on a copy of the workspace that is thrown away: ' + DRAFT,
    '/api/workspace/case-check/run': WRITES + ' (a case check run is kept, to say later which verdicts need another look)',
    '/api/workspace/case-sets/draft': WRITES + '; asks the model at most 3 times, started by a person at the page, keeps the set and its case check (case_drafter)',
    '/api/workspace/functions(/(update|confirm|debug))?': WRITES + ' (a function put forward, edited or published by another person: published_functions); debug ' + DRAFT,
    '/api/workspace/shared(/(update|confirm|delete|reach))?': RUN_TWICE + ' (reach: what an edit would do, nothing written); the others: ' + WRITES + ' (a value type or a shared property put forward, edited, confirmed by another person or deleted: shared_definitions)',
    '/api/workspace/functions/(call|rerun)': RUN_TWICE + ' (each call and re-run keeps a run record of its own)',
    '/api/workspace/case-templates(/(update|confirm))?': WRITES + ' (a lab template\'s column mapping, a convention: put forward with its demo file, edited, confirmed by another person: case_template)',
    '/api/workspace/questions-queue/rule': WRITES + ' (a ruling, or an owner named, is kept; a two-reading question is ruled through choose)',
    '/api/workspace/assistant/turns(/[0-9]+/(outcome|delete))?': WRITES + '; a turn asks the model on a builder\'s own draft',
    '/api/workspace/datasets/(upload(/preview)?|delete)': WRITES + '; upload/preview ' + DRAFT,
    '/api/workspace/datasets/own': WRITES + ' (the uploader of a version asks to own the model-written words of columns they changed: a request, logged, D-1)',
    '/api/workspace/datasets/own/confirm': WRITES + ' (another person confirms that request: the mark comes off those columns and the log keeps who asked and who confirmed, D-1)',
    '/api/workspace/types(/(update|meanings|meanings-draft|confirm|key-check|suggest|privacy|views(/(update|confirm))?|derived(/(update|confirm|trial|shape|expression))?|conflict-note(/confirm)?))?':
        WRITES + '; key-check, suggest, meanings-draft, derived/trial, shape and expression ' + DRAFT,
    '/api/workspace/types/derived/ai(/(update|draw|label|review|recompute))?': WRITES + '; review and recompute ask the model, started by a person at the page; draw ' + DRAFT,
    '/api/workspace/types/dbt-import': WRITES + '; its preview ' + DRAFT,
    '/api/workspace/relations(/(update|confirm|preview))?': WRITES + '; preview ' + DRAFT,
    '/api/workspace/queue/(confirm|confirm-group|send-back)': WRITES,
    '/api/workspace/actions(/(update|confirm|submit|decide|withdraw|undo|notify))?': WRITES,
    '/api/workspace/agent-requests': WRITES + ' (an agent\'s action request: a pending record and a line of the append-only log, refused or not)',
    '/api/workspace/writeback(/(preview|test|resend))?': WRITES + ' (test and resend queue a send to an outside host); preview renders a test send from a chosen row and ' + DRAFT,
    '/api/workspace/notices/read': WRITES,
    '/api/workspace/watches(/(update|delete|run))?': WRITES + ' (run works a watch out again and writes its run record and the notices it sends)', '/api/workspace/watches/subscribe': WRITES,
    '/api/workspace/pipelines(/(update|confirm|preview|summary|columns|review|run|format-guess|expression/(check|trial)|llm/(state|trial|label|review|clear-cache)|ai/(parse|draft|explain)))?':
        WRITES + '; preview, summary, columns, review, format-guess, expression/*, llm/* and ai/* ' + DRAFT,
    '/api/workspace/sources/(pull|refresh)': WRITES, '/api/workspace/sources(/(update|delete|test))?': WRITES + '; test reaches an outside database',
    '/api/workspace/schedules(/(update|delete))?': WRITES, '/api/workspace/row-rules': WRITES, '/api/workspace/column-access': WRITES,
    '/api/ontology/library/import': WRITES,
    '/api/ontology/(build|jobs|preview|compare|variants|requery)': EARLY, '/api/ontology/reference/(preview|confirm)': EARLY,
    '/api/ontology/(confirm|acceptance|card|derived|bulk-approve|repeat-rules|views|rules|form|pipelines/run)': EARLY,
    '/api/ontology/(form|code-meanings)/draft': EARLY, '/api/ontology/code-meanings(/(dismiss|withdraw))?': EARLY, '/api/ontology/review/confirm': EARLY,
    '/api/users(/(update|disable|reset-password))?': WRITES, '/api/users/tokens(/revoke)?': WRITES, '/api/settings': WRITES, '/api/workspace/permissions': WRITES,
    '/api/workspace/checked': WRITES, '/api/workspace/needed(/(update|delete|confirm|run))?': WRITES + '; run asks the model many times, started by a person at the page',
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
# failure that starts passing once its paths stop differing. None is open. Fixed, and now held shut by test_<variant>_<reader>_no_new_differences: the import
# line of the type log (counts omitted for a row-limited reader), the numbers kept at a relation's confirmation (counted on the reader's rows), in both row
# variants, and the receipt's check counts (omitted for a row-limited reader, in row_broken).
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
    """'zh GET /api/x {payload}' -> 'GET /api/x'."""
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


# A function run's time in milliseconds (published_functions: a run record's ms) is the machine's speed too: skipped only at that path of a function route or
# the call_function tool, and only while both values are whole numbers.
RUN_MS = re.compile(r'\$(\.result\.(structuredContent|content\[0\]\.text<json>))?(\.record)?\.ms')


def run_time(key: str, path: str, values) -> bool:
    return ((' /api/workspace/functions' in key or key.startswith('mcp call_function')) and RUN_MS.fullmatch(path) is not None
            and all(isinstance(v, int) and not isinstance(v, bool) for v in values))


def compared(key: str, a, b) -> dict:
    """Every differing path of two responses to the same call, a step's or a function run's time left out."""
    return {p: v for p, v in all_paths(canonical(key, a), canonical(key, b)).items() if not step_time(p, v) and not run_time(key, p, v)}


def allowed(variant: str, key: str, path: str, values) -> bool:
    return any(variant in a['variants'] and route_of(key) == a['route'] and path == a['path']
               and all(isinstance(v, int) and not isinstance(v, bool) for v in values) for a in ALLOWED)


# The GET dispatchers under the role table's wildcard patterns, and how many branches each has on its path or query (counted from the source by BRANCH). A
# branch added to one (a new sub-route or a new parameter) changes its count and fails test_every_dispatcher_branch_has_a_call until a call for the new shape is
# in CALLS and the count here is updated; every path word and query key its branches name must also appear in a call under its prefix.
DISPATCH_ARMS = {'workspace_get': 4, 'types_get': 9, 'pipelines_get': 7, 'ask_get': 6, 'actions_get': 2, 'relations_get': 8, 'documents_route': 3, 'assistant_get': 2,
                 'graph_get': 0, 'use_layer.get': 25, 'sources_http.sources_get': 4, 'sources_http.schedules_get': 2, 'rule_items_route': 3,
                 'case_check_route': 2, 'questions_route': 1, 'case_sets_route': 4, 'case_templates_route': 1, 'profiles_route': 2, 'agent_requests_route': 2, 'profile_links_route': 1,
                 'outside_route': 3, 'functions_route': 3}
DISPATCH_PREFIX = {'workspace_get': '/api/workspace/', 'types_get': '/api/workspace/types', 'pipelines_get': '/api/workspace/pipelines', 'ask_get': '/api/workspace/ask',
                   'actions_get': '/api/workspace/actions', 'relations_get': '/api/workspace/', 'documents_route': '/api/workspace/documents',
                   'assistant_get': '/api/workspace/assistant/turns', 'graph_get': '/api/workspace/graph', 'use_layer.get': '/api/workspace/',
                   'sources_http.sources_get': '/api/workspace/sources', 'sources_http.schedules_get': '/api/workspace/schedules', 'rule_items_route': '/api/workspace/rule-items',
                   'case_check_route': '/api/workspace/case-check', 'questions_route': '/api/workspace/questions-queue', 'case_sets_route': '/api/workspace/case-sets',
                   'case_templates_route': '/api/workspace/case-templates',
                   'profiles_route': '/api/workspace/profiles', 'agent_requests_route': '/api/workspace/agent-requests',
                   'profile_links_route': '/api/workspace/profile-links', 'outside_route': '/api/workspace/', 'functions_route': '/api/workspace/functions'}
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


class RecordingModel:
    """The fake model: answers every question with a count of orders but DECLINE_QUESTION, which it declines, and keeps exactly what it was sent."""

    def __init__(self):
        self.calls = []

    def complete_json(self, *, system_prompt, user_prompt, timeout_seconds=None):
        self.calls.append(json.dumps({'system': system_prompt, 'user': user_prompt}, ensure_ascii=False))
        try:
            asked = json.loads(user_prompt).get('asked')
        except (ValueError, AttributeError):
            asked = None
        item = ({'reasoning': 'test', 'query': None, 'missing': 'ontology'} if asked == DECLINE_QUESTION
                else {**COUNT, 'query': {**COUNT['query'], 'list': {}}} if asked == LIST_QUESTION else COUNT)
        if system_prompt.startswith(STEPS_SYSTEM_PROMPT[:200]):   # a plan in steps (a shared thread is asked so): the same count, as one step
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


@functools.lru_cache(maxsize=None)
def readout(variant: str) -> dict:
    """Builds one state and reads it as each reader: {reader: {route key: (status, normalised body)}}, with the model's input under 'model' per reader."""
    harness = _Harness('build')
    with mock.patch.object(accounts, 'SCRYPT_N', 2 ** 10):
        model = RecordingModel()
        with harness.service(gateway=model) as (base, _):
            team = harness.people(base, 'ann', 'bob', 'vera', 'lena', roles={'vera': 'viewer'})
            link = build_state(team, variant)
            return {reader: read_as(team[reader], base, model, link) for reader in READERS}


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


def build_state(team, variant: str):
    """The same steps in every state; the variant's one hidden addition at the end, or the hidden row inside the one orders upload."""
    admin, ann, bob = team['admin'], team['ann'], team['bob']
    ids = {u['username']: u['id'] for u in must(admin.get('/api/users'), 'users')['users']}
    must(ann.post('/api/workspace/datasets/upload', {'files': [csv_part('orders.csv', orders_text(HIDDEN_ROWS.get(variant))),
                                                             csv_part('customers.csv', (SAMPLE / 'customers.csv').read_text(encoding='utf-8')),
                                                             csv_part('order_terms.csv', ORDER_TERMS)]}), 'upload')   # one upload of three datasets: tasks, newest first even within a second (workspace_tasks)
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
    # thread 1, asked by a reader before the row rule: its kept count holds the rows kept from the readers. Asked by a reader, not a builder, because a
    # member kept from more of the workspace than the asker reads none of the asker's words (ask_threads._question_shown): the type variant would change
    # that on purpose, and the words are not what this compares. QuestionTextTests in test_ask_threads cover that rule.
    must(team['vera'].post('/api/workspace/ask', {'question': QUESTION, 'thread': 'new'}), 'thread')
    must(admin.post('/api/workspace/row-rules', {'type': 'order', 'rules': [{'column': 'customer_id', 'value': 'C012', 'user_ids': [ids['vera'], ids['lena']]}]}), 'row rule')
    watch = must(ann.post('/api/workspace/watches', {'name': 'Valid order amount', 'type': 'order', 'view': 'Valid orders', 'measure': 'amount', 'fn': 'sum',
                                                   'when': {'op': 'gt', 'value': 0}, 'channel': 'in_app', 'recipients': [ids['vera'], ids['lena'], ids['bob']]}), 'watch')
    must(ann.post('/api/workspace/watches/run', {'id': watch['id']}), 'watch run')   # each reader's number over the rows they may read, in their notice
    # the hidden additions
    if variant in ('type', 'pipeline'):
        must(ann.post('/api/workspace/datasets/upload', {'files': [csv_part('secrets.csv', SECRETS)]}), 'secrets')
        must(ann.post('/api/workspace/types', {'english_name': 'secret', 'name': 'Secret', 'dataset': 'secrets', 'key': ['secret_id'],
                                               'properties': [{'column': c, **({'value_type': 'CustomerCode'} if c == 'customer_id' else {})} for c in ('secret_id', 'customer_id', 'margin')]}), 'secret')
        confirm_type(bob, 'secret')
        must(admin.post('/api/workspace/permissions', {'type': 'secret', 'visible_to': [ids['ann'], ids['bob']]}), 'permissions')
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


def read_as(client, base: str, model: RecordingModel, link: str) -> dict:
    seen, fill = {}, {'doc': 'none', 'q': '0', 't': '0', 'board': '0', 'page': '0', 'rule': 'none', 'run': '0', 'link': link, 'pins': json.dumps(FOREIGN_PINS)}
    for headers in LANGUAGES:
        lang = headers.get('Accept-Language', 'zh')
        before = len(model.calls)
        for method, path, payload in CALLS:
            concrete = path.format(**fill)
            body = json.loads(json.dumps(payload).replace('"{board}"', fill['board']).replace('{link}', fill['link']).replace('"{pins}"', fill['pins']).replace('"{t}"', fill['t']).replace('"{run}"', fill['run'])) if payload is not None else None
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
                   and not any(cm == m and re.fullmatch(p, cp.replace('{doc}', 'document%3Ax').replace('{q}', '1').replace('{t}', '1').replace('{board}', '1').replace('{rule}', 'reqrule%3Ax')) for cm, cp in called)]
        self.assertEqual(missing, [], 'route has no twice-run entry in CALLS, or an exemption with its reason in EXEMPT_ROUTES')
        self.assertTrue(all(isinstance(why, str) and why for why in EXEMPT_ROUTES.values()))

    def test_every_call_is_a_read_route(self):
        routes = read_routes()
        for m, p, _ in CALLS:
            concrete = p.split('?')[0].replace('{doc}', 'document%3Ax').replace('{q}', '1').replace('{t}', '1').replace('{board}', '1').replace('{rule}', 'reqrule%3Ax')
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


class EveryRouteTwiceTests(unittest.TestCase):
    """Every read route and read MCP tool, as each reader, in a state and in the same state with one thing kept from them."""

    def test_the_early_screen_tools_refuse_every_limited_reader(self):
        early = [n for n in read_tools() if n != 'health' and n not in mcp_server.READ_TOOLS and n not in mcp_server.AGENT_ACTION_TOOLS]   # an agent's own action requests are the team workspace's
        self.assertEqual(len(early), 16)
        for variant in ('base', *VARIANTS):
            for reader in READERS:
                for name in early:
                    reply = json.loads(readout(variant)[reader][f'mcp {name}'][1])['result']
                    self.assertTrue(reply['isError'], (variant, reader, name))

    def test_a_follow_up_carries_an_earlier_turn_with_its_figures_in_every_state(self):
        """W5 review: the carry must be exercised, or the comparison of the model's input says nothing about it. In every state each reader's own thread
        continued and own conversation followed up carry the turn before with its figures: their count of orders under their row rule, the same in every state."""
        for variant in ('base', *VARIANTS):
            for reader in READERS:
                calls = _calls(readout(variant)[reader]['zh model input'])
                carried = [e for c in calls if isinstance(c.get('user'), dict) and c['user'].get('asked') == FOLLOW_QUESTION for e in c['user'].get('earlier', []) if e.get('figures')]
                self.assertGreaterEqual(len(carried), 2, (variant, reader))   # the thread's own turn and the conversation's turn
                first = readout('base')[reader]['zh POST /api/workspace/ask ' + json.dumps({'question': QUESTION, 'writes': 'steps', 'conversation': 'd2'}, ensure_ascii=False)]
                totals = {f['value'] for e in carried for f in e['figures'] if f['what'] == 'total'}
                self.assertEqual(totals, {json.loads(first[1])['answer']['total']}, (variant, reader))   # the reader's own count, never one with rows kept from them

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

