"""Precision of the case check (P0.7, "never lies", the other way round): a checker that cries wolf misleads a test engineer as surely as one that hides a defect.

The evidence: a strong AI, given only spec v1, the vocabulary, the state map, the executed records and the case columns (blind to the rule items, the checker
and its tests), wrote 106 cases (tests/fixtures/dosing/independent/direct-ai-cases-v1.csv; one word changed, "dip" to "drop"). The checker merged in #148
failed 99 of them with 198 flags, and counted 58 of 66 required checks as omitted. A senior-engineer reading against the spec alone (the adjudication,
eval-rehearsal/adjudication-v1.md, kept outside the repository) sampled 49 flags: 2 real, 8 debatable, 39 wrong; and 12 omissions, none truly missed. Its
estimate: about 4 of the failing cases (plausible range 2 to 8) have a real defect, 12 to 20 counting the debatable ones.

This holds the fixed checker to that sample: every flag called real is still an error, every flag called wrong is no longer one, the error-level cases are few
and each is real or debatable, and the omissions are few, each with its reason.

Recall, the other side: a held-out set of 49 cases (tests/fixtures/dosing/independent/direct-ai-compact-v1.csv, written the same way by a second run and
adjudicated blind, eval-rehearsal/heldout-adjudication.md) has 6 real defects; 4 must be errors, the fifth (C26, an order the
case's columns cannot state) a note and an omission of the set, and the sixth (C49) a note since D26 (HeldOutTests). And defects the precision fix first let
through (a contradiction excused by an item the case does not cite, a release that could never fire, an effect excused by a case where another condition
fired, a reset read twice) are errors again (RecallTests).

The fixture is invented (an invented controller, cases one model wrote, one person's adjudication): it proves the mechanics only, not that any real case set
has these defects or that anyone wants this check."""
import csv
import io
import unittest

from ontology_poc_generator import case_check, rule_levels
from ontology_poc_generator.grammars import plain
from ontology_poc_generator.lang import speaking
from tests.test_case_check import RECORDS, items, kinds, notes
from tests.test_rule_items import FIXTURE, ITEMS, STATE_NAMES, VOCABULARY
from tests.test_rule_levels import IDS, REFERRED, stored

INDEPENDENT = [plain.read_case(r) for r in csv.DictReader(io.StringIO((FIXTURE / 'independent' / 'direct-ai-cases-v1.csv').read_text(encoding='utf-8')))]
HELD_OUT = [plain.read_case(r) for r in csv.DictReader(io.StringIO((FIXTURE / 'independent' / 'direct-ai-compact-v1.csv').read_text(encoding='utf-8')))]

# The adjudicated sample, (case, kind) -> verdict, as adjudication-v1.md section 1 gives it. TC-087 was flagged "not exercised"; the adjudication's reason
# is that it cannot fail ("it would pass if R9.1 were never implemented": the valve is 1 in Priming before anything happens), the kind it is found as now.
REAL = [('TC-087', 'positive_cannot_fail'), ('TC-004', 'rests_on_default')]
LOOK_KINDS = ('positive_cannot_fail',)   # D37: a class the adjudicators split on needs a look, never an error (D37Tests)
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
# An error case the adjudication did not judge, for a reason it gives elsewhere. TC-082 was here too (a level written where R8.2 needs an edge,
# "fault_reset=1" with nothing before it): a note since D26, as TC-003's same pattern is (D26Tests).
NOT_JUDGED = {
    'TC-088': 'cites R9.2, but R9.1 never holds there, so the release R9.2 is never exercised (the adjudication: R9.2 is the release half of R9.1, TC-100)',
}
# Error cases the first adjudication did not call defects, with the defect each shares with a real one of the held-out adjudication (heldout-adjudication.md):
# the recall fixes find them here too. TC-064 and TC-072 were here (C34's class: an effect of a cited item no case asserts in the state the case starts in);
# they are notes now: R5.1 and R4.1 have no start state or scope, so a case asserting their effect from any state excuses them (TC-049 asserts R5.1's run
# command; TC-035, TC-037 and TC-040 assert R4.1's Fault). The first adjudication's own read of all 106 found neither defective, and called TC-072's
# other flags wrong.
HELD_OUT_CLASS = {
    'TC-027': 'C15: R3.2 "opens" the valve in Dosing, where it is 1 already (T09, T15): the case passes whether or not R3.2 is built',
    'TC-028': 'C15: the same, at 12 %',
    'TC-089': 'C46: R10.1 "opens" the valve on a stop in Dosing, where it is 1 already',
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
    ('R8.2', 'start'): 'no case gives a reset edge with leak_alarm 0 outside Fault',
    ('R8.2', 'when.0'): 'TC-082 is that negative, but its steps leave R8.2 undecided (fault_reset before it changes is unsaid)',
    ('R9.1', 'start'): 'no case asserts the valve under overpressure outside Priming',
    ('R5.1', 'order'): 'the plain columns cannot state an order; it needs a grammar with per-output timing or sequence (D27)',
    ('R11.1', 'when.0'): STILL_OMITTED[('R11.1', 'when.1')],
    ('R11.1', 'when.1'): STILL_OMITTED[('R11.1', 'when.1')],
    ('R11.1', 'when.2'): STILL_OMITTED[('R11.1', 'when.1')],
    ('R11.2', 'when.0'): STILL_OMITTED[('R11.2', 'when.0')],
}


def run() -> dict:
    return case_check.judge(INDEPENDENT, RECORDS, items(), VOCABULARY, STATE_NAMES, 1)


def verdict(result: dict, case_id: str) -> dict:
    return next(v for v in result['verdicts'] if v['id'] == case_id)


def case(case_id: str, requirements: str, steps: str, expected: str, purpose: str = 'a case') -> dict:
    return plain.read_case({'id': case_id, 'purpose': purpose, 'requirements': requirements, 'version': '1', 'steps': steps, 'expected': expected})


def judged(*cases) -> dict:
    return case_check.judge(list(cases), RECORDS, items(), VOCABULARY, STATE_NAMES, 1)


def check_of(v: dict, name: str) -> dict:
    return next(c for c in v['checks'] if c['check'] == name)


