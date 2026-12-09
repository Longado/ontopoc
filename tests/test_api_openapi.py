"""The /api/v1 contract (card object-set-api-sdk §2.6): the OpenAPI 3.1 document is generated from the operation table, equals docs/api/openapi-v1.json byte
for byte, and covers the v1.0.0 baseline frozen at first ship (every path, operation, request field and response property; no new required field). Every
operation is in the role table with its role, and the token lists hold exactly the v1 POSTs a read token may make or have logged."""
from __future__ import annotations

import copy
import json
from pathlib import Path
import re
import unittest

from ontology_poc_generator import access, api_v1

DOCS = Path(__file__).resolve().parents[1] / 'docs' / 'api'
GOLDEN, BASELINE = DOCS / 'openapi-v1.json', DOCS / 'openapi-v1.0.0.json'


def rendered(doc: dict) -> str:
    return json.dumps(doc, sort_keys=True, indent=2, ensure_ascii=False) + '\n'


REQUEST, RESPONSE = frozenset({'request'}), frozenset({'response'})
BOTH = REQUEST | RESPONSE


def covers(old, new, at: str, problems: list, ways: frozenset = BOTH) -> None:
    """`new` keeps every promise `old` makes to a client: every key, property and parameter; no enum value lost; every oneOf/anyOf form still accepted;
    the same $ref; no allOf part added; every other value the same (descriptions and summaries may be reworded). `required` by direction (`ways`: what a
    client sends, what it is sent, or both): a request may only lose required fields and a response only gain them; an enum or const where there was none
    narrows a request. Lists of objects are compared item by item: parameters by (in, name), oneOf and anyOf by a new form that covers each old one,
    others by position."""
    if isinstance(old, dict) and isinstance(new, dict):
        for key, value in old.items():
            inner = REQUEST if key in ('requestBody', 'parameters') else RESPONSE if key == 'responses' else ways
            if key == 'required' and isinstance(value, list):
                kept = new.get(key, []) if isinstance(new.get(key, []), list) else [new[key]]
                extra, lost = sorted(set(kept) - set(value)), sorted(set(value) - set(kept))
                if extra and 'request' in ways:
                    problems.append(f'{at}: newly required {extra}')
                if lost and 'response' in ways:
                    problems.append(f'{at}: no longer promised {lost}')
            elif key == 'required' and isinstance(value, bool):   # a parameter's
                if new.get(key, False) and not value:
                    problems.append(f'{at}: now required')
            elif key not in new:
                problems.append(f'{at}.{key}: gone')
            else:
                covers(value, new[key], f'{at}.{key}', problems, inner)
        if 'request' in ways:
            for key in ('required', 'enum', 'const'):
                if key not in old and new.get(key):
                    problems.append(f'{at}: {key} {new[key]!r} where there was none')
    elif isinstance(old, list) and isinstance(new, list):
        last = at.rsplit('.', 1)[-1]
        if all(not isinstance(v, (dict, list)) for v in old):
            missing = [v for v in old if v not in new]
            if missing:
                problems.append(f'{at}: lost {missing}')
        elif last == 'parameters':
            def named(p):
                return (p.get('in'), p.get('name')) if isinstance(p, dict) else None
            found = {named(p): p for p in new}
            for p in old:
                if named(p) not in found:
                    problems.append(f'{at}[{named(p)}]: gone')
                else:
                    covers(p, found[named(p)], f'{at}[{named(p)}]', problems, ways)
            for p in new:
                if named(p) not in {named(q) for q in old} and isinstance(p, dict) and p.get('required'):
                    problems.append(f'{at}[{named(p)}]: a new required parameter')
        elif last in ('oneOf', 'anyOf'):
            for i, form in enumerate(old):
                if not any(not _found(form, other, f'{at}[{i}]', ways) for other in new):
                    problems.append(f'{at}[{i}]: no form takes {form!r} any more')
        else:
            if last == 'allOf' and len(new) > len(old):
                problems.append(f'{at}: {len(new) - len(old)} more parts to meet')
            for i, value in enumerate(old):
                if i >= len(new):
                    problems.append(f'{at}[{i}]: gone')
                else:
                    covers(value, new[i], f'{at}[{i}]', problems, ways)
    elif old != new and not at.endswith(('.description', '.summary')):
        problems.append(f'{at}: {old!r} became {new!r}')


def _found(old, new, at: str, ways: frozenset) -> list:
    problems: list = []
    covers(old, new, at, problems, ways)
    return problems


