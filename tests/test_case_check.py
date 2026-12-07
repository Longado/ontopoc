"""Case check (B4, P0.6 and P0.7 of Definition A): a case set made elsewhere, held against the confirmed rule items of a requirement document.

Walked on the invented dosing-pump controller (tests/fixtures/dosing): 24 external cases (external-cases.csv), 10 clean and 14 with planted defects (3 written
for another version, 2 with a value no passed run saw, 3 negatives that cannot fail, 2 that leave another requirement's effect unasserted, 2 whose purpose
names a value the case does not, 2 resting on a default), and 46 executed records (executed-records.csv: 40 passed, 6 failed). The fixture proves mechanics only:
it is synthetic, and says nothing about whether anyone's real case sets have these defects or whether anyone wants this check.

- Every case gets a verdict with a reason per check; every expected cell is marked rule, evidence or default, and the number of defaults heads the result.
- A case fails only on errors; notes are shown and never fail it (the precision fix, tests/test_check_precision.py: on an independent case set most flags
  were false alarms). By design some planted defects are now notes: a step value no passed run gave (D04, D05) is coverage, the purpose check reads names
  only (D11, D12), and an effect left out that another case of the set asserts where the same conditions fired (D09, D10: C07 and D02 assert R11.1's
  Fault on a leak, C03 asserts R2.1's run command) is a single-purpose case, not a defect. Each is still found, at that severity, and D09 and D10 alone
  are errors. C07 and D09 assert R5.1's three results, which follow "in that order": the plain columns cannot state an order, so each carries a note
  that it cannot check it (D27: a case-level error is only what the author could fix in the case's own grammar), and the order of R5.1's results is a
  required check always omitted.
- A default is never reported as evidence ("seen in a passed run"): a failed record, a value seen without its time, or an expected value only ever given
  as a step, does not count.
- What a run scores has denominators: defects by kind over the cases, omissions (required checks of the confirmed items no passing case covers) over the
  required checks, values without justified support over all values. A small case set cannot look good.
- Each verdict carries the level of what it rests on ("none" when it rests on nothing, never "confirmed"); when any rule item of the document is added,
  sent back, changed or removed, every verdict needs another look.
- No model is called anywhere here."""
import base64
import csv
import io
import unittest
from pathlib import Path
from urllib.parse import quote as url_quote

from unittest import mock

from ontology_poc_generator import access, case_check
from ontology_poc_generator.grammars import plain
from ontology_poc_generator.lang import speaking
from tests.test_rule_items import FIXTURE, ITEMS, SPEC, SPEC_NAME, STATE_NAMES, VOCABULARY, DosingCase, part
from tests.test_rule_levels import IDS, REFERRED, stored

CASES_TEXT = (FIXTURE / 'external-cases.csv').read_text(encoding='utf-8')
RECORDS_TEXT = (FIXTURE / 'executed-records.csv').read_text(encoding='utf-8')
CASES = [plain.read_case(r) for r in csv.DictReader(io.StringIO(CASES_TEXT))]
RECORDS = [plain.read_record(r) for r in csv.DictReader(io.StringIO(RECORDS_TEXT))]
CLEAN = [f'C{n:02d}' for n in range(1, 11)]
PLANTED = {'wrong_version': ['D01', 'D02', 'D03'], 'value_never_seen': ['D04', 'D05'], 'negative_cannot_fail': ['D06', 'D07', 'D08'],
           'effect_not_asserted': ['D09', 'D10'], 'purpose_terms_differ': ['D11', 'D12'], 'rests_on_default': ['D13', 'D14']}
# the severity each planted defect is found at in the whole set (the precision fix: see the module docstring)
SEVERITY = {'wrong_version': 'error', 'value_never_seen': 'note', 'negative_cannot_fail': 'error', 'effect_not_asserted': 'note',
            'purpose_terms_differ': 'note', 'rests_on_default': 'error'}