class RuleItemTests(unittest.TestCase):
    def test_r9_2_is_the_release_of_r9_1_not_a_standing_rule(self):
        """"When the conditions above no longer hold, the inlet valve command shall return to 1": an event at the moment R9.1, having held, stops holding
        (the catalogue's "reference released"), not a state rule that holds in almost every world and demands the valve at 1 nearly everywhere."""
        r92 = next(e for e in ITEMS if e['clause'] == 'R9.2')
        self.assertEqual(r92['kind'], 'event')
        self.assertEqual(r92['when'], {'all': [{'form': 'released', 'item': '@R9.1', 'said': 'the conditions above'}]})
        self.assertEqual(rule_levels.use_check(stored(r92), VOCABULARY, STATE_NAMES, REFERRED)['status'], 'passed')
        model = rule_levels._Model(stored(r92), VOCABULARY, STATE_NAMES, REFERRED)
        self.assertEqual(model.vars, [[f'released({IDS["R9.1"]})']])
        self.assertFalse(model.decide(model.tree, [model.holds(c, {f'released({IDS["R9.1"]})': False}) for c in model.atoms]))
        self.assertTrue(model.decide(model.tree, [model.holds(c, {f'released({IDS["R9.1"]})': True}) for c in model.atoms]))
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
        """Or, for positive_cannot_fail, a case that needs a look (D37: TC-087), never a pass."""
        for case_id, kind in REAL:
            v = verdict(self.result, case_id)
            if kind in LOOK_KINDS:
                self.assertEqual((v['verdict'], check_of(v, 'positives_fail')['severity']), ('needs_runs', 'look'), case_id)
                continue
            self.assertIn(kind, kinds(v), case_id)
            self.assertEqual(v['verdict'], 'fails', case_id)

    def test_every_flag_called_wrong_is_no_longer_an_error(self):
        for case_id, kind in WRONG:
            self.assertNotIn(kind, kinds(verdict(self.result, case_id)), (case_id, kind))
        # TC-029 cites R6.1, whose closing R3.2 undoes unasserted (TC-087's real defect): an error the adjudication's own read calls debatable
        flagged_only_wrongly = {c for c, _ in WRONG} - {c for c, _ in REAL + DEBATABLE} - set(HELD_OUT_CLASS) - {'TC-029'}
        for case_id in sorted(flagged_only_wrongly):   # and no other error took its place (TC-028: see HELD_OUT_CLASS); some need a look (no run with
            v = verdict(self.result, case_id)          # their setup, review of 99af8df8), none fails
            self.assertIn(v['verdict'], ('passes', 'needs_runs'), case_id)
            self.assertEqual(kinds(v), [], case_id)

    def test_the_error_cases_are_few_and_each_real_or_debatable(self):
        """The adjudication estimates about 4 failing cases with a real defect (plausible range 2 to 8), and 12 to 20 counting the debatable ones. The first
        fix kept to 8; the recall fixes added the cases that share a real defect of the held-out adjudication (HELD_OUT_CLASS), to 14. The cross-case key that
        reads the start state only for an item with a start state or a scope takes 3 away, so the bound is 11: TC-064 and TC-072 (see HELD_OUT_CLASS), and
        TC-069, whose R5.1 and R11.1 effects TC-048, TC-049 and others assert (the adjudication calls it debatable for its no_flow mapping, a note still).
        D26 takes 2 more: TC-003 and TC-082 write a level where R1.1 and R8.2 read a change, a note now (D26Tests), so the bound is 9. D37 takes the
        5 positives that may not be able to fail (TC-027, TC-028, TC-029, TC-087, TC-089): each needs a look now (D37Tests), so the bound is 4."""
        failing = sorted(v['id'] for v in self.result['verdicts'] if v['verdict'] == 'fails')
        self.assertLessEqual(len(failing), 4, failing)
        self.assertEqual(self.result['errors']['cases'], len(failing))
        for case_id in failing:
            self.assertIn(case_id, REAL_OR_DEBATABLE | set(NOT_JUDGED) | set(HELD_OUT_CLASS), case_id)
        for case_id, kind in REAL:
            if kind not in LOOK_KINDS:
                self.assertIn(case_id, failing)

    def test_omissions_are_few_and_each_has_its_reason(self):
        """Coverage counts substance: a required check is covered by any case that exercises it with a correct expectation, whatever notes or other errors
        it carries. Of the 12 omissions the adjudication sampled, 10 are covered now; the 2 left are a fault input whose negative no case states in full and a
        guard the adjudication itself calls unobservable. Every omission left (at most the 8 below) names a check no case covers in substance, R5.1's order
        among them: no case in these columns can cover it."""
        missing = {(m['clause'], m['check']) for m in self.result['omissions']['missing']}
        self.assertEqual(self.result['omissions']['of'], 66)   # R1.3 has no start state: the spec text names none
        self.assertLessEqual(len(missing), 8, sorted(missing))
        self.assertIn(('R5.1', 'order'), missing)
        self.assertLessEqual(missing, set(OMITTED), sorted(missing - set(OMITTED)))
        self.assertEqual({o for o in OMISSIONS_SAMPLED if o in missing}, set(STILL_OMITTED))

    def test_names_only_and_new_values_are_notes(self):
        """purpose_terms_differ can only compare names (D25), and a value no passed run showed is coverage when a rule gives it or it is a step: notes.
        One value_never_seen error: TC-063's Standby, which no rule gives and which was "seen in a passed run" only in runs that never stop a dosing pump
        (T21, T25, T39). The adjudication calls TC-063 debatable for exactly this: no clause says a stop enters Flushing, so the expected Standby rests on
        pump-states.csv's description. TC-063 failed before, on R6.2 not exercised."""
        by_kind = self.result['errors']['by_kind']
        self.assertEqual((by_kind['purpose_terms_differ'], by_kind['value_never_seen']), (0, 1))
        self.assertEqual([v['id'] for v in self.result['verdicts'] if 'value_never_seen' in kinds(v)], ['TC-063'])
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
        """"for N s" moves the clock (TC-012: 19 s after the start edge), and a state a rule enters is read by the next (R1.1's Priming lets R1.2 hold, TC-014).
        R1.3 reads the start edge and the time since it, not Priming (the spec names no state for it): it holds at 20 s whatever the state then."""
        for case_id in ('TC-011', 'TC-013', 'TC-015'):   # R1.3 holds: its Fault is what the case asserts
            v = verdict(self.result, case_id)
            self.assertIn(IDS['R1.3'], v['rests_on'], case_id)
            self.assertEqual(v['verdict'], 'passes', case_id)
        for case_id in ('TC-012', 'TC-014'):   # R1.3 a negative that can fail: one condition changed at one step makes it hold
            check = next(c for c in verdict(self.result, case_id)['checks'] if c['check'] == 'negatives_fail')
            self.assertEqual((check['ok'], check['facts']['items']), (True, []), case_id)


