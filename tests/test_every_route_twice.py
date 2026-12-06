"""Check D-2, "run every route twice": non-interference on every read route.

What a person is served must not depend on anything they may not see. Each workspace state below is built from scratch through the real service with the same
steps in the same order; a variant only adds, at the end, one thing kept from the readers (a row their row rule leaves out, an object type they may not open, a
document they may not read, a pipeline on data they may not see). Then every read route (every GET in access.ROUTES, the read POSTs a read-only token may make,
the two POSTs worked out on a copy) and every read MCP tool is called as each reader, with the same inputs, in both states; the bodies are compared as bytes after
normalising only the fields in VOLATILE. What the fake model was sent while a reader asked is compared the same way.

A difference is a leak on main or a missing normalisation. Leaks are not fixed here: each known one is in KNOWN_LEAKS with the route, the hidden item kind and the
differing field; ALLOWED sets aside the one field of a route the Leader ruled a deliberate disclosure (the count of hidden types), and nothing else of
that body; test_..._no_new_differences fails on any other difference, and the expected failure test_..._known_leaks_closed starts passing once they are
fixed (then take the line out of KNOWN_LEAKS).

Limits, so the check is not read for more than it is:
- Only reads by a person from whom something is kept. The admin-only routes and the early screen (/api/ontology/runs, jobs, ask, and the 16 MCP tools of the early
  screen: every read tool but health and the six READ_TOOLS) refuse every such person (role, or auth_http.limited_anywhere); they are called and compared, but only as refusals.
- A refusal by role is compared too: vera (a viewer) is refused every builder route; lena (a limited builder) covers those with real bodies.
- The POSTs that preview or try a draft definition (POST_CLASSES, DRAFT) are not run twice; nor is the assistant (no turn is made, so turns/<n> is a 404).
- One row rule, one type list, one pair of documents, one pipeline, one fixture; column access and attribute row rules are not varied."""
import base64
import csv
import functools
import hashlib
import io
import json
import re
import unittest
import zipfile
from pathlib import Path
from unittest import mock
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request, urlopen

from ontology_poc_generator import access, accounts, mcp_server
from ontology_poc_generator.recognition import ModelCompletion
from tests.test_two_person import SigningTestCase

SAMPLE = Path(__file__).resolve().parents[1] / 'docs' / 'pilot' / 'sample'
READERS = ('vera', 'lena')   # vera: a viewer; lena: a builder. A row rule on order limits both to customer C012's orders.
HIDDEN_ROW = {'order_id': 'O9999', 'customer_id': 'C015', 'order_date': '2026-06-30', 'amount': '999', 'status_code': '3'}   # another customer's order: outside the row rule
MEANINGS = [{'value': v, 'label': l} for v, l in (('0', 'New'), ('1', 'Paid'), ('2', 'Shipped'), ('3', 'Delivered'), ('4', 'Cancelled'), ('5', 'Refunded'))]
COUNT = {'reasoning': 'test', 'query': {'start': 'order', 'where': [], 'via': [], 'group_by': None, 'share': None, 'measure': None}, 'definitions_used': []}
VISIBLE_DOC = ('order-handling.md', '# Order handling\n\nA paid order is shipped within five working days.\n\nA cancelled order is never shipped and is refunded in full.\n')
HIDDEN_DOCS = (('pricing-memo.md', '# Pricing memo\n\nThe list price of an order above 5000 is reviewed by a second builder.\n', True, True),   # builders only, confirmed
               ('draft-returns.md', '# Returns draft\n\nA delivered order may be returned within thirty days.\n', False, False))   # waiting for a second person
SECRETS = 'secret_id,customer_id,margin\nS1,C012,0.31\nS2,C015,0.12\n'
PIPELINE = {'steps': [{'id': 's', 'type': 'input', 'dataset': 'secrets'}, {'id': 'out', 'type': 'output', 'from': 's', 'name': 'secret_copy', 'key': {'columns': ['secret_id']}}]}
QUESTION = 'How many orders are there?'
VISIBLE_PIPELINE = {'steps': [{'id': 'c', 'type': 'input', 'dataset': 'customers'}, {'id': 'out', 'type': 'output', 'from': 'c', 'name': 'customer_copy', 'key': {'columns': ['customer_id']}}]}
DERIVED = ({'type': 'order', 'english_name': 'gross', 'name': 'Gross', 'kind': 'function', 'expression': 'amount * 1.13'},
           {'type': 'customer', 'english_name': 'order_count', 'name': 'Order count', 'kind': 'statistic', 'path': ['order_customer'], 'measure': {'column': None}, 'fn': 'count', 'conditions': []})

