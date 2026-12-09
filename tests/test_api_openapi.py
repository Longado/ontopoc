"""The /api/v1 contract (card object-set-api-sdk §2.6): the OpenAPI 3.1 document is generated from the operation table, equals docs/api/openapi-v1.json byte
for byte, and covers the v1.0.0 baseline frozen at first ship (every path, operation, request field and response property; no new required field). Every
operation is in the role table with its role, and the token lists hold exactly the v1 POSTs a read token may make or have logged."""
from __future__ import annotations

import json
from pathlib import Path
import re
import unittest

from ontology_poc_generator import access, api_v1

DOCS = Path(__file__).resolve().parents[1] / 'docs' / 'api'
GOLDEN, BASELINE = DOCS / 'openapi-v1.json', DOCS / 'openapi-v1.0.0.json'


def rendered(doc: dict) -> str:
    return json.dumps(doc, sort_keys=True, indent=2, ensure_ascii=False) + '\n'


def covers(old, new, at: str, problems: list) -> None:
    """`new` keeps everything `old` holds: its keys and properties, and no required field `old` did not require."""
    if isinstance(old, dict) and isinstance(new, dict):
        for key, value in old.items():
            if key == 'required' and isinstance(value, list):
                extra = sorted(set(new.get('required', [])) - set(value))
                if extra:
                    problems.append(f'{at}: newly required {extra}')
            elif key not in new:
                problems.append(f'{at}.{key}: gone')
            else:
                covers(value, new[key], f'{at}.{key}', problems)
        if 'properties' in new and 'properties' not in old and new.get('required'):
            problems.append(f'{at}: required fields where there were none')
    elif isinstance(old, list) and isinstance(new, list):
        if all(not isinstance(v, (dict, list)) for v in old):
            missing = [v for v in old if v not in new]
            if missing and not at.endswith('.required'):
                problems.append(f'{at}: lost {missing}')
    elif old != new and not at.endswith(('.description', '.summary')):
        problems.append(f'{at}: {old!r} became {new!r}')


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
        problems: list = []
        covers(baseline['paths'], golden['paths'], 'paths', problems)
        covers(baseline['components'], golden['components'], 'components', problems)
        self.assertEqual(problems, [])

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