class RecallTests(unittest.TestCase):
    """Defects the first precision fix let through. Each must be an error: a checker that quietly misses a real defect lies as surely as one that cries wolf."""

    def test_a_value_an_uncited_undecided_item_could_give_does_not_excuse_a_contradiction(self):
        """Only an item the case cites, left undecided by its steps, makes a value against the rules a conflict to look at. Any other undecided item could
        give almost any value (R1.2 Dosing, R11.1 Fault, R2.3 Maintenance, R2.2 a running pump), and would excuse every contradiction."""
        for i, (requirements, steps, expected) in enumerate([
                ('R1.1', 'pump_state=Standby; start_cmd=0->1', 'pump_state=Dosing'),
                ('R1.1', 'pump_state=Standby; start_cmd=0->1', 'pump_state=Fault'),
                ('R1.1', 'pump_state=Standby; start_cmd=0->1', 'pump_state=Maintenance'),
                ('R10.1', 'pump_state=Dosing; stop_cmd=0->1', 'pump_run_cmd=1'),
                ('R2.2', 'pump_state=Dosing; dose_mode=2', 'pump_run_cmd=0')]):
            v = verdict(judged(case(f'X{i}', requirements, steps, expected)), f'X{i}')
            agrees = check_of(v, 'agrees')
            self.assertEqual(agrees['severity'], 'error', (steps, expected))
            self.assertEqual([c['cell'] for c in agrees['facts']['contradicts']], [expected], (steps, expected))
            self.assertIn('contradicts_rule', kinds(v))

    def test_r9_2_returns_the_valve_once_r9_1_is_released(self):
        """R9.1 closes the valve on overpressure in Priming; when its conditions stop holding (6 bar), R9.2 returns it to 1. Before the fix R9.2 could never
        fire: valve=1 (right) was "not exercised" and valve=0 (wrong) passed, credited to R9.1."""
        steps = 'pump_state=Priming; line_pressure=8.5 for 3 s; line_pressure=6'
        right = verdict(judged(case('R', 'R9.2', steps, 'inlet_valve_cmd=1')), 'R')
        self.assertIn(IDS['R9.2'], right['rests_on'])
        self.assertEqual((check_of(right, 'requirements')['severity'], check_of(right, 'agrees')['severity'], check_of(right, 'positives_fail')['severity']),
                         (None, None, None))   # without R9.2 the valve stays 0: the case can fail
        both = verdict(judged(case('B', 'R9.2 R9.1', steps, 'inlet_valve_cmd=1')), 'B')   # TC-087: it cites R9.1 too, whose closing R9.2 undoes unasserted
        self.assertEqual(check_of(both, 'positives_fail')['facts']['items'], ['R9.1'])
        closed_first = verdict(judged(case('C', 'R9.2', 'pump_state=Priming; inlet_valve_cmd=0; line_pressure=8.5 for 3 s; line_pressure=6', 'inlet_valve_cmd=1')), 'C')
        self.assertEqual((check_of(closed_first, 'requirements')['severity'], check_of(closed_first, 'agrees')['severity'],
                          check_of(closed_first, 'positives_fail')['severity']), (None, None, None))
        wrong = verdict(judged(case('W', 'R9.2', steps, 'inlet_valve_cmd=0')), 'W')
        self.assertEqual([c['cell'] for c in check_of(wrong, 'agrees')['facts']['contradicts']], ['inlet_valve_cmd=0'])
        self.assertEqual(wrong['verdict'], 'fails')
        still_high = verdict(judged(case('H', 'R9.1', 'pump_state=Priming; line_pressure=8.5 for 3 s', 'inlet_valve_cmd=0; pump_state=Fault')), 'H')
        self.assertEqual(check_of(still_high, 'agrees')['severity'], None)   # in Fault with the pressure still high, R9.1 is not released: the valve stays 0 (T27)

    def test_an_effect_is_excused_only_by_a_case_where_the_same_conditions_fired(self):
        """R11.1 enters Fault on a sensor fault, a leak or 9 bar. A leak case that leaves out the Fault is not excused by a pressure case that asserts it:
        that case shows the pressure branch, not the leak one."""
        leak = case('L', 'R5.1', 'leak_sensor=0->1', 'leak_alarm=1')
        pressure = case('P', 'R11.1', 'line_pressure=9.5', 'pump_state=Fault')
        effects = check_of(verdict(judged(leak, pressure), 'L'), 'effects_asserted')['facts']
        self.assertIn('pump_state=Fault', [m['value'] for m in effects['missing']])
        self.assertNotIn('pump_state=Fault', [m['value'] for m in effects['elsewhere']])
        other_leak = case('K', 'R11.1', 'leak_sensor=1', 'pump_state=Fault')
        effects = check_of(verdict(judged(leak, pressure, other_leak), 'L'), 'effects_asserted')['facts']
        fault = next(m for m in effects['elsewhere'] if m['value'] == 'pump_state=Fault')
        self.assertEqual(fault['by'], ['K'])

    def test_one_reset_clears_the_alarm_but_does_not_leave_fault(self):
        """R5.2 holds the alarm until a reset edge while the sensor is dry; R8.2 leaves Fault on a reset edge while the alarm is 0. The alarm that one reset
        clears is read from the next step on: one reset clears the alarm, a second leaves Fault (the inferred release is not read on the edge that made it)."""
        steps = 'pump_state=Dosing; leak_sensor=0->1; leak_sensor=1->0; fault_reset=0->1'
        once = verdict(judged(case('O', 'R5.2', steps, 'leak_alarm=0')), 'O')
        self.assertNotIn(IDS['R8.2'], once['rests_on'])
        effects = check_of(once, 'effects_asserted')['facts']
        self.assertNotIn('pump_state=Standby', [m['value'] for m in effects['missing'] + effects['elsewhere']])
        twice = verdict(judged(case('T', 'R5.2 R8.2', steps + '; fault_reset=1->0; fault_reset=0->1', 'leak_alarm=0; pump_state=Standby')), 'T')
        self.assertIn(IDS['R8.2'], twice['rests_on'])
        self.assertEqual(check_of(twice, 'agrees')['severity'], None)

    def test_a_latch_excuses_any_of_its_causes(self):
        """A limit, recorded: a latch that holds names its causes, and which came first is the case's reading, so any of them is a note, not an error, even
        one the steps never caused ("leak, first_fault=no_flow")."""
        v = verdict(judged(case('F', 'R7.1', 'leak_sensor=0->1', 'first_fault=no_flow')), 'F')
        self.assertEqual(check_of(v, 'no_default')['severity'], 'note')
        self.assertNotIn('rests_on_default', kinds(v))
        self.assertIn('a latch excuses any of its causes', case_check.__doc__)