UNORDERED = ['C07', 'D09']   # each asserts R5.1's results, which follow in order: a note that it cannot check the order (see the module docstring)
# Planted negatives whose expected values were "seen in a passed run" only in runs of other steps: since that label needs a run of the case's own trigger
# and cited conditions, each is a default resting on the case's reading, shown as a note (value_never_seen, rests_on_default) and never failing the case.
# D06: pump_run_cmd=1 (no passed run gives mode 2 with the flow sensor said, and nothing in the case sets the run command); D08: pump_state=Fault (as its
# steps leave it) and inlet_valve_cmd=1 (nothing in the case sets it; T22, T23 and T25 saw it open in Fault after other steps). Both still fail on their
# planted error alone.
READ = {'D06': ['pump_run_cmd=1'], 'D08': ['pump_state=Fault', 'inlet_valve_cmd=1']}
READ_KINDS = ('value_never_seen', 'rests_on_default')
FAILING = sorted(i for k, ids in PLANTED.items() if SEVERITY[k] == 'error' for i in ids)
URL = '/api/workspace/case-check'
NO_FORM = 'R12.2'


def items(levels=None, drafted=()) -> dict:
    """The fixture's rule items as judge() reads them: every one confirmed but the one that fits no form, unless named in `drafted`."""
    out = {}
    for e in ITEMS:
        confirmed = e['clause'] != NO_FORM and e['clause'] not in drafted
        out[IDS[e['clause']]] = {'content': stored(e), 'clause': e['clause'], 'level': (levels or {}).get(e['clause'], 'confirmed' if confirmed else 'drafted'),
                                 'confirmed': confirmed, 'referred': REFERRED}
    return out


def judged(cases=None, records=None, **more) -> dict:
    return case_check.judge(CASES if cases is None else cases, RECORDS if records is None else records, items(**more), VOCABULARY, STATE_NAMES, 1)


def verdict(result: dict, case_id: str) -> dict:
    return next(v for v in result['verdicts'] if v['id'] == case_id)


def kinds(v: dict) -> list[str]:
    """The kinds of the errors in a verdict: what fails it."""
    return [case_check.KINDS[c['check']] for c in v['checks'] if case_check.severity(c) == 'error']


def notes(v: dict) -> list[str]:
    """The kinds of the notes in a verdict: shown, never failing it."""
    return [case_check.KINDS[c['check']] for c in v['checks'] if case_check.severity(c) == 'note']


class GrammarTests(unittest.TestCase):
    def test_the_plain_grammar_reads_steps_cells_and_a_column_mapping(self):
        steps, bad = plain.read_steps('pump_state=Standby; start_cmd=0->1; wait 20 s\nflow_rate=8 for 3 s; nonsense here')
        self.assertEqual(steps, [{'term': 'pump_state', 'value': 'Standby'}, {'term': 'start_cmd', 'value': '1', 'from': '0'}, {'wait_ms': 20000.0},
                                 {'term': 'flow_rate', 'value': '8', 'held_ms': 3000.0}])
        self.assertEqual(bad, ['nonsense here'])   # kept as a problem, never guessed
        cells, bad = plain.read_cells('pump_run_cmd=0 within 200 ms; leak_alarm=1')
        self.assertEqual([(c['term'], c['value'], c.get('within_ms')) for c in cells], [('pump_run_cmd', '0', 200.0), ('leak_alarm', '1', None)])
        row = {'Case': 'X1', 'Goal': 'g', 'Covers': 'R1.1, R2.1', 'Spec': '1', 'Do': 'dose_mode=5', 'Then': 'pump_run_cmd=0'}
        mapping = plain.columns_of({'id': 'Case', 'purpose': 'Goal', 'requirements': 'Covers', 'version': 'Spec', 'steps': 'Do', 'expected': 'Then'}, plain.COLUMNS)
        case = plain.read_case(row, mapping)
        self.assertEqual((case['id'], case['requirements'], case['version'], case['problems']), ('X1', ['R1.1', 'R2.1'], '1', []))
        with self.assertRaises(ValueError):
            plain.columns_of({'colour': 'x'}, plain.COLUMNS)
        with self.assertRaises(plain.SharedColumn) as caught:   # two fields read from one column: refused, naming both
            plain.columns_of({'observed': 'steps'}, plain.RECORD_COLUMNS)
        self.assertEqual((caught.exception.fields, caught.exception.column), (['steps', 'observed'], 'steps'))

    def test_the_fixture_is_what_the_report_says(self):
        self.assertEqual(len(CASES), 24)
        self.assertEqual([c['id'] for c in CASES], CLEAN + sorted(i for ids in PLANTED.values() for i in ids))
        self.assertEqual(sum(r['outcome'] == 'passed' for r in RECORDS), 40)
        self.assertEqual(sum(r['outcome'] == 'failed' for r in RECORDS), 6)
        self.assertEqual([c for c in CASES + RECORDS if c['problems']], [])


