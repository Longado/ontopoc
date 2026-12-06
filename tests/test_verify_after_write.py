"""D-3, verify after write: what a write path stored is read back and given the checks the input was given, and the verdicts must be the same.

For each case a table goes in through a write path that publishes a dataset version; the stored version is read back through the service; and the two are
compared on what the checks before the write looked at: the headers (names, order, how many), the number of rows, every cell as text, and whether the key
column is unique. An exact round trip, not "close".

  upload            a CSV through POST /api/workspace/datasets/upload
  pipeline output   a confirmed pipeline that casts a column and publishes it under a key; the run's own key check (no empty, no repeated keys) is the verdict
                    on the input, and the same question is asked of the rows the output dataset holds

Not done here: the confirmation of a definition (a type, a relation, a view) re-read against its check; Excel uploads; update-by-key uploads.

Disagreements found on main are real defects: each is in KNOWN with what was seen and is an expected failure. No product code is changed here."""
import base64
import unittest
from decimal import Decimal

from tests.test_pipeline_server import PIPELINES, PipelineServerTests

# --- upload: (case, headers, rows, key column) -------------------------------------------------------------------------------------------------------------
UPLOADS = [
    ('plain_control', ['id', 'amount', 'label'], [['K1', '10', 'first'], ['K2', '20', 'second']], 'id'),
    ('number_spellings', ['id', 'amount'], [['K1', '2.0'], ['K2', '0.00000000001'], ['K3', '0.00000000002'], ['K4', '007'], ['K5', '1.50']], 'id'),
    ('long_integer', ['id', 'amount'], [['K1', '9007199254740993'], ['K2', '9007199254740992']], 'id'),
    ('keys_differ_by_a_space', ['id', 'amount'], [['K1', '10'], ['K1 ', '20']], 'id'),
    ('cell_with_inner_spaces', ['id', 'label'], [['K1', 'a  b'], ['K2', ' padded ']], 'id'),
    ('header_suffix_taken', ['id', 'result', 'result', 'result_2'], [['K1', 'a', 'b', 'c'], ['K2', 'd', 'e', 'f']], 'id'),
    ('header_with_spaces', ['id', ' amount '], [['K1', '10'], ['K2', '20']], 'id'),
    ('headers_differ_by_case', ['id', 'Amount', 'amount'], [['K1', '10', '11'], ['K2', '20', '21']], 'id'),
]
# --- pipeline output: (case, the raw values cast to decimal and published as the key) --------------------------------------------------------------------------
OUTPUTS = [
    ('ordinary_decimals_control', ['1.25', '2.5', '10.125']),
    ('tiny_decimals', ['0.00000000001', '0.00000000002']),
    ('trailing_zero', ['2.0', '3.5']),
    ('eleven_places', ['1.00000000001', '1.00000000002']),
]

# case -> what was seen on main (a222558c)
# LOSS: the stored version holds less than, or something other than, what was checked. RESPELLED: every value is still there and still distinct, written
# another way, and nothing tells the person (an exact round trip is the criterion, so these are listed too; whether trimming is wanted is a decision to make).
KNOWN: dict[str, str] = {
    'output:tiny_decimals': "LOSS: cast 0.00000000001 and 0.00000000002; the run succeeded saying no repeated keys; stored ['0.0', '0.0'] (review of 2026-11-29, High, open)",
    'output:eleven_places': "LOSS: cast 1.00000000001 and 1.00000000002; the run succeeded saying no repeated keys; stored ['1.0', '1.0']",
    'output:trailing_zero': "RESPELLED: cast 2.0 and 3.5; stored ['2', '3.5']",
    'upload:header_suffix_taken': "LOSS: sent id, result, result, result_2 (four columns); stored id, result, result_2 (three): one column's cells are gone "
                                  '(review of 2026-11-29, fixed on codex/review-20261129, not merged here)',
    'upload:keys_differ_by_a_space': "LOSS: sent the keys 'K1' and 'K1 ' (two keys); stored 'K1' twice: a key that was unique in the file repeats in the dataset",
    'upload:cell_with_inner_spaces': "RESPELLED: sent ' padded '; stored 'padded' (inner spaces are kept)",
    'upload:header_with_spaces': "RESPELLED: sent the header ' amount '; stored 'amount'",
    'upload:headers_differ_by_case': "RESPELLED: sent the headers Amount and amount; stored Amount and amount_2",
}