class ContextTests(unittest.TestCase):
    """"Seen in a passed run" only from a run of the case's own context (D25's label, made honest; the parked generator branch's review found the claim false
    when it was taken from runs of other steps): a passed run with the same trigger edges and the same truth for every condition of the items the case cites.
    A reaction time only from a run with the case's trigger edges. Otherwise a value a rule gives is "rule" (a note when no such run showed it, #149), and
    one nothing gives is a default."""

    def test_a_value_seen_only_in_a_run_of_other_steps_is_not_seen_here(self):
        """Standby was observed in T21, T25 and T39, none of which stops a dosing pump: no clause says a stop enters Flushing, so the Standby a stop case
        expects rests on nothing (the adjudication's TC-063). It used to be "seen in a passed run"."""
        v = verdict(judged(case('S', 'R10.1', 'pump_state=Dosing; tank_level=40; stop_cmd=0->1; wait 30 s', 'pump_run_cmd=0; pump_state=Standby')), 'S')
        self.assertEqual([(c['cell'], c['source']) for c in v['cells']], [('pump_run_cmd=0', 'rule'), ('pump_state=Standby', 'default')])
        self.assertEqual((check_of(v, 'values_seen')['severity'], check_of(v, 'values_seen')['facts']['expected']), ('error', ['pump_state=Standby']))
        self.assertEqual(check_of(v, 'no_default')['severity'], 'error')
        self.assertEqual(v['verdict'], 'fails')

    def test_a_run_counts_only_with_the_cases_trigger_and_the_same_cited_conditions(self):
        same = verdict(judged(case('T', 'R8.2', 'pump_state=Fault; leak_alarm=0; fault_reset=0->1', 'inlet_valve_cmd=1')), 'T')
        self.assertEqual(same['cells'][0]['source'], 'evidence')   # T25: the same steps
        alike = verdict(judged(case('M', 'R2.2', 'pump_state=Dosing; dose_mode=4', 'inlet_valve_cmd=1')), 'M')
        self.assertEqual(alike['cells'][0]['source'], 'evidence')   # T09, mode 3: R2.2's conditions hold there as here
        other = verdict(judged(case('V', 'R7.2', 'pump_state=Fault; dose_mode=6', 'inlet_valve_cmd=1')), 'V')
        self.assertEqual(other['cells'][0]['source'], 'default')   # T23 is in mode 2, where R7.2 holds; T24 (mode 6) never observed the valve
        edge = verdict(judged(case('E', 'R2.2', 'pump_state=Dosing; dose_mode=3; start_cmd=0->1', 'inlet_valve_cmd=1')), 'E')
        self.assertEqual(edge['cells'][0]['source'], 'default')   # T09 has no start edge
        # an output nothing in the case sets rests on where the bench starts it: the case's reading, a note, never "seen in a passed run"
        self.assertEqual((check_of(other, 'no_default')['severity'], check_of(other, 'no_default')['facts']['read']),
                         ('note', [{'cell': 'inlet_valve_cmd=1', 'why': 'unset', 'by': []}]))
        self.assertEqual([k for k in kinds(other) if k in ('rests_on_default', 'value_never_seen')], [])   # (it fails only on what R2.3 and R2.1 give, left out)

    def test_a_value_a_passed_run_of_the_same_context_observed_otherwise_is_an_error(self):
        """Review blocker on the case's reading: a passed run with the case's own steps (trigger and cited conditions) that observed another value goes
        against it. The valve was 1 in each of these runs; a case expecting 0 there is an error naming the run, never a note (recall)."""
        for requirements, steps, expected, by in (('R8.2', 'pump_state=Fault; leak_alarm=0; fault_reset=0->1', 'pump_state=Standby', 'T25'),
                                                  ('R6.2', 'pump_state=Flushing; pump_run_cmd=0 for 30 s', 'pump_state=Standby', 'T21'),
                                                  ('R1.1', 'pump_state=Standby; start_cmd=0->1', 'pump_state=Priming', 'T01'),
                                                  ('R2.2', 'pump_state=Dosing; dose_mode=3', 'pump_run_cmd=1', 'T09'),
                                                  ('R7.2', 'pump_state=Fault; dose_mode=2', 'pump_run_cmd=0', 'T23')):
            v = verdict(judged(case('P', requirements, steps, f'{expected}; inlet_valve_cmd=0')), 'P')
            seen = check_of(v, 'values_seen')
            self.assertEqual((v['verdict'], seen['severity']), ('fails', 'error'), steps)
            self.assertIn({'value': 'inlet_valve_cmd=0', 'observed': 'inlet_valve_cmd=1', 'runs': [by]}, seen['facts']['against'], steps)
            self.assertEqual([r['value'] for r in seen['facts']['expected_read']], [], steps)
            with speaking('en'):
                self.assertIn(f'a passed run with these steps observed inlet_valve_cmd=1 ({by})', case_check.says(seen), steps)
            with speaking('zh'):
                self.assertIn(by, case_check.says(seen), steps)

    def test_a_reaction_time_needs_a_run_with_the_cases_trigger(self):
        """T29 saw the run command at 0 within 150 ms of a stop: that time says nothing about a dose mode (no edge) or a leak (another edge)."""
        for requirements, steps in (('R2.1', 'dose_mode=5'), ('R5.1', 'leak_sensor=0->1')):
            v = verdict(judged(case('X', requirements, steps, 'pump_run_cmd=0 within 150 ms')), 'X')
            self.assertEqual(v['cells'][0]['source'], 'default', steps)
            self.assertIn('rests_on_default', kinds(v), steps)
        stop = verdict(judged(case('Y', 'R10.1', 'tank_level=18; stop_cmd=0->1', 'pump_run_cmd=0 within 150 ms')), 'Y')
        self.assertEqual(stop['cells'][0]['source'], 'evidence')   # T29: the same trigger

    def test_a_rule_value_no_run_of_the_context_showed_is_a_note(self):
        """R2.1 gives the run command 0 in mode 5; no passed run starts the pump in mode 5. A rule's value, not yet seen here: coverage, a note (#149)."""
        v = verdict(judged(case('R', 'R2.1', 'dose_mode=5; start_cmd=0->1', 'pump_run_cmd=0')), 'R')
        check = check_of(v, 'values_seen')
        self.assertEqual((v['cells'][0]['source'], check['severity'], check['facts']['expected_given']), ('rule', 'note', ['pump_run_cmd=0']))
        self.assertEqual(v['verdict'], 'passes')

    def test_on_the_independent_set_a_kept_value_is_a_default_noted_not_seen(self):
        """TC-034 keeps first_fault=none, TC-086 keeps Priming, TC-071's Standby rests on R8.2, which the steps leave undecided (leak_alarm unsaid): each
        was "seen in a passed run" from runs of other steps. Now a default, a note (the adjudication calls these cases fine), never an error. No passed run
        has their setup, so none can show the reading wrong: each needs a look (review of 99af8df8), never passes."""
        result = run()
        for case_id, cell, why in (('TC-034', 'first_fault=none', 'kept'), ('TC-086', 'pump_state=Priming', 'kept'), ('TC-071', 'pump_state=Standby', 'undecided')):
            v = verdict(result, case_id)
            self.assertEqual(next(c['source'] for c in v['cells'] if c['cell'] == cell), 'default', case_id)
            self.assertIn(why, [r['why'] for r in check_of(v, 'no_default')['facts']['read'] if r['cell'] == cell], case_id)
            self.assertEqual((v['verdict'], kinds(v)), ('needs_runs', []), case_id)
            self.assertIn({'check': 'values_seen', 'cell': cell, 'why': why, 'setup': True}, v['no_runs'], case_id)


