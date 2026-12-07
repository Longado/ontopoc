"""Precision of the case check (P0.7, "never lies", the other way round): a checker that cries wolf misleads a test engineer as surely as one that hides a defect.

The evidence: a strong AI, given only spec v1, the vocabulary, the state map, the executed records and the case columns (blind to the rule items, the checker
and its tests), wrote 106 cases (tests/fixtures/dosing/independent/direct-ai-cases-v1.csv; one word changed, "dip" to "drop"). The checker merged in #148
failed 99 of them with 198 flags, and counted 58 of 66 required checks as omitted. A senior-engineer reading against the spec alone (the adjudication,
eval-rehearsal/adjudication-v1.md, kept outside the repository) sampled 49 flags: 2 real, 8 debatable, 39 wrong; and 12 omissions, none truly missed. Its
estimate: about 4 of the failing cases (plausible range 2 to 8) have a real defect, 12 to 20 counting the debatable ones.

This holds the fixed checker to that sample: every flag called real is still an error, every flag called wrong is no longer one, the error-level cases are few
and each is real or debatable, and the omissions are few, each with its reason. The fixture is invented (an invented controller, cases one model wrote, one
person's adjudication): it proves the mechanics only, not that any real case set has these defects or that anyone wants this check."""
import csv
import io
import unittest

from ontology_poc_generator import case_check, rule_levels
from ontology_poc_generator.grammars import plain
from tests.test_case_check import RECORDS, items, kinds, notes
from tests.test_rule_items import FIXTURE, ITEMS, STATE_NAMES, VOCABULARY
from tests.test_rule_levels import IDS, REFERRED, stored

INDEPENDENT = [plain.read_case(r) for r in csv.DictReader(io.StringIO((FIXTURE / 'independent' / 'direct-ai-cases-v1.csv').read_text(encoding='utf-8')))]

# The adjudicated sample, (case, kind) -> verdict, as adjudication-v1.md section 1 gives it.
REAL = [('TC-087', 'requirement_not_exercised'), ('TC-004', 'rests_on_default')]
DEBATABLE = [('TC-106', 'requirement_not_exercised'), ('TC-003', 'requirement_not_exercised'), ('TC-015', 'rests_on_default'), ('TC-047', 'rests_on_default'),
             ('TC-069', 'rests_on_default'), ('TC-069', 'value_never_seen'), ('TC-063', 'negative_cannot_fail'), ('TC-106', 'unreadable')]
WRONG = ([(c, 'effect_not_asserted') for c in ('TC-050', 'TC-026', 'TC-063', 'TC-100', 'TC-013', 'TC-016', 'TC-081', 'TC-019')]
         + [(c, 'purpose_terms_differ') for c in ('TC-052', 'TC-078', 'TC-014', 'TC-070', 'TC-038', 'TC-010', 'TC-019', 'TC-057')]
         + [(c, 'requirement_not_exercised') for c in ('TC-059', 'TC-029', 'TC-056', 'TC-103', 'TC-070')]
         + [(c, 'rests_on_default') for c in ('TC-040', 'TC-068', 'TC-070', 'TC-072')]
         + [(c, 'value_never_seen') for c in ('TC-028', 'TC-097', 'TC-067', 'TC-009', 'TC-091', 'TC-072', 'TC-034')]
         + [(c, 'negative_cannot_fail') for c in ('TC-011', 'TC-014', 'TC-083', 'TC-015', 'TC-012', 'TC-013', 'TC-071')])
# Every case the adjudication found a real or debatable defect in: its sample, and its own read of all 106 (section 4, method C).
REAL_OR_DEBATABLE = {c for c, _ in REAL + DEBATABLE} | {'TC-003', 'TC-015', 'TC-026', 'TC-029', 'TC-030', 'TC-047', 'TC-063', 'TC-069', 'TC-084', 'TC-092',
                                                        'TC-093', 'TC-105', 'TC-106'}
# Two error cases the adjudication did not judge, each for a reason it gives elsewhere:
NOT_JUDGED = {
    'TC-082': 'a level written where R8.2 needs an edge ("fault_reset=1", nothing before it): the pattern the adjudication calls debatable in TC-003',
    'TC-088': 'cites R9.2, but R9.1 never holds there, so the release R9.2 is never exercised (the adjudication: R9.2 is the release half of R9.1, TC-100)',
}
# The sampled omissions (section 2) and whether the fixed check still counts each as not covered, with why.
OMISSIONS_SAMPLED = [('R6.2', 'when.0'), ('R1.3', 'when.1'), ('R6.3', 'start'), ('R3.3', 'positive'), ('R6.3', 'positive'), ('R11.1', 'when.1'),
                     ('R8.2', 'positive'), ('R2.2', 'start'), ('R1.3', 'when.0'), ('R6.3', 'when.0'), ('R11.2', 'when.0'), ('R7.2', 'start')]