def directions(doc: dict) -> dict:
    """Each component schema's direction: sent by a client (a request body's or a parameter's, and what they refer to), sent to one (a response's), or
    both; a schema nothing refers to counts as both."""
    refs = lambda node: {r.rsplit('/', 1)[-1] for r in re.findall(r'"\$ref": "(#/components/schemas/[^"]+)"', json.dumps(node))}   # noqa: E731
    schemas = doc.get('components', {}).get('schemas', {})
    found: dict = {}
    for item in doc.get('paths', {}).values():
        for op in item.values():
            if not isinstance(op, dict):
                continue
            for way, parts in (('request', (op.get('requestBody'), op.get('parameters'))), ('response', (op.get('responses'),))):
                todo = list(refs(parts))
                while todo:
                    name = todo.pop()
                    if way not in found.setdefault(name, set()):
                        found[name].add(way)
                        todo += refs(schemas.get(name, {}))
    return {name: frozenset(found.get(name) or BOTH) for name in schemas}


def breaking_changes() -> dict:
    """Changes to the golden that break a client of v1.0.0: each must be caught. name -> a function that changes a copy of the document."""
    schemas = lambda d: d['components']['schemas']   # noqa: E731
    load = lambda d: d['paths']['/api/v1/objects/load']['post']   # noqa: E731
    described = lambda d: d['paths']['/api/v1/types/{type}']['get']['parameters']   # noqa: E731

    def set_type_needed(d):
        schemas(d)['ObjectSet']['required'] = ['object_type']

    def group_by_string_dropped(d):
        schemas(d)['AggregateRequest']['properties']['group_by']['oneOf'] = schemas(d)['AggregateRequest']['properties']['group_by']['oneOf'][1:]

    def load_data_ref_changed(d):
        load(d)['responses']['200']['content']['application/json']['schema']['allOf'][1]['properties']['data'] = {'$ref': '#/components/schemas/AggregateData'}

    def confirmed_only_removed(d):
        del schemas(d)['LoadRequest']['properties']['confirmed_only']

    def confirmed_only_required(d):
        schemas(d)['LoadRequest']['required'] = [*schemas(d)['LoadRequest']['required'], 'confirmed_only']

    def query_flag_removed(d):
        described(d)[:] = [p for p in described(d) if p['name'] != 'confirmed_only']

    def query_flag_required(d):
        next(p for p in described(d) if p['name'] == 'confirmed_only')['required'] = True

    def enum_value_removed(d):
        schemas(d)['Condition']['properties']['op']['enum'].remove('contains')

    def enum_added_where_any_string_went(d):
        schemas(d)['Condition']['properties']['property']['enum'] = ['x']

    def all_of_narrowed(d):
        load(d)['responses']['200']['content']['application/json']['schema']['allOf'].append({'required': ['x']})

    def security_dropped(d):
        d['security'] = d['security'][:1]

    def answer_field_no_longer_promised(d):
        schemas(d)['Envelope']['required'].remove('standing')   # a client reads standing on every answer

    def error_code_no_longer_promised(d):
        schemas(d)['Error']['properties']['error']['required'].remove('code')

    return {f.__name__: f for f in (set_type_needed, group_by_string_dropped, load_data_ref_changed, confirmed_only_removed, confirmed_only_required, query_flag_removed,
                                    query_flag_required, enum_value_removed, enum_added_where_any_string_went, all_of_narrowed, security_dropped,
                                    answer_field_no_longer_promised, error_code_no_longer_promised)}


def problems_between(old: dict, new: dict) -> list:
    problems: list = []
    covers(old.get('paths'), new.get('paths'), 'paths', problems)
    covers(old.get('security'), new.get('security'), 'security', problems)
    old_parts, new_parts = old.get('components', {}), new.get('components', {})
    covers({k: v for k, v in old_parts.items() if k != 'schemas'}, {k: v for k, v in new_parts.items() if k != 'schemas'}, 'components', problems)
    ways, now = directions(old), new_parts.get('schemas', {})
    for name, schema in old_parts.get('schemas', {}).items():
        if name not in now:
            problems.append(f'components.schemas.{name}: gone')
        else:
            covers(schema, now[name], f'components.schemas.{name}', problems, ways[name])
    return problems