class CrossCaseTests(unittest.TestCase):
    def test_an_item_with_no_start_state_or_scope_is_excused_in_any_state(self):
        """R4.1 holds in any state: a case that cites it and leaves out its Fault is excused by one asserting that Fault from another state (TC-072, which
        the leader called a debatable error on R4.1). An item with a start state or a scope is still claimed where it starts."""
        left_out = case('A', 'R4.1', 'pump_state=Dosing; dose_mode=2; line_pressure=8.5 for 3 s', 'pump_run_cmd=0')
        asserted = case('B', 'R4.1', 'pump_state=Standby; line_pressure=8.5 for 3 s', 'pump_state=Fault')
        effects = check_of(verdict(judged(left_out, asserted), 'A'), 'effects_asserted')
        self.assertEqual((effects['severity'], [m['by'] for m in effects['facts']['elsewhere']]), ('note', [['B']]))
        self.assertEqual(check_of(verdict(judged(left_out), 'A'), 'effects_asserted')['severity'], 'error')   # alone, no case asserts it
        guarded = {e['clause']: case_check._guarded(stored(e)) for e in ITEMS}
        self.assertEqual([c for c, g in guarded.items() if g], ['R1.1', 'R1.2', 'R2.2', 'R4.2', 'R6.2', 'R6.3', 'R7.2', 'R8.2', 'R9.1'])
        self.assertEqual(verdict(run(), 'TC-072')['verdict'], 'passes')


class UndoTests(unittest.TestCase):
    STEPS = 'pump_state=Priming; line_pressure=8.5 for 3 s; leak_sensor=0->1; line_pressure=6'

    def test_an_event_undoing_another_rules_write_is_a_conflict_naming_both(self):
        """R5.1 shuts the valve on the leak; when the pressure falls, R9.2 (R9.1 released) reopens it. Not settled by who wrote last: a conflict to look at,
        naming both, whichever value the case asserts."""
        for expected, by in (('inlet_valve_cmd=1', 'R9.2'), ('inlet_valve_cmd=0', 'R5.1')):
            v = verdict(judged(case('U', 'R9.2 R5.1', self.STEPS, expected)), 'U')
            agrees = check_of(v, 'agrees')
            self.assertEqual((agrees['severity'], agrees['facts']['contradicts']), ('note', []), expected)
            undo = next(c for c in agrees['facts']['conflicts'] if any(g.get('undoes') for g in c['gives']))
            self.assertEqual([(g['items'], g['value']) for g in undo['gives']], [(['R5.1'], 'inlet_valve_cmd=0'), (['R9.2'], 'inlet_valve_cmd=1')])
            self.assertEqual(v['cells'][0]['by'], [by])
            with speaking('en'):
                self.assertIn('R5.1 gives inlet_valve_cmd=0; then R9.2 sets inlet_valve_cmd=1, undoing it', case_check.says(agrees))
        released = verdict(judged(case('R', 'R9.2', 'pump_state=Priming; line_pressure=8.5 for 3 s; line_pressure=6', 'inlet_valve_cmd=1')), 'R')
        self.assertEqual(check_of(released, 'agrees')['facts']['conflicts'], [])   # R9.2 returning what R9.1 closed is what it is for
        start = verdict(judged(case('P', 'R1.3', 'pump_state=Standby; start_cmd=0->1; flow_rate=4 for 20 s', 'pump_state=Fault')), 'P')
        self.assertEqual(check_of(start, 'agrees')['facts']['conflicts'], [])   # R1.3's Fault after R1.1's Priming is a transition