STILL_OMITTED = {
    ('R11.1', 'when.1'): 'the negative of one fault input needs the other two said to be off; no case says all three (TC-098 leaves two unsaid)',
    ('R11.2', 'when.0'): 'the adjudication itself: with the sensor unhealthy the run command is 0 in every mode, so the mode guard cannot be observed',
}
# Every omission left on the set, with why: none is a check a case covers in substance.
OMITTED = {
    ('R1.3', 'start'): 'no case lets 20 s pass with no flow outside Priming',
    ('R8.2', 'start'): 'no case gives a reset edge with leak_alarm 0 outside Fault',
    ('R8.2', 'when.0'): 'TC-082 is that negative, but it is an error on R8.2 itself (fault_reset before it changes is unsaid)',
    ('R9.1', 'start'): 'no case asserts the valve under overpressure outside Priming',
    ('R9.2', 'positive'): 'no case makes R9.1 hold and then release (TC-087 tries, and is the real defect)',
    ('R9.2', 'when.0'): 'likewise: R9.2 is never exercised',
    ('R11.1', 'when.0'): STILL_OMITTED[('R11.1', 'when.1')],
    ('R11.1', 'when.1'): STILL_OMITTED[('R11.1', 'when.1')],
    ('R11.1', 'when.2'): STILL_OMITTED[('R11.1', 'when.1')],
    ('R11.2', 'when.0'): STILL_OMITTED[('R11.2', 'when.0')],
}


def run() -> dict:
    return case_check.judge(INDEPENDENT, RECORDS, items(), VOCABULARY, STATE_NAMES, 1)


def verdict(result: dict, case_id: str) -> dict:
    return next(v for v in result['verdicts'] if v['id'] == case_id)


class RuleItemTests(unittest.TestCase):
    def test_r9_2_is_the_release_of_r9_1_not_a_standing_rule(self):
        """"When the conditions above no longer hold, the inlet valve command shall return to 1": an event when R9.1's conditions no longer hold after they
        held, not a state rule that holds in almost every world and demands the valve at 1 nearly everywhere. The catalogue has no edge of a reference, so
        "after they held" is the valve R9.1 closed (inlet_valve_cmd 1 to 0)."""
        r92 = next(e for e in ITEMS if e['clause'] == 'R9.2')
        self.assertEqual(r92['kind'], 'event')
        self.assertEqual(r92['when'], {'all': [{'form': 'not', 'of': {'form': 'refers_to', 'item': '@R9.1', 'said': 'the conditions above'}},
                                               {'form': 'edge', 'term': 'inlet_valve_cmd', 'from': '1', 'to': '0'}]})
        self.assertEqual(rule_levels.use_check(stored(r92), VOCABULARY, STATE_NAMES, REFERRED)['status'], 'passed')
        model = rule_levels._Model(stored(r92), VOCABULARY, STATE_NAMES, REFERRED)
        quiet = {'pump_state': '3', 'line_pressure': 6, 'held_ms(line_pressure>8)': 0.0, 'inlet_valve_cmd': '1', 'inlet_valve_cmd@before': '1'}
        self.assertFalse(model.decide(model.tree, [model.holds(c, quiet) for c in model.atoms]))   # the valve never closed: nothing to return
        closed = {**quiet, 'inlet_valve_cmd': '0'}
        self.assertTrue(model.decide(model.tree, [model.holds(c, closed) for c in model.atoms]))   # closed, and R9.1 no longer holds (not Priming): it returns
        for e in ITEMS:   # the same mistake elsewhere: a clause on conditions that stop holding, stored as a state rule
            if 'no longer' in e['quote']:
                self.assertEqual(e['kind'], 'event', e['clause'])


class PrecisionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = run()

    def test_the_set_is_the_one_adjudicated(self):
        self.assertEqual(len(INDEPENDENT), 106)
        self.assertEqual((len(REAL), len(DEBATABLE), len(WRONG)), (2, 8, 39))

    def test_every_flag_called_real_is_still_an_error(self):
        for case_id, kind in REAL:
            v = verdict(self.result, case_id)
            self.assertIn(kind, kinds(v), case_id)
            self.assertEqual(v['verdict'], 'fails', case_id)

    def test_every_flag_called_wrong_is_no_longer_an_error(self):
        for case_id, kind in WRONG:
            self.assertNotIn(kind, kinds(verdict(self.result, case_id)), (case_id, kind))
        flagged_only_wrongly = {c for c, _ in WRONG} - {c for c, _ in REAL + DEBATABLE}
        for case_id in sorted(flagged_only_wrongly):   # and no other error took its place: each of these cases now passes
            v = verdict(self.result, case_id)
            self.assertEqual((v['verdict'], kinds(v)), ('passes', []), case_id)

    def test_the_error_cases_are_few_and_each_real_or_debatable(self):
        """The adjudication estimates about 4 failing cases with a real defect (plausible range 2 to 8), and 12 to 20 counting the debatable ones. The bound
        is the top of the strict range, 8: what is left is the 2 real ones and cases the adjudication calls debatable or did not judge for a reason it gives."""
        failing = sorted(v['id'] for v in self.result['verdicts'] if v['verdict'] == 'fails')
        self.assertLessEqual(len(failing), 8, failing)
        self.assertEqual(self.result['errors']['cases'], len(failing))
        for case_id in failing:
            self.assertIn(case_id, REAL_OR_DEBATABLE | set(NOT_JUDGED), case_id)
        for case_id, _ in REAL:
            self.assertIn(case_id, failing)

    def test_omissions_are_few_and_each_has_its_reason(self):
        """Coverage counts substance: a required check is covered by any case that exercises it with a correct expectation, whatever notes or other errors
        it carries. Of the 12 omissions the adjudication sampled, 10 are covered now; the 2 left are a fault input whose negative no case states in full and a
        guard the adjudication itself calls unobservable. Every omission left (at most the 10 below) names a check no case covers in substance."""
        missing = {(m['clause'], m['check']) for m in self.result['omissions']['missing']}
        self.assertEqual(self.result['omissions']['of'], 67)
        self.assertLessEqual(len(missing), 10, sorted(missing))
        self.assertLessEqual(missing, set(OMITTED), sorted(missing - set(OMITTED)))
        self.assertEqual({o for o in OMISSIONS_SAMPLED if o in missing}, set(STILL_OMITTED))

    def test_names_only_and_new_values_are_notes(self):
        """purpose_terms_differ can only compare names (D25), and a value no passed run showed is coverage when a rule gives it or it is a step: notes."""
        by_kind = self.result['errors']['by_kind']
        self.assertEqual((by_kind['purpose_terms_differ'], by_kind['value_never_seen']), (0, 0))
        self.assertEqual(self.result['notes']['by_kind']['purpose_terms_differ'], 48)
        self.assertIn('purpose_terms_differ', notes(verdict(self.result, 'TC-078')))   # "Standby not Dosing": a note, never a failure

    def test_a_state_rule_is_required_in_the_end_state(self):
        """TC-063 ends in Standby: R2.2 ("while Dosing") does not hold there, so its run command is not required, though the steps start in Dosing."""
        v = verdict(self.result, 'TC-063')
        effects = next(c for c in v['checks'] if c['check'] == 'effects_asserted')['facts']
        self.assertNotIn('R2.2', [i for m in effects['missing'] + effects['elsewhere'] for i in m['items']])

    def test_an_effect_another_case_asserts_is_a_note_naming_it(self):
        effects = next(c for c in verdict(self.result, 'TC-050')['checks'] if c['check'] == 'effects_asserted')
        self.assertEqual((effects['severity'], effects['facts']['missing']), ('note', []))
        alarm = next(m for m in effects['facts']['elsewhere'] if m['value'] == 'leak_alarm=1')
        self.assertIn('TC-048', alarm['by'])

    def test_a_value_against_two_rules_is_a_conflict_to_look_at(self):
        """TC-026: in Dosing, R3.1 gives the run command 0 and R2.2 gives 1; the case asserts 0. A conflict between rules, a note, not a missing assertion."""
        agrees = next(c for c in verdict(self.result, 'TC-026')['checks'] if c['check'] == 'agrees')
        self.assertEqual((agrees['severity'], agrees['facts']['contradicts']), ('note', []))
        self.assertIn('pump_run_cmd', [c['term'] for c in agrees['facts']['conflicts']])

    def test_durations_and_chained_states_are_read(self):
        """"for N s" moves the clock (TC-012: 19 s after the start edge), and a state a rule enters is read by the next (R1.1's Priming lets R1.3 hold)."""
        for case_id in ('TC-011', 'TC-013', 'TC-015'):   # R1.3 holds: its Fault is what the case asserts
            v = verdict(self.result, case_id)
            self.assertIn(IDS['R1.3'], v['rests_on'], case_id)
            self.assertEqual(v['verdict'], 'passes', case_id)
        for case_id in ('TC-012', 'TC-014'):   # R1.3 a negative that can fail: one condition changed at one step makes it hold
            check = next(c for c in verdict(self.result, case_id)['checks'] if c['check'] == 'negatives_fail')
            self.assertEqual((check['ok'], check['facts']['items']), (True, []), case_id)


if __name__ == '__main__':
    unittest.main()