class OpenApiTests(unittest.TestCase):
    def test_the_generated_document_is_the_golden_byte_for_byte(self):
        doc = api_v1.openapi()
        self.assertEqual(doc['openapi'], '3.1.0')
        self.assertEqual(rendered(doc), GOLDEN.read_text(encoding='utf-8'), 'regenerate with: python -m ontology_poc_generator.api_v1 openapi > docs/api/openapi-v1.json')
        self.assertEqual(api_v1.openapi_bytes(), GOLDEN.read_bytes())

    def test_the_golden_covers_the_frozen_baseline(self):
        baseline, golden = json.loads(BASELINE.read_text(encoding='utf-8')), json.loads(GOLDEN.read_text(encoding='utf-8'))
        self.assertEqual(baseline['info']['version'], '1.0.0')
        self.assertEqual(golden['info']['version'].split('.')[0], '1')
        self.assertEqual(problems_between(baseline, golden), [])

    def test_the_check_catches_each_breaking_change_of_the_golden(self):
        golden = json.loads(GOLDEN.read_text(encoding='utf-8'))
        self.assertEqual(problems_between(golden, json.loads(GOLDEN.read_text(encoding='utf-8'))), [])
        for name, change in breaking_changes().items():
            changed = copy.deepcopy(golden)
            change(changed)
            self.assertNotEqual(changed, golden, name)
            self.assertTrue(problems_between(golden, changed), name)

    def test_the_check_lets_additions_through(self):
        golden = json.loads(GOLDEN.read_text(encoding='utf-8'))
        grown = copy.deepcopy(golden)
        grown['components']['schemas']['LoadRequest']['properties']['sort'] = {'type': 'string'}   # a new optional field
        grown['components']['schemas']['Condition']['properties']['op']['enum'].append('between')   # a new value
        grown['components']['schemas']['AggregateRequest']['properties']['group_by']['oneOf'].append({'type': 'array'})   # a new form
        grown['paths']['/api/v1/types/{type}']['get']['parameters'].append({'name': 'lang', 'in': 'query', 'required': False, 'schema': {'type': 'string'}})
        grown['paths']['/api/v1/new'] = {'get': {'operationId': 'getNew'}}
        grown['components']['schemas']['LoadRequest']['required'] = []   # a request may ask for less
        grown['components']['schemas']['Standing']['required'] = ['confirmed', 'why']   # an answer may promise more
        grown['components']['schemas']['Definition']['required'] = ['id']   # an answer's schema that had no required list may gain one
        self.assertEqual(problems_between(golden, grown), [])

    def test_the_check_catches_a_removed_field_and_a_new_required_one(self):
        old = {'paths': {'/a': {'post': {'operationId': 'a'}}}, 'components': {'schemas': {'S': {'type': 'object', 'properties': {'x': {}, 'y': {}}, 'required': ['x']}}}}
        for changed in ({'paths': {}, 'components': old['components']},
                        {'paths': old['paths'], 'components': {'schemas': {'S': {'type': 'object', 'properties': {'x': {}}, 'required': ['x']}}}},
                        {'paths': old['paths'], 'components': {'schemas': {'S': {'type': 'object', 'properties': {'x': {}, 'y': {}}, 'required': ['x', 'y']}}}},
                        {'paths': {'/a': {'post': {'operationId': 'b'}}}, 'components': old['components']}):
            problems: list = []
            covers(old['paths'], changed['paths'], 'paths', problems)
            covers(old['components'], changed['components'], 'components', problems)
            self.assertTrue(problems, changed)

    def test_every_operation_is_in_the_role_table_with_its_role(self):
        doc = api_v1.openapi()
        ids = [op['operationId'] for methods in doc['paths'].values() for op in methods.values()]
        self.assertEqual(sorted(ids), sorted(op['operation_id'] for op in api_v1.OPERATIONS))
        self.assertEqual(len(set(ids)), len(ids))
        for op in api_v1.OPERATIONS:
            concrete = re.sub(r'\{[^}]+\}', '7', op['path'])
            self.assertEqual(access.route_role(op['method'], concrete), op['role'], op['path'])
            self.assertTrue(op['path'].startswith('/api/v1/'), op['path'])
        v1_routes = [(m, p) for m, p, _ in access.ROUTES if p.startswith('/api/v1')]
        self.assertEqual(len(v1_routes), 9)
        for method, pattern in v1_routes:
            self.assertTrue(any(op['method'] == method and re.fullmatch(pattern, re.sub(r'\{[^}]+\}', '7', op['path'])) for op in api_v1.OPERATIONS), pattern)
        reads = sorted(op['path'] for op in api_v1.OPERATIONS if op['method'] == 'POST' and op['token'] == 'read')
        logged = sorted(op['path'] for op in api_v1.OPERATIONS if op['method'] == 'POST' and op['token'] == 'logged')
        self.assertEqual(sorted(p for p in access.READ_TOKEN_POSTS if p.startswith('/api/v1/')), reads)
        self.assertEqual(sorted(p for p in access.LOGGED_TOKEN_POSTS if p.startswith('/api/v1/')), logged)

    def test_every_operation_has_a_request_and_a_response_schema_that_resolve(self):
        doc = api_v1.openapi()
        refs = set(re.findall(r'"#/components/schemas/([A-Za-z0-9]+)"', json.dumps(doc)))
        self.assertTrue(refs)
        self.assertEqual(sorted(refs - set(doc['components']['schemas'])), [])
        for path, methods in doc['paths'].items():
            for method, op in methods.items():
                self.assertIn('200', op['responses'], (path, method))
                if method == 'post':
                    self.assertTrue(op['requestBody']['required'], path)