# The held-out set's real defects (heldout-adjudication.md, Pass 1 and Pass 2) and the kind each is found as: 5 of its 6. The sixth, C26, asserts R5.1's
# results ("in that order") without their order. It is a note, not an error (D27): a case-level error is only what the author could fix in the case's own
# grammar, and the plain columns cannot state an order ("within N ms" is an upper bound from the trigger, for every output alike). The order is reported
# instead as a required check no case covers, for every item whose results follow in order.
HELD_OUT_REAL = {'C34': 'effect_not_asserted', 'C35': 'requirement_not_exercised'}
# C15 and C46 (a positive that cannot fail) are real defects too, but of a class the adjudicators split on: each needs a look since D37 (D37Tests).
# C49 (R8.2 cited and never exercised) was an error as a negative that cannot fail. Its R8.2 is undecided, not false: a reset edge alone still reads
# leak_alarm, which the case never gives. Since D26 that is a note naming leak_alarm: S TC-R11.1-06 and TC-R11.2-05 have the same steps and the same
# citation and are adjudicated clean, so no rule on the case's own columns tells C49 apart from them (HeldOutTests.test_c49_is_a_note_now).


class HeldOutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = case_check.judge(HELD_OUT, RECORDS, items(), VOCABULARY, STATE_NAMES, 1)

    def test_the_set_is_the_one_adjudicated(self):
        self.assertEqual(len(HELD_OUT), 49)
        self.assertNotIn('dip', (FIXTURE / 'independent' / 'direct-ai-compact-v1.csv').read_text(encoding='utf-8').casefold())

    def test_every_real_defect_is_an_error(self):
        for case_id, kind in HELD_OUT_REAL.items():
            v = verdict(self.result, case_id)
            self.assertEqual(v['verdict'], 'fails', case_id)
            if kind:
                self.assertIn(kind, kinds(v), case_id)

    def test_a_positive_that_cannot_fail_is_found(self):
        """C15 and C46 expect the valve to open to 1 in Dosing, where it is 1 before anything happens (T09, T15): they pass whether or not the rule is built.
        Found, at the severity D37 gives the class: a look."""
        for case_id in ('C15', 'C46'):
            check = check_of(verdict(self.result, case_id), 'positives_fail')
            self.assertEqual((check['severity'], [c['cell'] for c in check['facts']['cells']]), ('look', ['inlet_valve_cmd=1']), case_id)

    def test_results_in_order_are_a_note_on_the_case_and_an_omission_of_the_set(self):
        """C26: a note that it cannot check the order of R5.1's results (see HELD_OUT_REAL), and the order an omission of the set."""
        v = verdict(self.result, 'C26')
        check = check_of(v, 'order_checked')
        self.assertEqual((check['severity'], check['facts']['items'][0]['item']), ('note', 'R5.1'))
        self.assertNotIn('order_not_checked', kinds(v))
        self.assertIn(('R5.1', 'order'), {(m['clause'], m['check']) for m in self.result['omissions']['missing']})

    def test_c49_is_a_note_now(self):
        check = check_of(verdict(self.result, 'C49'), 'negatives_fail')
        self.assertEqual((check['severity'], check['facts']['items'], check['facts']['undecided']), ('note', [], [{'item': 'R8.2', 'unsaid': ['leak_alarm']}]))

    def test_c45_exercises_r9_2(self):
        """C45 makes R9.1 hold in Priming and then release (6 bar): R9.2 is exercised, and the case is judged on substance, not as "not exercised"."""
        v = verdict(self.result, 'C45')
        self.assertNotIn('requirement_not_exercised', kinds(v))
        self.assertIn(IDS['R9.2'], v['rests_on'])