# Normalised before comparing, each for its reason. Nothing else is.
VOLATILE = [
    (re.compile(r'\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(\.\d+)?(\+00:00|Z)?'), '<time>', 'a wall-clock time: the two states are built some seconds apart'),
]

# Each variant: the state it is compared with, and the readers it keeps something from (a builder reads every document, so the documents are kept only from vera).
VARIANTS = {'row': ('base', READERS), 'type': ('base', READERS), 'doc': ('base', ('vera',)), 'pipeline': ('type', READERS)}
HIDDEN_KIND = {'row': 'a row outside the reader\'s row rule', 'type': 'an object type (and its dataset) the reader may not open',
               'doc': 'a builders-only document and a document waiting for confirmation', 'pipeline': 'a pipeline reading a dataset the reader may not see'}


def doc_id(name: str) -> str:
    return 'document:' + hashlib.sha256(name.encode()).hexdigest()[:16]   # document_answers._id_for: the id follows the name


# Every read route, called once per reader per state, in this order. {q}, {board} and {doc} are filled from what the reader was served earlier in the same run.
# (method, path, payload)
CALLS = [
    ('GET', '/api/ontology/health', None),
    ('GET', '/api/auth/me', None),
    ('GET', '/api/workspace/datasets', None),
    ('GET', '/api/workspace/datasets/orders', None),
    ('GET', '/api/workspace/datasets/orders?version=1', None),
    ('GET', '/api/workspace/datasets/orders?format=csv', None),
    ('GET', '/api/workspace/datasets/customers', None),
    ('GET', '/api/workspace/datasets/secrets', None),
    ('GET', '/api/workspace/types', None),
    ('GET', '/api/workspace/types/order', None),
    ('GET', '/api/workspace/types/order/objects', None),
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
    ('GET', '/api/workspace/pipelines', None),
    ('GET', '/api/workspace/pipelines/options', None),
    ('GET', '/api/workspace/pipelines/customer_copy', None),
    ('GET', '/api/workspace/pipelines/customer_copy/versions', None),
    ('GET', '/api/workspace/pipelines/customer_copy/runs', None),
    ('GET', '/api/workspace/pipelines/customer_copy/log', None),
    ('GET', '/api/workspace/pipelines/secret_copy', None),
    ('GET', '/api/workspace/pipelines/secret_copy/versions', None),
    ('GET', '/api/workspace/pipelines/secret_copy/runs', None),
    ('GET', '/api/workspace/pipelines/secret_copy/log', None),
    ('GET', '/api/workspace/sources', None),
    ('GET', '/api/workspace/schedules', None),
    ('GET', '/api/workspace/documents', None),
    ('GET', '/api/workspace/documents/{doc}', None),
    ('GET', '/api/workspace/documents/' + quote(doc_id(HIDDEN_DOCS[0][0]), safe=''), None),
    ('GET', '/api/workspace/documents/' + quote(doc_id(HIDDEN_DOCS[1][0]), safe=''), None),
    ('POST', '/api/workspace/ask', {'question': QUESTION}),
    ('GET', '/api/workspace/ask', None),
    ('GET', '/api/workspace/ask/tally', None),
    ('GET', '/api/workspace/ask/{q}', None),
    ('GET', '/api/workspace/checked/question/{q}', None),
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
    ('GET', '/api/workspace/agent', None),
    ('GET', '/api/workspace/agent/skill', None),
    ('GET', '/api/workspace/agent/definitions', None),
    ('GET', '/api/workspace/agent/unconfirmed', None),
    ('GET', '/api/workspace/agent/standing', None),
    ('GET', '/api/workspace/agent/standing?id=objtype:order', None),
    ('GET', '/api/workspace/agent/standing?id=objtype:secret', None),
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
    ('POST', '/api/workspace/receipt', {'elements': ['objtype:order']}),
    ('POST', '/api/workspace/receipt', {'elements': ['objtype:order', 'objtype:customer', 'derived:customer:order_count', 'relation:order_customer']}),
    ('POST', '/api/workspace/impact', {'element': 'objtype:order', 'version': 1}),
    ('GET', '/api/workspace/needed', None),
    ('GET', '/api/workspace/notices', None),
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
]
LANGUAGES = ({}, {'Accept-Language': 'en'})   # every call in both languages: a sentence may name what a number does not