class JudgeTests(unittest.TestCase):
    """The pure core, on the fixture's items as the validator stores them."""

    @classmethod
    def setUpClass(cls):
        cls.result = judged()

    def test_the_ten_clean_cases_pass(self):
        for case_id in CLEAN:
            v = verdict(self.result, case_id)
            self.assertEqual((v['verdict'], kinds(v)), ('passes', []), case_id)
            self.assertEqual('order_not_checked' in notes(v), case_id in UNORDERED, case_id)
            self.assertEqual(v['level'], 'confirmed')
        # 14 planted defects: the 8 at error level fail their case, the 6 now notes by design (D04, D05, D09, D10, D11, D12) pass with their note
        self.assertEqual((self.result['passes'], self.result['fails'], self.result['cases']), (16, 8, 24))
        self.assertEqual([v['id'] for v in self.result['verdicts'] if v['verdict'] == 'fails'], FAILING)

    def planted(self, kind: str):
        level = SEVERITY[kind]
        for case_id in PLANTED[kind]:
            v = verdict(self.result, case_id)
            found = ((kinds(v), [k for k in notes(v) if not (case_id in READ and k in READ_KINDS)]) if level == 'error'
                     else ([k for k in notes(v) if not (case_id in UNORDERED and k == 'order_not_checked')], kinds(v)))
            self.assertEqual(found, ([kind], []), case_id)   # found, at its severity, and as that kind alone (R5.1's order and READ's notes apart)
            self.assertEqual(v['verdict'], 'fails' if level == 'error' else 'passes', case_id)
            with speaking('en'):
                said = case_check.says(next(c for c in v['checks'] if case_check.severity(c) == level))
            self.assertTrue(said)
        read = len(READ) if kind in READ_KINDS else 0   # D06 and D08 note each of these kinds (READ)
        self.assertEqual(self.result['errors' if level == 'error' else 'notes']['by_kind'][kind], len(PLANTED[kind]) + (read if level == 'note' else 0))
        self.assertEqual(self.result['notes' if level == 'error' else 'errors']['by_kind'][kind], read if level == 'error' else 0)

    def test_a_case_written_for_another_version_is_found(self):
        self.planted('wrong_version')
        with speaking('en'):
            self.assertEqual(case_check.says(verdict(self.result, 'D01')['checks'][0]), 'Written for version 2; the rule items stand on version 1')

    def test_a_value_no_passed_record_saw_is_found(self):
        """A note now (precision fix): a step value no passed run gave is coverage, a boundary is new by design (adjudicated TC-009, 028, 034, 091, 097)."""
        self.planted('value_never_seen')   # D04: line_pressure=9.5 was seen only in a failed run, which does not count
        check = next(c for c in verdict(self.result, 'D04')['checks'] if c['check'] == 'values_seen')
        self.assertEqual((check['facts']['steps'], check['severity']), (['line_pressure=9.5'], 'note'))

    def test_a_negative_that_cannot_fail_is_found(self):
        self.planted('negative_cannot_fail')
        for case_id in ('C02', 'C04', 'C06', 'C09'):   # the clean negatives each make one condition false alone
            check = next(c for c in verdict(self.result, case_id)['checks'] if c['check'] == 'negatives_fail')
            self.assertTrue(check['ok'], case_id)

    def test_an_effect_of_another_requirement_left_unasserted_is_found(self):
        """In the set, a note naming the cases that assert it where the same conditions fired (precision fix: a case may test one thing when others cover the
        rest, adjudicated TC-026, TC-050); alone, with no case asserting it, an error. D04 asserts R11.1's Fault on 9 bar, not on a leak: it does not count."""
        self.planted('effect_not_asserted')
        facts = next(c for c in verdict(self.result, 'D09')['checks'] if c['check'] == 'effects_asserted')['facts']
        self.assertEqual(facts, {'missing': [], 'elsewhere': [{'items': ['R11.1'], 'cited': False, 'value': 'pump_state=Fault', 'by': ['C07', 'D02'], 'more': 0}]})
        for case_id, item, value in (('D09', 'R11.1', 'pump_state=Fault'), ('D10', 'R2.1', 'pump_run_cmd=0')):   # a leak also enters Fault (R11.1)
            alone = verdict(judged(cases=[c for c in CASES if c['id'] == case_id]), case_id)
            self.assertEqual((alone['verdict'], [k for k in kinds(alone) if k != 'order_not_checked']), ('fails', ['effect_not_asserted']), case_id)
            missing = next(c for c in alone['checks'] if c['check'] == 'effects_asserted')['facts']['missing']
            self.assertEqual(missing, [{'items': [item], 'cited': False, 'value': value}])

    def test_a_purpose_that_names_other_terms_or_values_is_found(self):
        self.planted('purpose_terms_differ')
        check = next(c for c in verdict(self.result, 'D11')['checks'] if c['check'] == 'purpose_terms')
        self.assertEqual(check['facts']['apart'], [{'named': 'pump_state=Fault', 'case': ['pump_state=Flushing', 'pump_state=Standby']}])
        with speaking('en'):   # a note now (precision fix, D25: names only): it says what each names, never that one is wrong
            self.assertIn('The purpose names pump_state=Fault; the case uses pump_state=Flushing, pump_state=Standby', case_check.says(check))
        names = case_check.purpose_names('From Standby, start_cmd going from 0 to 1 enters Priming', case_check._Terms(VOCABULARY, STATE_NAMES))
        self.assertEqual(names, [{'term': 'pump_state', 'value': '2'}, {'term': 'start_cmd', 'value': '1'}, {'term': 'pump_state', 'value': '1'}])
        with speaking('en'):   # D25: it compares the terms and values each names; it does not read the sentence (a "not" is not read), so it never says "agrees"
            said = [case_check.says(check), case_check.says(next(c for c in verdict(self.result, 'C01')['checks'] if c['check'] == 'purpose_terms'))]
        self.assertIn('names the same terms and values', said[1])
        self.assertNotIn('agree', ' '.join(said).lower())

    def test_a_case_resting_on_a_default_is_found_and_says_one_value(self):
        self.planted('rests_on_default')
        for case_id in PLANTED['rests_on_default']:
            self.assertEqual(verdict(self.result, case_id)['defaults'], 1)   # "default: 1 value"
        self.assertEqual([v['id'] for v in self.result['verdicts'] if v['defaults']], sorted(PLANTED['rests_on_default'] + list(READ)))   # READ's: notes
        self.assertEqual([v['id'] for v in self.result['verdicts'] if 'rests_on_default' in kinds(v)], PLANTED['rests_on_default'])

    def test_a_default_says_which_part_has_no_support(self):
        with speaking('en'):
            said = case_check.says(next(c for c in verdict(self.result, 'D14')['checks'] if c['check'] == 'no_default'))
        self.assertIn('inlet_valve_cmd=0 within 1 s', said)
        self.assertIn('R6.1 gives the value', said)   # the value has a rule; only the time has none
        self.assertIn('the time', said)
        with speaking('en'):
            said = case_check.says(next(c for c in verdict(self.result, 'D13')['checks'] if c['check'] == 'no_default'))
        self.assertIn('R1.1 gives the value; only the time has no support', said)   # R1.1 gives Priming with no time; no passed run timed it (T42, at 400 ms, failed)
        self.assertIn('never seen in a passed run that fast', said)

    def test_a_case_resting_on_nothing_is_never_called_confirmed(self):
        lone = plain.read_case({'id': 'X', 'purpose': 'dose_mode = 2', 'requirements': 'R99', 'version': '1', 'steps': 'dose_mode=2', 'expected': 'leak_alarm=0'})
        got = judged(cases=[lone])
        self.assertEqual((verdict(got, 'X')['rests_on'], verdict(got, 'X')['level']), ([], 'none'))
        self.assertEqual(got['level'], 'none')

    def test_the_number_of_defaults_heads_the_result(self):
        self.assertEqual(list(self.result)[0], 'defaults')
        self.assertEqual(self.result['defaults'], {'count': 5, 'of': 41})   # D13's and D14's times, and READ's three values (notes)

    def test_a_value_only_given_as_a_step_is_not_seen_in_a_passed_run(self):
        """flow_setpoint=60 is a stimulus of a passed run (T16), never observed: as an expected cell it rests on a default, and it was never seen."""
        c03 = next(c for c in CASES if c['id'] == 'C03')
        probe = plain.read_case({'id': 'P', 'purpose': c03['purpose'], 'requirements': 'R2.1', 'version': '1', 'steps': 'dose_mode=5', 'expected': 'pump_run_cmd=0; flow_setpoint=60'})
        v = verdict(judged(cases=[probe]), 'P')
        self.assertEqual([c['source'] for c in v['cells']], ['rule', 'default'])
        self.assertEqual(next(c for c in v['checks'] if c['check'] == 'values_seen')['facts']['expected'], ['flow_setpoint=60'])
        self.assertEqual(v['verdict'], 'fails')
        stepped = plain.read_case({'id': 'Q', 'purpose': 'flow_setpoint = 60, dose_mode = 5, pump_run_cmd is 0', 'requirements': 'R2.1', 'version': '1',
                                   'steps': 'flow_setpoint=60; dose_mode=5', 'expected': 'pump_run_cmd=0'})
        self.assertEqual(verdict(judged(cases=[stepped]), 'Q')['verdict'], 'passes')   # as a step it was seen: a passed run was given it

    def test_a_default_is_never_reported_as_evidence(self):
        cell = verdict(self.result, 'D13')['cells'][0]   # Priming was seen in passed runs, but no passed run timed it: a failed one did, within 400 ms
        self.assertEqual((cell['cell'], cell['source']), ('pump_state=Priming within 500 ms', 'default'))
        timed = next(c for c in verdict(self.result, 'C07')['cells'] if c['cell'].startswith('leak_alarm'))
        self.assertEqual(timed['source'], 'evidence')   # a passed run saw leak_alarm=1 within 80 ms: within 100 ms is evidence
        passed = [{**r, 'outcome': 'passed'} if r['id'] == 'T42' else r for r in RECORDS]   # control: the same record passed makes it evidence
        self.assertEqual(verdict(judged(records=passed), 'D13')['cells'][0]['source'], 'evidence')
        none = judged(records=[])   # with no records nothing is evidence: what no rule gives is a default
        self.assertNotIn('evidence', {c['source'] for v in none['verdicts'] for c in v['cells']})
        for v in self.result['verdicts']:
            for c in v['cells']:
                self.assertIn(c['source'], case_check.SOURCES)
                self.assertEqual(bool(c['by']), c['source'] == 'rule', c)

    def test_omissions_are_counted_so_a_small_set_cannot_look_good(self):
        omissions = self.result['omissions']
        # one positive per confirmed item in a form, one negative per condition with one, and the order of an item whose results follow in order: 66 (R9.2,
        # the release of R9.1, has one condition; R5.1 has an order). Covered by any case that exercises the check with a correct expectation, whatever
        # notes or other errors it carries (precision fix): 37 left. R1.3 has no start state (the spec text names none). The order is never covered: the plain columns cannot state one (D27)
        self.assertEqual((omissions['count'], omissions['of']), (37, 66))
        order = [m for m in omissions['missing'] if m['check'] == 'order']
        self.assertEqual([(m['clause'], m['why']) for m in order], [('R5.1', 'no_order_grammar')])
        self.assertEqual(len(omissions['missing']), 37)
        one = judged(cases=[c for c in CASES if c['id'] == 'C01'])
        self.assertEqual((one['passes'], one['errors']['count']), (1, 0))   # no error in a set of one ...
        self.assertEqual((one['omissions']['count'], one['omissions']['of']), (63, 66))   # ... and nearly every required check missing: C01 covers
        self.assertEqual(sorted({(m['clause'], m['check']) for m in judged(cases=[])['omissions']['missing']} - {(m['clause'], m['check']) for m in one['omissions']['missing']}),
                         [('R1.1', 'positive'), ('R5.1', 'when.0'), ('R6.1', 'when.0')])   # R1.1's positive; no leak, no run command edge, and the valve it asserts stays 1
        self.assertNotIn(IDS[NO_FORM], {m['item'] for m in omissions['missing']})   # a sentence that fits no form implies no check
        fewer = judged(drafted=('R1.1',))   # only confirmed items imply required checks
        self.assertEqual(fewer['omissions']['of'], 66 - 3)

    def test_values_without_justified_support_are_counted(self):
        self.assertEqual(self.result['unsupported'], {'count': 7, 'of': 88})   # two step values never seen, five defaults (three of them READ's, notes)

    def test_a_verdict_resting_on_a_drafted_item_is_labelled(self):
        result = judged(levels={'R2.1': 'drafted'}, drafted=('R2.1',))
        self.assertEqual(verdict(result, 'C03')['level'], 'drafted')   # cites R2.1
        self.assertEqual(verdict(result, 'D10')['level'], 'drafted')   # R2.1 holds there too (and its result is the one left out)
        self.assertEqual(verdict(result, 'C05')['level'], 'confirmed')
        self.assertEqual(result['level'], 'drafted')

    def test_a_run_kept_before_severities_still_reads(self):
        """A check stored before errors and notes were told apart has only ok: a failed one reads as an error, and its old facts still say a sentence."""
        old = [{'check': 'effects_asserted', 'ok': False, 'facts': {'missing': [{'item': 'R11.1', 'cited': False, 'value': 'pump_state=Fault'}]}},
               {'check': 'purpose_terms', 'ok': False, 'facts': {'apart': ['pump_state=Fault'], 'nothing_named': False}},
               {'check': 'requirements', 'ok': False, 'facts': {'unknown': [], 'no_form': [], 'undecided': ['R1.1'], 'none': False}},
               {'check': 'version', 'ok': True, 'facts': {'case': '1', 'document': 1}}]
        self.assertEqual([case_check.severity(c) for c in old], ['error', 'error', 'error', None])
        with speaking('en'):
            said = [case_check.says(c) for c in old]
        self.assertIn('R11.1 (another requirement) gives pump_state=Fault', said[0])
        self.assertIn('The purpose names pump_state=Fault, which neither', said[1])
        self.assertIn('The steps leave unsaid whether R1.1 holds', said[2])

    def test_the_modules_ask_no_model(self):
        for module in (case_check, plain):
            source = Path(module.__file__).read_text(encoding='utf-8')
            for door in ('ask_model', 'model_gateway', 'agent_harness', 'workspace_llm', 'complete_json'):
                self.assertNotIn(door, source)