class D26Tests(unittest.TestCase):
    """The D26 precision test (eval-rehearsal/d26-precision-2026-12-08, kept outside the repository) ran the check on 8 independent sets and found three
    classes of error that landed on cases their adjudication calls clean, never on a real one but for 2. Each case here is copied from those sets, as
    written. Each fix is narrow: an error only where the case's own grammar could have said otherwise (D27), and never from the purpose text (D25)."""

    def test_a_run_from_another_start_state_is_no_evidence_against_a_value(self):
        """P AI-022 holds 8.5 bar for 1.9 s in Standby and keeps Standby; T15 held 8.5 bar for 1 s in Dosing and observed Dosing. J AI-008 holds 5.1 L/h
        for 5 s in Standby; T16 starts in Dosing (where R4.2 tripped Fault). Neither run shares the case's start state and preconditions, so neither goes
        against the Standby the steps leave: not an error (D26: 23 such errors, all on clean cases). But no run with this setup could show it wrong either:
        the check cannot be made, so the case needs a look, never passes (review of 99af8df8)."""
        for case_id, requirements, steps in (('AI-022', 'R4.1', 'pump_state=Standby; line_pressure=8.5 for 1900 ms'),
                                             ('AI-008', 'R1.2', 'pump_state=Standby; dose_mode=2; tank_level=50; line_pressure=5; leak_sensor=0; flow_sensor_ok=1; '
                                                                'flow_setpoint=10; start_cmd=0; flow_rate=5.1 for 5 s')):
            v = verdict(judged(case(case_id, requirements, steps, 'pump_state=Standby')), case_id)
            seen = check_of(v, 'values_seen')
            self.assertEqual((seen['severity'], seen['facts']['expected'], seen['facts']['against']), ('note', [], []), case_id)
            self.assertEqual([(r['value'], r['why']) for r in seen['facts']['expected_read']], [('pump_state=Standby', 'kept')], case_id)
            self.assertEqual(check_of(v, 'no_default')['severity'], 'note', case_id)
            self.assertEqual((v['verdict'], kinds(v)), ('needs_runs', []), case_id)
            self.assertEqual(v['no_runs'], [{'check': 'values_seen', 'cell': 'pump_state=Standby', 'why': 'kept', 'setup': True}], case_id)
            with speaking('en'):
                self.assertIn('no passed run with this setup', case_check._no_runs_says(v['no_runs'][0]), case_id)
            with speaking('zh'):
                self.assertIn('pump_state=Standby', case_check._no_runs_says(v['no_runs'][0]), case_id)

    def test_a_level_no_cited_rule_reads_or_one_in_the_same_class_still_meets_the_run(self):
        """Review of 99af8df8: exact matching let a case escape its run. A level the cited items never read (tank_level for R4.1 and R8.2) is left out of
        the match, and a level they read matches by the classes the confirmed rule items tell apart (8.5 and 8.6 bar are both above R4.1's 8 and below
        R11.1's 9). Each case still meets T15 or T25, which saw the valve at 1: an error naming the run."""
        for requirements, steps, run_id in (('R4.1', 'pump_state=Dosing; line_pressure=8.5 for 1 s; tank_level=50', 'T15'),
                                            ('R4.1', 'pump_state=Dosing; line_pressure=8.6 for 1 s', 'T15'),
                                            ('R8.2', 'pump_state=Fault; leak_alarm=0; tank_level=50; fault_reset=0->1', 'T25')):
            v = verdict(judged(case('X', requirements, steps, 'inlet_valve_cmd=0')), 'X')
            seen = check_of(v, 'values_seen')
            self.assertEqual((v['verdict'], seen['severity']), ('fails', 'error'), steps)
            self.assertEqual(seen['facts']['against'], [{'value': 'inlet_valve_cmd=0', 'observed': 'inlet_valve_cmd=1', 'runs': [run_id]}], steps)

    def test_a_level_in_another_class_is_another_setup(self):
        """9.5 bar is above R11.1's 9: not T15's setup. No run shares it, so the case needs a look rather than passing or failing on T15."""
        v = verdict(judged(case('X', 'R4.1', 'pump_state=Dosing; line_pressure=9.5 for 1 s', 'inlet_valve_cmd=0')), 'X')
        self.assertEqual(check_of(v, 'values_seen')['facts']['against'], [])
        self.assertNotEqual(v['verdict'], 'passes')

    def test_a_run_from_the_same_start_state_and_preconditions_still_goes_against_a_value(self):
        """T15's own steps, expecting the valve at 0 where T15 saw it at 1: the run shares the case's start state and preconditions, an error naming it.
        T28 (6 bar in Priming) is no longer named with it: another start state."""
        v = verdict(judged(case('T', 'R4.1', 'pump_state=Dosing; line_pressure=8.5 for 1 s', 'pump_state=Dosing; inlet_valve_cmd=0')), 'T')
        seen = check_of(v, 'values_seen')
        self.assertEqual((seen['severity'], seen['facts']['against']),
                         ('error', [{'value': 'inlet_valve_cmd=0', 'observed': 'inlet_valve_cmd=1', 'runs': ['T15']}]))

    def test_a_negative_left_undecided_by_an_unsaid_value_is_a_note_naming_it(self):
        """S TC-R8.2-06 gives a falling reset edge in Fault: changed alone to a rising one, R8.2 still reads leak_alarm, which the case never gives (only
        R5.1 sets it, on a leak edge the case does not make). J AI-039: R6.2 changed alone to Flushing still reads how long the run command has been 0,
        which the steps leave unsaid (R2.1 sets it in mode 1, from a value never given; the run command 0 is asserted here, which J AI-039 left out, an
        error of its own). Undecided is not "cannot fail": a note naming what is unsaid
        (D26: 11 such errors on clean cases). A negative every single change leaves false is still an error (D06 to D08, JudgeTests)."""
        for case_id, requirements, steps, expected, unsaid, said in (
                ('TC-R8.2-06', 'R8.2', 'fault_reset=1; leak_sensor=0; pump_state=Fault; fault_reset=1->0; wait 2 s', 'pump_state=Fault', ['leak_alarm'],
                 'leak_alarm'),
                ('AI-039', 'R6.2', 'pump_state=Dosing; dose_mode=1; flow_rate=50; flow_setpoint=50; leak_sensor=0; flow_sensor_ok=1; line_pressure=3; '
                                   'tank_level=50; wait 31 s', 'pump_state=Dosing; pump_run_cmd=0', ['held_ms(pump_run_cmd=0)'], 'how long pump_run_cmd=0 has held')):
            v = verdict(judged(case(case_id, requirements, steps, expected)), case_id)
            check = check_of(v, 'negatives_fail')
            self.assertEqual((check['severity'], check['facts']['items'], check['facts']['undecided']), ('note', [], [{'item': requirements, 'unsaid': unsaid}]), case_id)
            self.assertEqual(kinds(v), [], case_id)   # (it needs a look: no passed run has its setup)
            with speaking('en'):
                self.assertIn(f'Cannot tell whether this negative of {requirements} can fail', case_check.says(check), case_id)
                self.assertIn(said, case_check.says(check), case_id)
            with speaking('zh'):
                self.assertIn(requirements, case_check.says(check), case_id)

    def test_a_level_written_where_an_item_reads_a_change_is_a_note(self):
        """S TC-R1.1-03 and Q AI-002 hold start_cmd at 0 in Standby: R1.1 reads a change from 0 to 1, and the value before is unsaid. "start_cmd=0 for
        5 s" is as much as the plain grammar can say of "no edge", so it is not an error (D27): a note naming the value before (D26: 7 such errors on clean
        cases, 2 on debatable ones, none on a real one)."""
        for case_id, steps in (('TC-R1.1-03', 'pump_state=Standby; start_cmd=0 for 5 s'), ('AI-002', 'pump_state=Standby; start_cmd=0 for 1 s')):
            v = verdict(judged(case(case_id, 'R1.1', steps, 'pump_state=Standby')), case_id)
            check = check_of(v, 'requirements')
            self.assertEqual((check['severity'], check['facts']['undecided']), ('note', [{'item': 'R1.1', 'unsaid': ['start_cmd@before']}]), case_id)
            self.assertEqual((v['verdict'], kinds(v)), ('passes', []), case_id)