# The POSTs that read: the ones a read-only token may make, and the two worked out on a copy of the workspace that is thrown away.
READ_POSTS = (*access.READ_TOKEN_POSTS, '/api/workspace/receipt', '/api/workspace/impact')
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
    '/api/auth/login': SESSION, '/api/auth/demo': SESSION, '/api/auth/(logout|password)': SESSION, '/api/auth/tokens(/revoke)?': SESSION,
    '/api/workspace/explore/(table|chart)': RUN_TWICE, '/api/workspace/dashboards/data': RUN_TWICE, '/api/workspace/agent/derived': RUN_TWICE, '/api/workspace/ask': RUN_TWICE,
    '/api/workspace/query(/text)?': RUN_TWICE, '/api/workspace/impact': RUN_TWICE, '/api/workspace/receipt': RUN_TWICE,
    '/api/workspace/dashboards(/(update|delete|preview))?': RUN_TWICE + ' (preview); the others: ' + WRITES,
    '/api/ontology/ask': EARLY,
    '/api/workspace/documents/(upload|confirm|send-back|remove)': WRITES,
    '/api/workspace/assistant/turns(/[0-9]+/(outcome|delete))?': WRITES + '; a turn asks the model on a builder\'s own draft',
    '/api/workspace/datasets/(upload(/preview)?|delete)': WRITES + '; upload/preview ' + DRAFT,
    '/api/workspace/types(/(update|meanings|meanings-draft|confirm|key-check|suggest|privacy|views(/(update|confirm))?|derived(/(update|confirm|trial|shape|expression))?|conflict-note(/confirm)?))?':
        WRITES + '; key-check, suggest, meanings-draft, derived/trial, shape and expression ' + DRAFT,
    '/api/workspace/types/dbt-import': WRITES + '; its preview ' + DRAFT,
    '/api/workspace/relations(/(update|confirm|preview))?': WRITES + '; preview ' + DRAFT,
    '/api/workspace/queue/(confirm|confirm-group|send-back)': WRITES,
    '/api/workspace/actions(/(update|confirm|submit|decide|withdraw|undo|notify))?': WRITES,
    '/api/workspace/notices/read': WRITES,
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

# The read MCP tools (annotated read only, or offered to an outside agent), with their arguments. The early screen's tools ask for a run this reader may not open.
RUN = {'saved_as': 'nothing.json'}
MCP_CALLS = {
    'health': {}, 'list_runs': {}, 'preview_upload': {'files': [str(SAMPLE / 'orders.csv')]}, 'run_overview': RUN, 'list_objects': RUN, 'object_fields': {**RUN, 'type': 'order'},
    'object_rows': {**RUN, 'type': 'order'}, 'list_relations': RUN, 'suggest_relations': RUN, 'find_instances': {**RUN, 'type': 'order', 'query': 'C012'},
    'instance_neighbourhood': {**RUN, 'node': 'order:O0001'}, 'list_rules': RUN, 'data_layout': RUN, 'data_check': RUN, 'list_questions': RUN,
    'get_card': RUN, 'list_proposed_views': RUN,
    'describe_definitions': {}, 'ask': {'question': QUESTION}, 'ontopoc_query': {'text': 'SELECT count(o) FROM (o:order)'}, 'list_unconfirmed': {},
    'definition_standing': {}, 'read_derived_property': {'type': 'customer', 'name': 'order_count'},
}
MCP_EXEMPT = {}   # tool name -> why it is not run twice. None so far.

# (variant, reader, route key) -> the differing field and why it is a leak, found on main. Not fixed here (tests only). Both readers, both languages.
_FOUND = {
    'row': {
        'GET /api/workspace/types/order/log': '$.log[] of the dataset import: change and text say "import v1: 151 rows in the file, 151 stored" (150 in the base): the whole '
                                              'file\'s row count, rows outside the reader\'s row rule included',
        'GET /api/workspace/relations/order_customer': '$.anchored.numbers.matched and .rows: 151 against 150, counted on every row of orders, not on the rows the reader may see',
    },
}
KNOWN_LEAKS = {(variant, reader, f'{lang} {route}'): why for variant, routes in _FOUND.items() for route, why in routes.items()
               for reader in READERS for lang in ('zh', 'en')}