def unique(values) -> bool:
    return len(set(values)) == len(list(values))


def csv_text_part(name, headers, rows) -> dict:
    text = ''.join(','.join(line) + '\n' for line in [headers, *rows])
    return {'filename': f'{name}.csv', 'content_base64': base64.b64encode(text.encode('utf-8')).decode()}


class VerifyAfterWrite(PipelineServerTests):
    def stored(self, client, name):
        status, dataset = client.get('/api/workspace/datasets/' + name)
        self.assertEqual(status, 200, dataset)
        return dataset['preview']['columns'], [['' if v is None else str(v) for v in row] for row in dataset['preview']['rows']]

    def check_upload(self, case):
        headers, rows, key = next((h, r, k) for name, h, r, k in UPLOADS if name == case)
        with self.service(gateway=None) as (base, out):
            ann = self.people(base, 'ann')['ann']
            status, body = ann.post('/api/workspace/datasets/upload', {'files': [csv_text_part(case, headers, rows)]})
            if status != 200:
                return   # refused before anything was stored: nothing to disagree with
            columns, kept = self.stored(ann, case)
        said = f'{case}: sent {headers} {rows}, stored {columns} {kept}'
        self.assertEqual(columns, headers, said)
        self.assertEqual(kept, rows, said)
        at = headers.index(key)
        self.assertEqual(unique(r[at] for r in kept), unique(r[at] for r in rows), said)

    def check_output(self, case):
        values = next(v for name, v in OUTPUTS if name == case)
        spec = {'steps': [{'id': 'source', 'type': 'input', 'dataset': 'decimal_input'},
                          {'id': 'cast', 'type': 'transform', 'from': 'source', 'operators': [{'op': 'cast', 'column': 'raw', 'to': 'decimal', 'as': 'decimal_key'}]},
                          {'id': 'out', 'type': 'output', 'from': 'cast', 'name': 'published', 'key': {'columns': ['decimal_key']}}]}
        with self.service(gateway=None) as (base, out):
            team = self.people(base, 'ann', 'bob')
            ann, bob = team['ann'], team['bob']
            status, body = ann.post('/api/workspace/datasets/upload', {'files': [csv_text_part('decimal_input', ['raw'], [[v] for v in values])]})
            self.assertEqual(status, 200, body)
            self.make(ann, spec, 'published')
            status, body = self.confirm(bob, 'published')
            self.assertEqual(status, 200, body)
            status, run = ann.post(PIPELINES + '/run', {'id': 'published'})
            if status != 200 or run.get('status') != 'success':
                self.assertNotEqual(ann.get('/api/workspace/datasets/published')[0], 200, 'a failed run published a version')
                return   # the run failed and published nothing: a refusal is a verdict the stored data cannot contradict
            checked = next(node['output'] for node in run['nodes'] if node['id'] == 'out')
            columns, kept = self.stored(ann, 'published')
        at = columns.index('decimal_key')
        published = [r[at] for r in kept]
        said = f'{case}: cast {values}, the run said {({k: checked.get(k) for k in ("duplicate_keys", "empty_keys")})}, stored {published}'
        self.assertEqual(len(published), len(values), said)
        self.assertEqual(unique(published), not checked.get('duplicate_keys'), said)   # the run's verdict on the keys holds for the keys that were stored
        self.assertEqual(sorted(Decimal(v) for v in published), sorted(Decimal(v) for v in values), said)   # every number is the number that was checked
        self.assertEqual(sorted(published), sorted(values), said)   # and is written as it was


def _test(kind, case):
    def test(self):
        getattr(self, f'check_{kind}')(case)
    test.__name__ = f'test_{kind}_{case}'
    return unittest.expectedFailure(test) if f'{kind}:{case}' in KNOWN else test


for _case, *_ in UPLOADS:
    setattr(VerifyAfterWrite, f'test_upload_{_case}', _test('upload', _case))
for _case, _ in OUTPUTS:
    setattr(VerifyAfterWrite, f'test_output_{_case}', _test('output', _case))


def load_tests(loader, standard, pattern):
    return unittest.TestSuite(VerifyAfterWrite(name) for name in sorted(vars(VerifyAfterWrite)) if name.startswith(('test_upload_', 'test_output_')))   # not the inherited pipeline tests


if __name__ == '__main__':
    unittest.main()