class CaseCheckServiceTests(DosingCase):
    """Through the service: the rule items proposed by ann and confirmed by bob, the case set and the records uploaded as datasets."""

    def prepare(self, confirm=True, basis=True):
        self.start(basis=basis)
        for e in ITEMS:
            self.propose(e['clause'])
            if confirm and e['clause'] != NO_FORM:
                self.confirm(e['clause'])
        self.upload('external-cases.csv', CASES_TEXT)
        self.upload('executed-records.csv', RECORDS_TEXT)

    def upload(self, name, text, again=False):
        more = {'target': name[:-len('.csv')], 'mode': 'overwrite'} if again else {}
        self.ok(self.ann.post('/api/workspace/datasets/upload', {'files': [part(name, text, **more)]}))

    def run_check(self, who=None, status=200, headers=None, **more):
        payload = {'document': self.doc['id'], 'cases': 'external-cases', 'records': 'executed-records', **more}
        return self.ok((who or self.ann).post(URL + '/run', payload, **({'headers': headers} if headers else {})), status)

    def latest(self, who=None, status=200, **more):
        return self.ok((who or self.bob).get(f'{URL}?document={url_quote(self.doc["id"], safe="")}', **more), status)

    def test_a_record_mapping_that_reads_stimuli_as_observations_is_refused(self):
        """Review hole (P0.7): observed read from the steps column turns every stimulus into "seen in a passed run"."""
        self.prepare()
        for mapping in ({'observed': 'steps'}, {'steps': 'observed'}, {'steps': 'both', 'observed': 'both'}):
            said = self.run_check(status=400, headers={'Accept-Language': 'en'}, record_columns=mapping)['error']
            self.assertIn('observed', said)
            self.assertIn('steps', said)
            self.assertIn('the same column', said)
        said = self.run_check(status=400, cases='external-cases', columns={'expected': 'steps'})['error']   # nor may a case read its expectations from its steps
        self.assertIn('expected', said)
        self.assertIsNone(self.latest()['run'])   # nothing was stored

    def test_a_run_keeps_the_column_mappings_it_read_with(self):
        self.prepare()
        made = self.run_check(record_columns={'id': 'run'})['run']
        self.assertEqual((made['columns'], made['record_columns']), (plain.COLUMNS, plain.RECORD_COLUMNS))
        self.assertEqual(made, self.latest()['run'])

    def test_steps_and_observed_swapped_are_run_and_flagged_for_a_warning(self):
        """Each field reads its own column, so #148 cannot refuse steps read from "observed" and observed from "steps"; the run says which fields each read
        the other's usual column, for the page to show the mapping line with a warning."""
        self.assertEqual(plain.crossed({**plain.RECORD_COLUMNS, 'steps': 'observed', 'observed': 'steps'}, plain.RECORD_COLUMNS), [['steps', 'observed']])
        self.assertEqual(plain.crossed({**plain.RECORD_COLUMNS, 'steps': 'Do', 'observed': 'steps'}, plain.RECORD_COLUMNS), [])   # one way only: not a swap
        self.assertEqual(plain.crossed(plain.COLUMNS, plain.COLUMNS), [])
        self.prepare()
        made = self.run_check(record_columns={'steps': 'observed', 'observed': 'steps'})['run']
        self.assertEqual(made['crossed'], {'columns': [], 'record_columns': [['steps', 'observed']]})
        self.assertEqual(made, self.latest()['run'])
        self.assertEqual(self.run_check()['run']['crossed'], {'columns': [], 'record_columns': []})

    def test_a_run_gives_every_verdict_and_reads_back(self):
        self.prepare()
        made = self.run_check()['run']
        self.assertEqual(list(made)[0], 'defaults')
        self.assertEqual((made['defaults'], made['passes'], made['fails'], made['needs_look']), ({'count': 5, 'of': 41}, 16, 8, 0))
        for level, name in (('error', 'errors'), ('note', 'notes')):
            self.assertEqual(made[name]['by_kind'], {k: (len(PLANTED.get(k, [])) if SEVERITY.get(k) == level else 0) + (len(UNORDERED) if (k, level) == ('order_not_checked', 'note') else 0)
                                                     + (len(READ) if level == 'note' and k in READ_KINDS else 0) for k in case_check.KINDS.values()})
        self.assertEqual((made['errors']['count'], made['errors']['cases'], made['notes']['count'], made['notes']['cases']), (8, 8, 12, 9))   # READ: 4 notes, 2 cases
        self.assertEqual((made['omissions']['count'], made['omissions']['of']), (37, 66))
        order = next(m for m in made['omissions']['missing'] if m['check'] == 'order')
        self.assertEqual(order['clause'], 'R5.1')
        self.assertIn('普通的列写不出顺序', order['says'])
        said = next(m for m in self.latest(headers={'Accept-Language': 'en'})['run']['omissions']['missing'] if m['check'] == 'order')['says']
        self.assertIn('the plain columns cannot state an order; it needs a grammar with per-output timing or sequence', said)
        self.assertEqual(made, self.latest()['run'])   # what was kept is what a read gets
        for v in made['verdicts']:
            self.assertEqual(v['level'], 'confirmed')
            self.assertTrue(all(c['says'] for c in v['checks']))
            self.assertTrue(all(c['severity'] in (None, *case_check.SEVERITIES) for c in v['checks']))
        self.assertEqual(self.model.calls, 0)

    def test_who_may_see_it(self):
        self.prepare()
        self.run_check()
        self.latest(who=self.vera, status=403)   # a viewer: refused, like the questions we need
        self.run_check(who=self.vera, status=403)
        self.assertEqual(access.route_role('GET', URL), 'builder')
        self.assertEqual(access.route_role('POST', URL + '/run'), 'builder')
        self.run_check(status=404, cases='nothing')
        self.run_check(status=404, document='document:0000000000000000')
        ids = {u['username']: u['id'] for u in self.ok(self.admin.get('/api/users'))['users']}
        self.ok(self.admin.post('/api/workspace/permissions', {'type': 'pump_state_map', 'visible_to': [ids['ann'], ids['bob']]}))
        said = self.latest(who=self.carl, status=403, headers={'Accept-Language': 'en'})   # a builder a type list leaves off: refused, and nothing of the run said
        self.assertEqual(set(said), {'error'})
        self.assertEqual(self.latest()['run']['cases'], 24)   # bob, on the list, still reads it

    def test_a_verdict_needs_another_look_when_its_rule_is_sent_back_or_changed(self):
        self.prepare()
        before = self.run_check()['run']
        self.propose('R4.1', when={'all': [{'form': 'duration', 'of': {'form': 'threshold', 'term': 'line_pressure', 'op': 'gt', 'value': 7, 'unit': 'bar'},
                                            'at_least': {'value': 2, 'unit': 's'}}]})   # R4.1 changed: it goes back to waiting
        run = self.latest(headers={'Accept-Language': 'en'})['run']
        self.assertEqual(run['needs_look'], 24)   # an item of the document changed: every verdict needs another look (any verdict's effects read every item)
        c05 = verdict(run, 'C05')
        self.assertEqual(c05['found_then'], 'passes')
        self.assertIn('R4.1 has changed', c05['why'])   # it rests on R4.1: said by name
        self.assertTrue(verdict(run, 'C03')['why'][0].startswith('The rule items of the document changed since this run (R9.1 was sent back'), verdict(run, 'C03')['why'])
        doc = self.ok(self.bob.get(f'/api/workspace/documents/{url_quote(self.doc["id"], safe="")}'))
        self.ok(self.carl.post('/api/workspace/documents/send-back', {'id': self.doc['id'], 'version': doc['version'], 'reason': 'clause R2 is being rewritten'}))
        run = self.latest(headers={'Accept-Language': 'en'})['run']
        self.assertEqual(run['needs_look'], 24)   # every confirmed item citing the document went back
        self.assertIn('R1.1 was sent back for another look', verdict(run, 'C01')['why'])
        self.assertEqual((run['errors']['count'], run['notes']['count']), (0, 0))   # a verdict that needs another look is counted in neither now

    def test_a_new_item_that_holds_sends_every_verdict_back(self):
        """Review probe: a new confirmed item that holds in C03 left it passing; a rerun would fail it (its effect is not asserted)."""
        self.prepare()
        self.run_check()
        e = {**next(x for x in ITEMS if x['clause'] == 'R2.1'), 'when': {'all': [{'form': 'value', 'term': 'dose_mode', 'equals': '5'}]},
             'then': [{'form': 'set', 'term': 'inlet_valve_cmd', 'to': '0'}]}
        made = self.ok(self.ann.post('/api/workspace/rule-items', self.payload(e, suffix='b')))
        self.confirm(made['id'])
        run = self.latest()['run']
        self.assertEqual(verdict(run, 'C03')['verdict'], 'needs_look')
        self.assertEqual(run['needs_look'], 24)
        again = self.run_check()['run']
        self.assertEqual(verdict(again, 'C03')['verdict'], 'fails')   # what the stale "passes" hid

    def test_an_item_a_verdict_does_not_rest_on_changing_sends_it_back(self):
        """Review probe: changing R2.3 left C03 passing, though C03's effects check read R2.3."""
        self.prepare()
        self.run_check()
        self.propose('R2.3', then=[{'form': 'reach', 'state': 'Fault'}])
        self.assertEqual(verdict(self.latest()['run'], 'C03')['verdict'], 'needs_look')

    def test_a_run_resting_on_an_item_the_reader_cannot_see_is_not_shown(self):
        """The fail-closed branch of latest(): unreachable through the routes today (only builders no rule limits read it, and they see every item), held here."""
        self.prepare()
        self.run_check()
        with mock.patch.object(case_check.rule_items, 'visible', return_value=False):
            self.assertIsNone(self.latest()['run'])
        self.assertIsNotNone(self.latest()['run'])

    def test_a_new_version_of_the_case_set_needs_another_look(self):
        self.prepare()
        self.run_check()
        self.upload('external-cases.csv', CASES_TEXT.replace('dose_mode = 5', 'dose_mode = 1'), again=True)
        run = self.latest()['run']
        self.assertEqual((run['needs_look'], run['moved']), (24, True))

    def test_verdicts_resting_on_drafted_items_are_labelled(self):
        self.prepare(confirm=False, basis=False)   # the vocabulary and the state map wait for confirmation: every item reads a drafted type
        run = self.run_check()['run']
        self.assertEqual(run['level'], 'drafted')
        self.assertEqual({(v['level'], v['drafted']) for v in run['verdicts']}, {('drafted', True)})
        self.assertEqual(run['omissions']['of'], 0)   # nothing is confirmed: no required check is implied, and the denominator says so

    def test_verdicts_on_items_validated_by_use_say_so(self):
        self.prepare(confirm=False)   # proposed, each use check passed, none confirmed
        run = self.run_check()['run']
        self.assertEqual({v['level'] for v in run['verdicts']}, {'validated_by_use'})
        self.assertEqual((run['passes'], run['fails']), (16, 8))   # the verdicts come out, labelled with their level (D22.4)

    def test_case_ids_are_read_as_object_keys_are(self):
        self.prepare()
        doubled = CASES_TEXT + 'C01.0,x,R1.1,1,dose_mode=5,pump_run_cmd=0\n'.replace('C01.0', ' C01 ')
        self.upload('external-cases.csv', doubled, again=True)
        said = self.run_check(status=409, headers={'Accept-Language': 'en'})
        self.assertIn('C01', said['error'])


if __name__ == '__main__':
    unittest.main()