# Allowed on purpose (Leader ruling): one top-level field of one route that may differ, with the reason. Only that field is set aside; every other byte of the
# body is still compared, so a hidden type's name, key or row counts showing anywhere else still fails.
HIDDEN_COUNT = 'the count of types the reader cannot open is shown on purpose so the page can point to an admin; names and contents stay hidden'
ALLOWED = {
    'GET /api/workspace/types': ('hidden', HIDDEN_COUNT),
    'GET /api/workspace/graph/relations': ('hidden_types', HIDDEN_COUNT),
    'GET /api/workspace/graph/lineage': ('hidden_types', HIDDEN_COUNT),
}


# A list whose order follows a wall-clock time stamped to the second, normalised to the order of its entries' content, with the reason. The entries themselves
# are still compared, and nothing hidden can move a visible entry's time.
TIME_ORDERED = {
    'GET /api/workspace/receipt': ('confirmations', 'sorted newest first by confirmed_at, which has one-second resolution; confirmations made in the same second '
                                                    'keep element-id order, those a second apart do not, so the order depends on how fast the state was built '
                                                    '(workspace_receipt.summary: no tiebreak by confirmation id)'),
}


def set_aside(key: str, seen):
    """The response with the allowed field of its route replaced by a marker (the rest of the body as the service wrote it, re-serialised the same way on both sides)."""
    route = key.split(' ', 1)[1] if ' ' in key else key
    allowed, ordered = ALLOWED.get(route), TIME_ORDERED.get(route)
    if seen is None or seen[0] != 200 or (allowed is None and ordered is None):
        return seen
    body = json.loads(seen[1])
    if allowed is not None and allowed[0] in body:
        body[allowed[0]] = '<allowed>'
    if ordered is not None and isinstance(body.get(ordered[0]), list):
        body[ordered[0]] = sorted(body[ordered[0]], key=lambda e: json.dumps(e, ensure_ascii=False, sort_keys=True))
    return seen[0], json.dumps(body, ensure_ascii=False)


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
    """The fake model: answers every question with a count of orders, and keeps exactly what it was sent."""

    def __init__(self):
        self.calls = []

    def complete_json(self, *, system_prompt, user_prompt, timeout_seconds=None):
        self.calls.append(json.dumps({'system': system_prompt, 'user': user_prompt}, ensure_ascii=False))
        try:
            asked = json.loads(user_prompt).get('asked')
        except (ValueError, AttributeError):
            asked = None
        return ModelCompletion('test', 'test-model', json.dumps({'questions': [{'question': asked, **COUNT}]}, ensure_ascii=False))


def csv_part(name: str, text: str, **more) -> dict:
    return {'filename': name, 'content_base64': base64.b64encode(text.encode('utf-8')).decode(), **more}


def orders_text(hidden_row: bool) -> str:
    text = (SAMPLE / 'orders.csv').read_text(encoding='utf-8')
    if hidden_row:
        out = io.StringIO()
        csv.DictWriter(out, fieldnames=list(HIDDEN_ROW), lineterminator='\n').writerow(HIDDEN_ROW)
        text = text.rstrip('\n') + '\n' + out.getvalue()
    return text


def raw(client, method: str, path: str, payload=None, headers=None) -> tuple[int, str]:
    """One call as this person, the body as text: JSON as the service wrote it, a CSV or an OWL file as it is, a zip as its members in order."""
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
    if 'zip' in kind:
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
            build_state(team, variant)
            return {reader: read_as(team[reader], base, model) for reader in READERS}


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