class D37Tests(unittest.TestCase):
    """D37 (ops/DECISIONS.md): an error class whose errors on independent adjudicated sets are not majority real reports its cases as "needs a look", the
    status #195 added (needs_runs), with the class's reason, counted apart from passes and fails. On the D26 sets positive_cannot_fail was 15 real against
    13 clean (P1, the valve already at 1: C15 and C46) and 15 against 16 (P2, a rule whose writes another undoes: TC-087). Classes with more real than clean
    (requirement_not_exercised's unheld item, value_never_seen with no rule and no run) stay errors."""

    @classmethod
    def setUpClass(cls):
        cls.held = case_check.judge(HELD_OUT, RECORDS, items(), VOCABULARY, STATE_NAMES, 1)
        cls.indep = run()

    def test_c15_and_c46_need_a_look_with_the_reason(self):
        for case_id, item in (('C15', 'R3.2'), ('C46', 'R10.1')):
            v = verdict(self.held, case_id)
            self.assertEqual((v['verdict'], kinds(v)), ('needs_runs', []), case_id)
            self.assertEqual(check_of(v, 'positives_fail')['severity'], 'look', case_id)
            [look] = [n for n in v['no_runs'] if n.get('why') == 'may_not_fail']
            self.assertEqual((look['check'], look['why'], look['cell'], look['item'], look['state']),
                             ('positives_fail', 'may_not_fail', 'inlet_valve_cmd=1', item, 'pump_state=Dosing'), case_id)
            with speaking('en'):
                self.assertEqual(case_check._no_runs_says(look), f'this case may not be able to fail: inlet_valve_cmd already rests at 1 in pump_state=Dosing ({item}; T09, T15)')
            with speaking('zh'):
                self.assertEqual(case_check._no_runs_says(look), f'这个用例可能不会失败：inlet_valve_cmd 在 pump_state=Dosing 里本来就是 1（{item}；T09, T15）')

    def test_a_rule_another_undoes_needs_a_look(self):
        """TC-087 cites R9.1 in Priming: R9.2 reopens the valve R9.1 closed, and every expected value comes out the same without R9.1."""
        v = verdict(self.indep, 'TC-087')
        self.assertEqual((v['verdict'], kinds(v), v['no_runs']), ('needs_runs', [], [{'check': 'positives_fail', 'why': 'undone', 'item': 'R9.1'}]))
        with speaking('en'):
            self.assertIn('this case may not be able to fail: other rules change back what R9.1 sets', case_check._no_runs_says(v['no_runs'][0]))
        with speaking('zh'):
            self.assertIn('R9.1', case_check._no_runs_says(v['no_runs'][0]))

    def test_unheld_and_unseen_values_stay_errors(self):
        """C35 (real: 30 s counted from the stop, not from the pump going off) expects what R6.2 gives without making R6.2 hold (U2), and a value no rule
        gives and no run observed (V2): both classes have more real than clean, so the case still fails."""
        v = verdict(self.held, 'C35')
        self.assertEqual(v['verdict'], 'fails')
        self.assertIn('requirement_not_exercised', kinds(v))
        self.assertIn('value_never_seen', kinds(v))
        self.assertEqual(check_of(v, 'requirements')['facts']['unheld'][0]['item'], 'R6.2')

    def test_a_set_with_cases_that_need_a_look_is_counted_apart(self):
        for result in (self.held, self.indep):
            self.assertGreater(result['needs_runs'], 0)
            self.assertEqual(result['passes'] + result['fails'] + result['needs_runs'], result['cases'])
            self.assertEqual(result['errors']['by_kind']['positive_cannot_fail'], 0)


if __name__ == '__main__':
    unittest.main()


class NoRunEvidenceTests(unittest.TestCase):
    """Review of 9d59915f: with no passed run the check cannot know what an output rests at before the trigger (positives_fail learns it from the runs:
    _resting) nor whether a run goes against a value a case reads (values_seen turns that note into an error only on a run that contradicts it). A verdict
    that rests on either is "needs a look: no run evidence" (needs_runs), never "passes", and is counted apart from passes and fails. C15 and C46 are real
    defects of the held-out set; TC-027, TC-028 and TC-089 share them. With the fixture's records each needs a look as well, for another reason (D37):
    the runs show the valve already at 1, and the adjudicators split on whether that is a defect."""

    @classmethod
    def setUpClass(cls):
        cls.held, cls.held_alone = (case_check.judge(HELD_OUT, r, items(), VOCABULARY, STATE_NAMES, 1) for r in (RECORDS, []))
        cls.indep, cls.indep_alone = (case_check.judge(INDEPENDENT, r, items(), VOCABULARY, STATE_NAMES, 1) for r in (RECORDS, []))

    def test_the_repro_cases_need_a_look_with_no_runs_and_with_the_records(self):
        for with_runs, alone, ids in ((self.held, self.held_alone, ('C15', 'C46')), (self.indep, self.indep_alone, ('TC-027', 'TC-028', 'TC-089'))):
            for case_id in ids:
                self.assertIn('may_not_fail', [n['why'] for n in verdict(with_runs, case_id)['no_runs']], case_id)
                self.assertEqual(verdict(with_runs, case_id)['verdict'], 'needs_runs', case_id)
                v = verdict(alone, case_id)
                self.assertEqual(v['verdict'], 'needs_runs', case_id)
                self.assertTrue(v['no_runs'], case_id)
        for case_id in ('C15', 'C46'):   # the valve rests at 1 in Dosing (T09, T15): with no run that is unknown, so whether R3.2 or R10.1 can fail is too
            unknown = [n for n in verdict(self.held_alone, case_id)['no_runs'] if n['check'] == 'positives_fail']
            self.assertEqual([n['cell'] for n in unknown], ['inlet_valve_cmd=1'], case_id)

    def test_with_no_runs_no_case_passes_that_the_records_fail(self):
        for with_runs, alone in ((self.held, self.held_alone), (self.indep, self.indep_alone)):
            for v in alone['verdicts']:
                if v['verdict'] == 'passes':
                    self.assertEqual(verdict(with_runs, v['id'])['verdict'], 'passes', v['id'])
            counted = alone['passes'] + alone['fails'] + alone['needs_runs']
            self.assertEqual(counted, alone['cases'])
            self.assertEqual(alone['needs_runs'], sum(v['verdict'] == 'needs_runs' for v in alone['verdicts']))
            self.assertGreater(alone['needs_runs'], 0)
            self.assertEqual(alone['evidence'], False)

    def test_with_the_records_only_d37_or_a_missing_setup_needs_a_look(self):
        """With records what is left to look at is D37's (a positive that may not be able to fail), or a reading no passed run with the case's setup could
        show wrong (review of 99af8df8), never "no run evidence"."""
        for result in (self.held, self.indep):
            self.assertEqual(result['evidence'], True)
            looks = [v for v in result['verdicts'] if v['no_runs']]
            self.assertEqual(result['needs_runs'], sum(v['verdict'] == 'needs_runs' for v in result['verdicts']))
            self.assertEqual([n for v in looks for n in v['no_runs'] if n.get('why') not in ('may_not_fail', 'undone') and not n.get('setup')], [])

    def test_a_case_that_needs_runs_does_not_cover_the_positive_it_cannot_show_can_fail(self):
        missing = {(m['clause'], m['check']) for m in case_check.judge([c for c in HELD_OUT if c['id'] == 'C15'], [], items(), VOCABULARY, STATE_NAMES, 1)['omissions']['missing']}
        self.assertIn(('R3.2', 'positive'), missing)
