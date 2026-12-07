"""D-3, verify after write: what a write path stored is read back and given the checks the input was given, and the verdicts must be the same.

For each case a table goes in through a write path that publishes a dataset version; the stored version is read back through the service; and the two are
compared on what the checks before the write looked at: the headers (names, order, how many), the number of rows, every cell as text, and whether the key
column is unique. An exact round trip, not "close".

  upload            a CSV through POST /api/workspace/datasets/upload
  pipeline output   a confirmed pipeline that casts a column and publishes it under a key; the run's own key check (no empty, no repeated keys) is the verdict
                    on the input, and the same question is asked of the rows the output dataset holds

  rule item         a requirement rule item (rule_items) proposed through POST /api/workspace/rule-items and read back through GET; what is stored must be
                    what the validator made of the input, and proposing the stored item again must pass the same checks and change nothing; the use check
                    written with it (rule_levels) is what a read gets and what running it again gives; a reading picked (/choose) is stored as offered, with
                    the picker as its proposer; who started a confirmation is read back as sent
  change record     the clauses a new version of a requirement document changed, recorded when the version is approved and read back through GET
                    /api/workspace/change-walk/history: each clause is word for word in its version, and classing the pair again gives the kind stored
  case check run    a case set and executed records uploaded as datasets (the upload case above covers how a table is stored), checked against rule
                    items through POST /api/workspace/case-check/run and read back through GET: the read is what the run answered, and the cases read back
                    from the stored dataset, judged again by the same code on the same items, give the same verdicts

Not done here: the confirmation of a definition (a type, a relation, a view) re-read against its check; Excel uploads; update-by-key uploads.
A control case (its name says so) must be accepted and published: a control that is refused fails, it does not pass by checking nothing.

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
# --- rule items: (case, the item as proposed, the fields stored otherwise than sent, by design) ------------------------------------------------------------
_STOP = {'form': 'edge', 'term': 'stop_cmd', 'from': '0', 'to': '1'}
RULES = [
    ('plain_control', {'kind': 'state', 'when': {'all': [{'form': 'value', 'term': 'leak_sensor', 'equals': '1'}]}, 'then': [{'form': 'reach', 'state': 'Fault'}]}, {}),
    ('nested_groups', {'kind': 'event', 'when': {'all': [_STOP, {'any': [{'form': 'value', 'term': 'leak_sensor', 'equals': '1'},
                                                                        {'form': 'threshold', 'term': 'tank_level', 'op': 'lt', 'value': 20, 'unit': '%'}]}]},
                       'then': {'ordered': True, 'results': [{'form': 'set', 'term': 'pump_run_cmd', 'to': '0'}, {'form': 'set', 'term': 'inlet_valve_cmd', 'to': '0'}]}}, {}),
    ('decimal_threshold', {'kind': 'state', 'when': {'all': [{'form': 'threshold', 'term': 'line_pressure', 'op': 'ge', 'value': 7.25, 'unit': 'bar'}]},
                           'then': [{'form': 'set', 'term': 'pump_run_cmd', 'to': '0', 'within': {'value': 0.5, 'unit': 's'}}]}, {}),
    ('timer_and_negation', {'kind': 'event', 'when': {'all': [{'form': 'timer', 'after': {'form': 'edge', 'term': 'pump_run_cmd', 'from': '1', 'to': '0'}, 'at_least': {'value': 30, 'unit': 's'}},
                                                              {'form': 'not', 'of': {'form': 'value', 'term': 'leak_sensor', 'equals': '1'}}]},
                            'then': [{'form': 'hold_until', 'term': 'inlet_valve_cmd', 'to': '0', 'until': _STOP}]}, {}),
    ('state_name_other_spelling', {'kind': 'state', 'start': 'Stand-by', 'when': {'all': [{'form': 'value', 'term': 'pump_state', 'equals': 'Stand-by'}]},
                                   'then': [{'form': 'reach', 'state': 'Stand-by'}]},
     {'start': 'Standby', 'when': {'all': [{'form': 'value', 'term': 'pump_state', 'equals': '2'}]}, 'then': {'ordered': False, 'results': [{'form': 'reach', 'state': 'Standby'}]}}),
]
RULE_QUOTE = 'When stop_cmd changes from 0 to 1, the controller shall set the pump run command to 0'

# case -> what was seen on main (a222558c)
# LOSS: the stored version holds less than, or something other than, what was checked. RESPELLED: every value is still there and still distinct, written
# another way (an exact round trip is the criterion, so these are listed too; whether trimming is wanted is a decision to make). ", said": the upload's answer
# and its preview tell the person (read_changes, tests.test_workspace_datasets).
KNOWN: dict[str, str] = {
    'output:trailing_zero': "RESPELLED: cast 2.0 and 3.5; stored ['2', '3.5']",
    'upload:header_suffix_taken': "RESPELLED: sent id, result, result, result_2; stored id, result, result_3, result_2: every cell is kept and the second "
                                  "result is renamed (re-applied from codex/review-20261129, 380716d6). Was LOSS on main 09a097f7: one column's cells were gone",
    'upload:keys_differ_by_a_space': "LOSS, said: sent the keys 'K1' and 'K1 ' (two keys); stored 'K1' twice: a key that was unique in the file repeats in the "
                                     "dataset. Trimming stays (the Leader's call); the upload and its preview name it (read_changes.trimmed_together), and the key "
                                     "check refuses id as a key",
    'upload:cell_with_inner_spaces': "RESPELLED, said: sent ' padded '; stored 'padded' (inner spaces are kept); read_changes.trimmed_cells counts it",
    'upload:header_with_spaces': "RESPELLED, said: sent the header ' amount '; stored 'amount'; read_changes.trimmed_headers names it",
    'upload:headers_differ_by_case': "RESPELLED, said: sent the headers Amount and amount; stored Amount and amount_2; read_changes.renamed_headers names it",
}


# What was stored for each KNOWN case on main, as data: (columns, rows) for an upload, (the run's verdict on the keys, the stored keys) for an output. The case
# stays an expected failure while the round trip is not exact; `test_seen_<kind>_<case>` is an ordinary test that the difference is still this one, so a known
# case that changes (other stored values, a refusal) fails instead of hiding under "expected failure".
# Fixed: output:tiny_decimals and output:eleven_places (cast 1.00000000001 and 1.00000000002, the run said no repeated keys, both were stored as 1.0): the run
# is now refused, saying which keys the stored text would make one (test_output_refused_when_keys_would_be_stored_as_one_says_why).
# codex/review-20261129's header fix (380716d6) is re-applied: SEEN['upload:header_suffix_taken'] is its RESPELLED result.
SEEN = {
    'output:trailing_zero': ({'duplicate_keys': None, 'empty_keys': 0}, ['2', '3.5']),
    'upload:header_suffix_taken': (['id', 'result', 'result_3', 'result_2'], [['K1', 'a', 'b', 'c'], ['K2', 'd', 'e', 'f']]),
    'upload:keys_differ_by_a_space': (['id', 'amount'], [['K1', '10'], ['K1', '20']]),
    'upload:cell_with_inner_spaces': (['id', 'label'], [['K1', 'a  b'], ['K2', 'padded']]),
    'upload:header_with_spaces': (['id', 'amount'], [['K1', '10'], ['K2', '20']]),
    'upload:headers_differ_by_case': (['id', 'Amount', 'amount_2'], [['K1', '10', '11'], ['K2', '20', '21']]),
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

    def observe_upload(self, case):
        """What the service holds after the upload: (columns, rows), or None when the upload was refused and nothing was stored."""
        headers, rows, key = next((h, r, k) for name, h, r, k in UPLOADS if name == case)
        with self.service(gateway=None) as (base, out):
            ann = self.people(base, 'ann')['ann']
            status, body = ann.post('/api/workspace/datasets/upload', {'files': [csv_text_part(case, headers, rows)]})
            if status != 200:
                self.assertNotIn('control', case, f'{case}: a control was refused: {status} {body}')   # a control that is refused has checked nothing
                return None
            return self.stored(ann, case)

    def check_upload(self, case):
        headers, rows, key = next((h, r, k) for name, h, r, k in UPLOADS if name == case)
        got = self.observe_upload(case)
        if got is None:
            return   # refused before anything was stored: nothing to disagree with
        columns, kept = got
        said = f'{case}: sent {headers} {rows}, stored {columns} {kept}'
        self.assertEqual(columns, headers, said)
        self.assertEqual(kept, rows, said)
        at = headers.index(key)
        self.assertEqual(unique(r[at] for r in kept), unique(r[at] for r in rows), said)

    def observe_output(self, case):
        """(the run's verdict on the keys, the keys the output dataset holds), or None when the run failed and published nothing."""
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
            self.last_run = run
            if status != 200 or run.get('status') != 'success':
                self.assertNotIn('control', case, f'{case}: a control run failed: {status} {run.get("status")} {run.get("error")}')
                self.assertNotEqual(ann.get('/api/workspace/datasets/published')[0], 200, 'a failed run published a version')
                return None
            checked = next(node['output'] for node in run['nodes'] if node['id'] == 'out')
            columns, kept = self.stored(ann, 'published')
        at = columns.index('decimal_key')
        return {k: checked.get(k) for k in ('duplicate_keys', 'empty_keys')}, [r[at] for r in kept]

    def check_output(self, case):
        values = next(v for name, v in OUTPUTS if name == case)
        got = self.observe_output(case)
        if got is None:
            return   # the run failed and published nothing: a refusal is a verdict the stored data cannot contradict
        checked, published = got
        said = f'{case}: cast {values}, the run said {checked}, stored {published}'
        self.assertEqual(len(published), len(values), said)
        self.assertEqual(unique(published), not checked.get('duplicate_keys'), said)   # the run's verdict on the keys holds for the keys that were stored
        self.assertEqual(sorted(Decimal(v) for v in published), sorted(Decimal(v) for v in values), said)   # every number is the number that was checked
        self.assertEqual(sorted(published), sorted(values), said)   # and is written as it was

    def check_rule(self, case):
        from tests.test_rule_items import STATES, dosing_basis, passage_of
        sent, respelled = next((s, r) for name, s, r in RULES if name == case)
        with self.service(gateway=None) as (base, out):
            team = self.people(base, 'ann', 'bob')
            ann = team['ann']
            doc = dosing_basis(ann, team['bob'])
            payload = {'document': doc['id'], 'passage': passage_of(ann, doc, RULE_QUOTE), 'quote': RULE_QUOTE, 'suffix': 'v', 'vocabulary': 'term', 'states': STATES, **sent}
            status, written = ann.post('/api/workspace/rule-items', payload)
            self.assertEqual(status, 200, f'{case}: {written}')   # every case here is accepted: a refusal would check nothing
            status, stored = ann.get('/api/workspace/rule-items/' + written['id'].replace(':', '%3A'))
            self.assertEqual(status, 200, stored)
            expected = {'start': None, 'links': [], **sent, 'then': sent['then'] if isinstance(sent['then'], dict) else {'ordered': False, 'results': sent['then']}, **respelled}
            said = f'{case}: sent {sent}, stored {stored}'
            self.assertEqual({k: stored[k] for k in expected}, expected, said)   # stored is the input, but for what the case lists as read through the state map
            self.assertEqual(stored, written, said)   # what the write answered is what a read gets
            again = {**payload, **{k: stored[k] for k in ('kind', 'start', 'when', 'then', 'links')}}
            status, rewritten = ann.post('/api/workspace/rule-items', again)
            self.assertEqual(status, 200, said)   # the stored item passes the checks the input passed
            self.assertEqual((rewritten['id'], rewritten['version'], rewritten['questions']), (stored['id'], stored['version'], stored['questions']), said)   # and is the same item

    def test_rule_change_record(self):
        """A change record (change_walk): approving a new version of a requirement document writes one record per changed clause. Read back through the
        service, each holds clauses that are word for word in the old and the new text, and classing its old and new clause again gives the kind stored."""
        from urllib.parse import quote
        from ontology_poc_generator import change_walk
        from tests.test_change_walk import SPEC_V2
        from tests.test_rule_items import SPEC, SPEC_NAME, dosing_basis, part
        with self.service(gateway=None) as (base, out):
            team = self.people(base, 'ann', 'bob')
            ann, bob = team['ann'], team['bob']
            doc = dosing_basis(ann, bob)
            status, newer = ann.post('/api/workspace/documents/upload', part(SPEC_NAME, SPEC_V2))
            self.assertEqual(status, 200, newer)
            status, approved = bob.post('/api/workspace/documents/confirm', {'id': newer['id'], 'version': newer['version']})
            self.assertEqual(status, 200, approved)
            status, stored = ann.get('/api/workspace/change-walk/history?document=' + quote(doc['id'], safe=''))
            self.assertEqual(status, 200, stored)
            records = stored['records']
            self.assertEqual(len(records), 5)   # four numbered clauses and the title
            for r in records:
                said = f'stored {r}'
                self.assertEqual((r['approved_by'], r['version'], r['from_n'], r['to_n']), ('Bob', approved['version'], 1, 2), said)
                self.assertTrue(r['old'] is None or r['old']['text'] in SPEC, said)
                self.assertTrue(r['new'] is None or r['new']['text'] in SPEC_V2, said)
                self.assertEqual(change_walk.kind_of(r['old'] and r['old']['text'], r['new'] and r['new']['text']), r['kind'], said)

    def test_rule_case_check_read_back(self):
        """A case check run (case_check) is kept and read back: what GET gives is what the run answered, and the cases as the stored dataset holds them, judged
        again by the pure code on the same items, give the same verdict, case by case."""
        import csv
        import io
        from urllib.parse import quote
        from ontology_poc_generator import case_check
        from ontology_poc_generator.grammars import plain
        from tests.test_case_check import CASES_TEXT, RECORDS, items
        from tests.test_rule_items import FIXTURE, ITEMS, STATE_NAMES, STATES, VOCABULARY, part, passage_of
        kept = ('R1.1', 'R2.1', 'R4.1')
        with self.service(gateway=None) as (base, out):
            team, doc = self.dosing(base)
            ann, bob = team['ann'], team['bob']
            for e in ITEMS:
                if e['clause'] not in kept:
                    continue
                payload = {'document': doc['id'], 'passage': passage_of(ann, doc, e['quote']), 'quote': e['quote'], 'vocabulary': 'term', 'states': STATES,
                           **{k: v for k, v in e.items() if k in ('kind', 'start', 'when', 'then')}}
                status, made = ann.post('/api/workspace/rule-items', payload)
                self.assertEqual(status, 200, made)
                status, done = bob.post('/api/workspace/rule-items/confirm', {'id': made['id'], 'version': made['version'], 'answered': [q['key'] for q in made['questions']]})
                self.assertEqual(status, 200, done)
            for name, text in (('external-cases.csv', CASES_TEXT), ('executed-records.csv', (FIXTURE / 'executed-records.csv').read_text(encoding='utf-8'))):
                status, body = ann.post('/api/workspace/datasets/upload', {'files': [part(name, text)]})
                self.assertEqual(status, 200, body)
            status, ran = ann.post('/api/workspace/case-check/run', {'document': doc['id'], 'cases': 'external-cases', 'records': 'executed-records'})
            self.assertEqual(status, 200, ran)
            status, read = bob.get('/api/workspace/case-check?document=' + quote(doc['id'], safe=''))
            self.assertEqual(status, 200, read)
            self.assertEqual(read, ran)   # what the write answered is what a read gets
            columns, rows = self.stored(ann, 'external-cases')
            self.assertEqual(len(rows), 24)
            back = [plain.read_case(dict(zip(columns, r))) for r in rows]
            sent = [plain.read_case(r) for r in csv.DictReader(io.StringIO(CASES_TEXT))]
            self.assertEqual(back, sent)   # the cases the stored dataset holds are the cases sent
            fixture = {i: v for i, v in items().items() if v['clause'] in kept}
            again = case_check.judge(back, RECORDS, fixture, VOCABULARY, STATE_NAMES, 1)
            self.assertEqual([(v['id'], v['verdict'], [c['ok'] for c in v['checks']], v['cells']) for v in again['verdicts']],
                             [(v['id'], v['found_then'], [c['ok'] for c in v['checks']], v['cells']) for v in read['run']['verdicts']])

    def dosing(self, base):
        """ann and bob (and carl) with the dosing basis confirmed: (team, the specification)."""
        from tests.test_rule_items import dosing_basis
        team = self.people(base, 'ann', 'bob', 'carl')
        return team, dosing_basis(team['ann'], team['bob'])

    def test_rule_use_check_read_back(self):
        """The use check written when an item is proposed (rule_levels) is what a read gets, and running it again on the stored item gives the same verdict."""
        from ontology_poc_generator import rule_levels
        from tests.test_rule_items import STATE_NAMES, STATES, VOCABULARY, passage_of
        with self.service(gateway=None) as (base, out):
            team, doc = self.dosing(base)
            ann = team['ann']
            for suffix, sent in (('u', RULES[1][1]), ('f', {**RULES[0][1], 'when': {'all': [{'form': 'threshold', 'term': 'tank_level', 'op': 'lt', 'value': 10},
                                                                                         {'form': 'threshold', 'term': 'tank_level', 'op': 'lt', 'value': 15}]}})):
                payload = {'document': doc['id'], 'passage': passage_of(ann, doc, RULE_QUOTE), 'quote': RULE_QUOTE, 'suffix': suffix, 'vocabulary': 'term', 'states': STATES, **sent}
                status, written = ann.post('/api/workspace/rule-items', payload)
                self.assertEqual(status, 200, written)
                status, stored = ann.get('/api/workspace/rule-items/' + written['id'].replace(':', '%3A'))
                self.assertEqual(status, 200, stored)
                self.assertEqual(stored['use_check'], written['use_check'])
                again = rule_levels.use_check({k: stored[k] for k in ('kind', 'start', 'when', 'then', 'links')}, VOCABULARY, STATE_NAMES)
                self.assertEqual((again['status'], again['conditions']), (stored['use_check']['status'], [{k: v for k, v in c.items() if k not in ('says', 'why')} for c in stored['use_check']['conditions']]))
                self.assertEqual(stored['use_check']['status'], 'passed' if suffix == 'u' else 'failed')   # one of each: a check that always passed would compare nothing

    def test_rule_reading_choice_read_back(self):
        """A reading picked through POST /api/workspace/rule-items/choose is stored as the reading that was offered, with the picker as its proposer."""
        import json
        from pathlib import Path
        from tests.test_rule_items import STATES, passage_of
        sentences = json.loads((Path(__file__).resolve().parent / 'fixtures' / 'dosing' / 'readings-v1.json').read_text(encoding='utf-8'))['sentences']
        with self.service(gateway=None) as (base, out):
            team, doc = self.dosing(base)
            ann, bob = team['ann'], team['bob']
            for n, s in enumerate(sentences):
                payload = {'document': doc['id'], 'passage': passage_of(ann, doc, s['quote']), 'quote': s['quote'], 'suffix': f'r{n}', 'vocabulary': 'term', 'states': STATES, 'readings': s['readings']}
                status, written = ann.post('/api/workspace/rule-items', payload)
                self.assertEqual(status, 200, written)
                pick = n % 2
                status, chosen = bob.post('/api/workspace/rule-items/choose', {'id': written['id'], 'version': written['version'], 'reading': pick})
                self.assertEqual(status, 200, chosen)
                status, stored = bob.get('/api/workspace/rule-items/' + written['id'].replace(':', '%3A'))
                self.assertEqual(status, 200, stored)
                self.assertEqual(stored, chosen)   # read as the person who wrote it
                offered = written['readings'][pick]
                self.assertEqual({k: stored[k] for k in ('kind', 'start', 'when', 'then', 'links')}, {k: offered[k] for k in ('kind', 'start', 'when', 'then', 'links')}, s['clause'])
                self.assertEqual((stored['chosen'], stored['proposed_by'], stored['readings']), (pick, 'Bob', written['readings']))

    def test_rule_confirmation_started_read_back(self):
        """Who started a confirmation (a person on their own, or a prompt or notice from the system) is read back as it was sent."""
        from tests.test_rule_items import STATES, passage_of
        with self.service(gateway=None) as (base, out):
            team, doc = self.dosing(base)
            ann, bob = team['ann'], team['bob']
            for suffix, started in (('s', 'system'), ('o', 'own')):
                payload = {'document': doc['id'], 'passage': passage_of(ann, doc, RULE_QUOTE), 'quote': RULE_QUOTE, 'suffix': suffix, 'vocabulary': 'term', 'states': STATES, **RULES[0][1]}
                status, written = ann.post('/api/workspace/rule-items', payload)
                self.assertEqual(status, 200, written)
                status, confirmed = bob.post('/api/workspace/rule-items/confirm', {'id': written['id'], 'version': written['version'], 'answered': [], 'started': started})
                self.assertEqual(status, 200, confirmed)
                status, stored = ann.get('/api/workspace/rule-items/' + written['id'].replace(':', '%3A'))
                self.assertEqual(status, 200, stored)
                self.assertEqual(stored['confirmation'], confirmed['confirmation'])
                self.assertEqual(stored['confirmation']['started'], started)

    def check_seen(self, kind, case):
        self.assertEqual(getattr(self, f'observe_{kind}')(case), SEEN[f'{kind}:{case}'], f'{kind}:{case}: the known difference is not the one recorded in SEEN')

    def test_output_refused_when_keys_would_be_stored_as_one_says_why(self):
        for case, values in [('eleven_places', ['1.00000000001', '1.00000000002']), ('tiny_decimals', ['0.00000000001', '0.00000000002'])]:
            self.assertIsNone(self.observe_output(case), case)
            self.assertEqual(self.last_run['status'], 'failed')
            for v in values:
                self.assertIn(v, self.last_run['error'], case)
            self.assertIn('10', self.last_run['error'])   # the places a dataset keeps

    def test_seen_and_known_name_the_same_cases(self):
        self.assertEqual(set(SEEN), set(KNOWN))
        self.assertLessEqual(set(KNOWN), {f'upload:{c[0]}' for c in UPLOADS} | {f'output:{c[0]}' for c in OUTPUTS})


def _test(kind, case):
    def test(self):
        getattr(self, f'check_{kind}')(case)
    test.__name__ = f'test_{kind}_{case}'
    return unittest.expectedFailure(test) if f'{kind}:{case}' in KNOWN else test


def _seen(kind, case):
    def test(self):
        self.check_seen(kind, case)
    test.__name__ = f'test_seen_{kind}_{case}'
    return test


for _known in KNOWN:
    setattr(VerifyAfterWrite, 'test_seen_{}_{}'.format(*_known.split(':')), _seen(*_known.split(':')))
for _case, *_ in UPLOADS:
    setattr(VerifyAfterWrite, f'test_upload_{_case}', _test('upload', _case))
for _case, _ in OUTPUTS:
    setattr(VerifyAfterWrite, f'test_output_{_case}', _test('output', _case))
for _case, *_ in RULES:
    setattr(VerifyAfterWrite, f'test_rule_{_case}', (lambda case: lambda self: self.check_rule(case))(_case))


def load_tests(loader, standard, pattern):
    return unittest.TestSuite(VerifyAfterWrite(name) for name in sorted(vars(VerifyAfterWrite)) if name.startswith(('test_upload_', 'test_output_', 'test_rule_', 'test_seen_')))   # not the inherited pipeline tests


if __name__ == '__main__':
    unittest.main()