def build_state(team, variant: str):
    """The same steps in every state; the variant's one hidden addition at the end, or the hidden row inside the one orders upload."""
    admin, ann, bob = team['admin'], team['ann'], team['bob']
    ids = {u['username']: u['id'] for u in must(admin.get('/api/users'), 'users')['users']}
    must(ann.post('/api/workspace/datasets/upload', {'files': [csv_part('orders.csv', orders_text(variant == 'row')),
                                                             csv_part('customers.csv', (SAMPLE / 'customers.csv').read_text(encoding='utf-8'))]}), 'upload')
    must(ann.post('/api/workspace/types', {'english_name': 'order', 'name': 'Order', 'dataset': 'orders', 'key': ['order_id'],
                                           'properties': [{'column': c, **({'enum': True} if c == 'status_code' else {})} for c in ('order_id', 'customer_id', 'order_date', 'amount', 'status_code')],
                                           'enums': {'status_code': MEANINGS}}), 'order')
    confirm_type(bob, 'order', 'status_code')
    confirm_type(bob, 'order')
    must(ann.post('/api/workspace/types', {'english_name': 'customer', 'name': 'Customer', 'dataset': 'customers', 'key': ['customer_id'],
                                           'properties': [{'column': c} for c in ('customer_id', 'name', 'city', 'tier')]}), 'customer')
    confirm_type(bob, 'customer')
    must(ann.post('/api/workspace/relations', {'english_name': 'order_customer', 'name': 'Order belongs to customer', 'from': 'order', 'to': 'customer',
                                               'cardinality': 'many_to_one', 'from_column': 'customer_id', 'to_column': 'customer_id'}), 'relation')
    relation = must(bob.get('/api/workspace/relations/order_customer'), 'relation page')
    must(bob.post('/api/workspace/relations/confirm', {'id': 'order_customer', 'version': relation['version'], 'seen': relation['check']['signature']}), 'confirm relation')
    must(ann.post('/api/workspace/types/views', {'name': 'Valid orders', 'type': 'order', 'filters': [{'column': 'status_code', 'op': 'is_not', 'label': l} for l in ('New', 'Cancelled', 'Refunded')]}), 'view')
    view = next(v for v in must(bob.get('/api/workspace/types/order/views'), 'views')['views'] if v['name'] == 'Valid orders')
    must(bob.post('/api/workspace/types/views/confirm', {'id': 'Valid orders', 'version': view['version'], 'seen': view['seen']}), 'confirm view')
    valid, every = {'type': 'order', 'view': 'Valid orders'}, {'type': 'order'}
    must(ann.post('/api/workspace/dashboards', {'name': 'Orders overview', 'scope': 'everyone', 'spec': {'components': [
        {'id': 'valid_amount', 'title': 'Valid order amount', 'query': valid, 'chart': {'kind': 'number', 'measure': 'amount', 'fn': 'sum'}},
        {'id': 'all_count', 'title': 'All orders', 'query': every, 'chart': {'kind': 'number'}},
        {'id': 'by_status', 'title': 'Amount by status', 'query': every, 'chart': {'kind': 'bar', 'group': 'status_code', 'measure': 'amount', 'fn': 'sum'}}], 'filters': []}}), 'board')
    put_doc(ann, bob, *VISIBLE_DOC)
    for derived in DERIVED:   # one on each order, one counting a customer's orders through the relation (rows outside the row rule must not count)
        must(ann.post('/api/workspace/types/derived', derived), derived['english_name'])
        line = next(d for d in must(bob.get(f'/api/workspace/types/{derived["type"]}/derived'), 'derived')['derived'] if d['id'] == derived['english_name'])
        must(bob.post('/api/workspace/types/derived/confirm', {'type': derived['type'], 'english_name': derived['english_name'], 'version': line['version'], 'seen': line['seen']}), 'confirm derived')
    must(ann.post('/api/workspace/actions', {'name': 'expedite', 'type': 'order', 'properties': ['status_code'], 'description': 'waiting for a second person'}), 'action')
    must(ann.post('/api/workspace/pipelines', {'name': 'customer_copy', 'description': '', 'spec': VISIBLE_PIPELINE}), 'visible pipeline')
    must(admin.post('/api/workspace/row-rules', {'type': 'order', 'rules': [{'column': 'customer_id', 'value': 'C012', 'user_ids': [ids['vera'], ids['lena']]}]}), 'row rule')
    # the hidden additions
    if variant in ('type', 'pipeline'):
        must(ann.post('/api/workspace/datasets/upload', {'files': [csv_part('secrets.csv', SECRETS)]}), 'secrets')
        must(ann.post('/api/workspace/types', {'english_name': 'secret', 'name': 'Secret', 'dataset': 'secrets', 'key': ['secret_id'],
                                               'properties': [{'column': c} for c in ('secret_id', 'customer_id', 'margin')]}), 'secret')
        confirm_type(bob, 'secret')
        must(admin.post('/api/workspace/permissions', {'type': 'secret', 'visible_to': [ids['ann'], ids['bob']]}), 'permissions')
    if variant == 'pipeline':
        must(ann.post('/api/workspace/pipelines', {'name': 'secret_copy', 'description': '', 'spec': PIPELINE}), 'pipeline')
    if variant == 'doc':
        for name, text, builders_only, confirm in HIDDEN_DOCS:
            put_doc(ann, bob, name, text, builders_only, confirm)


def read_as(client, base: str, model: RecordingModel) -> dict:
    seen, fill = {}, {'doc': 'none', 'q': '0', 'board': '0'}
    for headers in LANGUAGES:
        lang = headers.get('Accept-Language', 'zh')
        before = len(model.calls)
        for method, path, payload in CALLS:
            concrete = path.format(**fill)
            body = json.loads(json.dumps(payload).replace('"{board}"', fill['board'])) if payload is not None else None
            status, text = raw(client, method, concrete, body, headers)
            seen[f'{lang} {method} {path} {json.dumps(payload, ensure_ascii=False) if payload else ""}'.rstrip()] = (status, normalised(text))
            if status == 200 and text.startswith('{'):
                got = json.loads(text)
                if path == '/api/workspace/ask' and method == 'POST' and 'id' in got:
                    fill['q'] = str(got['id'])
                elif path == '/api/workspace/dashboards' and got.get('dashboards'):
                    fill['board'] = str(got['dashboards'][0]['id'])
                elif path == '/api/workspace/documents':
                    fill['doc'] = next((quote(d['id'], safe='') for d in got.get('documents', []) if d.get('name') == VISIBLE_DOC[0]), 'none')
        seen[f'{lang} model input'] = (0, normalised('\n'.join(model.calls[before:])))
    # the MCP tools, as an agent holding this person's read token
    _, made = client.post('/api/auth/tokens', {'label': 'd2', 'scope': 'read'})
    service = mcp_server.LocalService(base, token=made['token'])
    before = len(model.calls)
    for name in read_tools():
        if name in MCP_EXEMPT:
            continue
        reply = mcp_server.handle({'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call', 'params': {'name': name, 'arguments': MCP_CALLS[name]}}, service)
        seen[f'mcp {name}'] = (0, normalised(json.dumps(reply, ensure_ascii=False)))
    seen['mcp model input'] = (0, normalised('\n'.join(model.calls[before:])))
    return seen


def differences(variant: str, reader: str) -> dict:
    """{route key: the first differing field (a JSON path) or a short excerpt} between the variant and the state it is compared with, as this reader."""
    plain, other = readout(VARIANTS[variant][0])[reader], readout(variant)[reader]
    found = {}
    for key in plain:
        a, b = set_aside(key, plain[key]), set_aside(key, other.get(key))
        if a != b:
            found[key] = where_differs(a, b)
    return found


def where_differs(a, b) -> str:
    if a is None or b is None or a[0] != b[0]:
        return f'status {a and a[0]} -> {b and b[0]}'
    try:
        x, y = json.loads(a[1]), json.loads(b[1])
    except ValueError:
        return 'body'
    return _path(x, y, '$')


def _path(x, y, at):
    if type(x) is not type(y):
        return at
    if isinstance(x, dict):
        for k in list(x) + [k for k in y if k not in x]:
            if x.get(k, KeyError) != y.get(k, KeyError):
                return _path(x.get(k), y.get(k), f'{at}.{k}') if k in x and k in y else f'{at}.{k}'
        return at + ' (key order)'
    if isinstance(x, list):
        if len(x) != len(y):
            return f'{at} (length {len(x)} -> {len(y)})'
        for i, (p, q) in enumerate(zip(x, y)):
            if p != q:
                return _path(p, q, f'{at}[{i}]')
    if isinstance(x, str) and isinstance(y, str) and x != y and x.lstrip()[:1] in '{[':
        try:
            return _path(json.loads(x), json.loads(y), at + '<json>')
        except ValueError:
            pass
    return at


class RouteListTests(unittest.TestCase):
    def test_every_read_route_is_run_twice_or_exempt_with_a_reason(self):
        called = [(m, p.split('?')[0]) for m, p, _ in CALLS]
        missing = [(m, p) for m, p in read_routes() if (m, p) not in EXEMPT_ROUTES
                   and not any(cm == m and re.fullmatch(p, cp.replace('{doc}', 'document%3Ax').replace('{q}', '1').replace('{board}', '1')) for cm, cp in called)]
        self.assertEqual(missing, [], 'route has no twice-run entry in CALLS, or an exemption with its reason in EXEMPT_ROUTES')
        self.assertTrue(all(isinstance(why, str) and why for why in EXEMPT_ROUTES.values()))

    def test_every_call_is_a_read_route(self):
        routes = read_routes()
        for m, p, _ in CALLS:
            concrete = p.split('?')[0].replace('{doc}', 'document%3Ax').replace('{q}', '1').replace('{board}', '1')
            self.assertTrue(any(m == rm and re.fullmatch(rp, concrete) for rm, rp in routes), (m, p))

    def test_the_allow_list_sets_aside_only_the_count_of_hidden_types(self):
        key = 'zh GET /api/workspace/types'
        plain = (200, json.dumps({'types': [{'id': 'order'}], 'hidden': 0}))
        self.assertEqual(set_aside(key, plain), set_aside(key, (200, json.dumps({'types': [{'id': 'order'}], 'hidden': 1}))))
        for named in ({'types': [{'id': 'order'}, {'id': 'secret'}], 'hidden': 1}, {'types': [{'id': 'order', 'rows': 151}], 'hidden': 1}):   # its name, its rows
            self.assertNotEqual(set_aside(key, plain), set_aside(key, (200, json.dumps(named))))
        self.assertTrue(all(why for _, why in ALLOWED.values()))

    def test_every_post_route_is_classed(self):
        posts = [p for m, p, _ in access.ROUTES if m == 'POST']
        self.assertEqual(sorted(set(posts) - set(POST_CLASSES)), [], 'a POST route with no line in POST_CLASSES: run it twice (READ_POSTS and CALLS) or say why not')
        self.assertEqual(sorted(set(POST_CLASSES) - set(posts)), [])
        run = {p for p, why in POST_CLASSES.items() if why.startswith(RUN_TWICE)}
        self.assertEqual({p for p in posts if any(re.fullmatch(p, r) for r in READ_POSTS)}, run)   # each read POST is under a pattern classed RUN, and each such pattern has one

    def test_every_read_tool_is_run_twice_or_exempt_with_a_reason(self):
        self.assertEqual(sorted(set(read_tools()) - set(MCP_CALLS) - set(MCP_EXEMPT)), [], 'read MCP tool has no twice-run entry in MCP_CALLS, or an exemption in MCP_EXEMPT')
        self.assertEqual(sorted(set(MCP_CALLS) - set(read_tools())), [])


def _tests(variant: str, reader: str):
    known = {k: v for (var, who, k), v in KNOWN_LEAKS.items() if (var, who) == (variant, reader)}

    def no_new(self):
        found = differences(variant, reader)
        self.assertEqual({k: v for k, v in found.items() if k not in known}, {}, f'{reader} is served something that depends on {HIDDEN_KIND[variant]}')

    def closed(self):
        self.assertEqual({k: v for k, v in differences(variant, reader).items() if k in known}, {})

    tests = {f'test_{variant}_{reader}_no_new_differences': no_new}
    if known:
        closed.__doc__ = 'Known leaks on main: ' + '; '.join(f'{k}: {v}' for k, v in sorted(known.items()))
        tests[f'test_{variant}_{reader}_known_leaks_closed'] = unittest.expectedFailure(closed)
    return tests


class EveryRouteTwiceTests(unittest.TestCase):
    """Every read route and read MCP tool, as each reader, in a state and in the same state with one thing kept from them."""

    def test_the_early_screen_tools_refuse_every_limited_reader(self):
        early = [n for n in read_tools() if n != 'health' and n not in mcp_server.READ_TOOLS]
        self.assertEqual(len(early), 16)
        for variant in ('base', *VARIANTS):
            for reader in READERS:
                for name in early:
                    reply = json.loads(readout(variant)[reader][f'mcp {name}'][1])['result']
                    self.assertTrue(reply['isError'], (variant, reader, name))

    def test_the_readers_get_answers_at_all(self):
        seen = readout('base')
        self.assertEqual(seen['vera']['zh GET /api/workspace/types'][0], 200)
        self.assertIn('"order"', seen['vera']['zh GET /api/workspace/types'][1])
        self.assertEqual(seen['lena']['zh GET /api/workspace/pipelines'][0], 200)
        self.assertNotEqual(seen['vera']['zh model input'][1], '')   # the question reached the fake model, so its input is compared


for _variant, (_, _readers) in VARIANTS.items():
    for _reader in _readers:
        for _name, _fn in _tests(_variant, _reader).items():
            setattr(EveryRouteTwiceTests, _name, _fn)


if __name__ == '__main__':
    unittest.main()
