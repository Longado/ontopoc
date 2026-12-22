"""Case-level change reach (D30): given a case set made elsewhere and a new version of the document it was written for, which cases the new version affects,
and why; every affected case gets one label (renumber_only, expectation_may_change, obsolete, silent_flip), the rest are listed as unaffected.

The target is the rehearsal's (eval-rehearsal/arm2-v2-adjudication.md, kept outside the repository, section 2a): a direct AI's 106 cases for spec v1
(tests/fixtures/dosing/independent/direct-ai-cases-v1.csv) against spec v2 (tests/fixtures/dosing/spec-v2.md). An independent adjudicator, reading the spec
alone, found 18 cases that need action: 6 stale-reference, 6 stale-expectation, 5 obsolete and 1 silently flipped (TC-071, which cites nothing v2 changed but
reaches Fault through R4.1's 8.5 bar for 3 s), and called the other 88 unchanged-valid. The reach must find all 18, each with its kind, and flag very few of
the 88, each explained here.

The adjudication's kinds and this tool's labels (a tool reads the change, not the adjudicator's later reading of whether the expected value still holds):
- stale-reference by a renumber (R2.3 is R2.4 in v2: TC-018, TC-025, TC-075): renumber_only;
- stale-reference by a cited clause whose words changed (R11.2's mode 3 became mode 1: TC-099, TC-100, TC-103): expectation_may_change (the expected value
  happens to still hold through other clauses; that is the adjudicator's reading, which the tool leaves to a person);
- stale-expectation (TC-040, TC-066, TC-068, TC-070, TC-072, TC-085): expectation_may_change;
- obsolete (TC-035 to TC-039, citing only the removed R4.1): obsolete;
- silently flipped (TC-071): silent_flip.

A reference is followed however deep (DeepReferenceReachTests, invented branch-library lending rules): a case citing an item seven references from the
changed clause may change, with the chain as its reason.

The fixture is invented (an invented controller, cases one model wrote, one adjudication): it proves the mechanics only. No model is called anywhere."""
import csv
import io
import json
import unittest
from pathlib import Path
from urllib.parse import quote as url_quote

from ontology_poc_generator import access, rule_items
from ontology_poc_generator.grammars import plain
from tests.test_case_check import RECORDS_TEXT, items
from tests.test_change_walk import SPEC_V2, ChangeWalkCase, passages_of
from tests.test_rule_items import FIXTURE, ITEMS, SPEC, STATE_NAMES, STATES, VOCABULARY, part

ARM2 = (FIXTURE / 'independent' / 'direct-ai-cases-v1.csv').read_text(encoding='utf-8')
CASES = [plain.read_case(r) for r in csv.DictReader(io.StringIO(ARM2))]
# arm2-v2-adjudication.md, section 2a: the 18 cases that need action, with the label each kind maps to (see the module docstring)
STALE = {**{c: 'renumber_only' for c in ('TC-018', 'TC-025', 'TC-075')},
         **{c: 'expectation_may_change' for c in ('TC-099', 'TC-100', 'TC-103')},
         **{c: 'expectation_may_change' for c in ('TC-040', 'TC-066', 'TC-068', 'TC-070', 'TC-072', 'TC-085')},
         **{c: 'obsolete' for c in ('TC-035', 'TC-036', 'TC-037', 'TC-038', 'TC-039')},
         'TC-071': 'silent_flip'}
# Cases the adjudication calls unchanged-valid that the reach may flag, each with why. At most these.
EXPLAINED = {
    'TC-087': 'cites R9.1, which reads the removed R4.1, and R9.1 held there (8.5 bar for 3 s in Priming): the adjudication itself marks it "at risk from K1", '
              'the dangling reference: under one reading R9.1 never fires and the case passes vacuously',
}
R11_1_V2 = 'The controller shall enter Fault when flow_sensor_ok is 0, when leak_sensor is 1, when the tank level is below 5 %, or when the line pressure is above 9 bar'
TANK_BELOW_5 = {'form': 'threshold', 'term': 'tank_level', 'op': 'lt', 'value': 5, 'unit': '%'}
NEW_R11_1 = 'reqrule:ffffffffffff-a'


def r11_1_v2() -> dict:
    """R11.1 as a builder writes it again on version 2: the tank branch added to its any-group."""
    e = next(x for x in ITEMS if x['clause'] == 'R11.1')
    when = json.loads(json.dumps(e['when']))
    when['any'].insert(2, TANK_BELOW_5)
    return {'kind': 'state', 'when': when, 'then': e['then']}


def current(with_r11_1=True) -> dict:
    """The rule items citing version 2: R11.1 written again (R11.2's one number is read through change_walk.projected; the rest carry over)."""
    if not with_r11_1:
        return {}
    old = items()[next(i for i, v in items().items() if v['clause'] == 'R11.1')]
    return {NEW_R11_1: {**old, 'content': {**old['content'], **rule_items.validate(r11_1_v2(), VOCABULARY, STATE_NAMES), 'quote': R11_1_V2}, 'clause': 'R11.1'}}


def reach(cases=None, with_r11_1=True) -> dict:
    from ontology_poc_generator import case_reach
    return case_reach.reach(CASES if cases is None else cases, passages_of(SPEC), passages_of(SPEC_V2), items(), current(with_r11_1), VOCABULARY, STATE_NAMES)


def labels(result: dict) -> dict:
    return {a['id']: a['label'] for a in result['affected']}


def case(case_id: str, requirements: str, steps: str, expected: str) -> dict:
    return plain.read_case({'id': case_id, 'purpose': 'a case', 'requirements': requirements, 'version': '1', 'steps': steps, 'expected': expected})


class ArmTwoReachTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = reach()

    def test_the_set_is_the_one_adjudicated(self):
        self.assertEqual(len(CASES), 106)
        self.assertEqual(len(STALE), 18)

    def test_every_stale_case_is_found_with_its_kind(self):
        found = labels(self.result)
        self.assertEqual({c: found.get(c) for c in STALE}, STALE)

    def test_few_unchanged_valid_cases_are_flagged_and_each_is_explained(self):
        false = sorted(set(labels(self.result)) - set(STALE))
        self.assertLessEqual(set(false), set(EXPLAINED), false)
        self.assertLessEqual(len(false), 3)
        self.assertEqual((self.result['counts']['cannot_tell'], self.result['cannot_tell']), (0, []))   # R11.1 written again: every changed clause is read
        self.assertEqual(self.result['counts']['affected'] + self.result['counts']['unaffected'], 106)
        self.assertEqual(sorted(self.result['unaffected'] + [a['id'] for a in self.result['affected']]), sorted(c['id'] for c in CASES))

    def test_each_affected_case_says_why(self):
        by = {a['id']: a for a in self.result['affected']}
        self.assertEqual([(w['kind'], w['clause'], w['to']) for w in by['TC-018']['why']], [('renumbered', 'R2.3', 'R2.4')])
        self.assertEqual([(w['kind'], w['clause']) for w in by['TC-035']['why']], [('removed', 'R4.1')])
        self.assertEqual([(w['kind'], w['clause'], w['change']) for w in by['TC-099']['why']], [('changed', 'R11.2', 'value')])
        self.assertEqual([(w['kind'], w['clause'], w['was'], w['now']) for w in by['TC-071']['why']], [('flip', 'R4.1', True, False)])
        reference = next(w for w in by['TC-085']['why'] if w['kind'] == 'reference')
        self.assertEqual((reference['clause'], reference['via']), ('R9.1', ['R4.1']))

    def test_silent_flips_come_first(self):
        self.assertEqual(self.result['affected'][0]['id'], 'TC-071')
        order = [a['label'] for a in self.result['affected']]
        self.assertEqual(order, sorted(order, key=['silent_flip', 'expectation_may_change', 'obsolete', 'renumber_only'].index))

    def test_a_cited_clause_that_changed_where_the_case_does_not_reach_it_is_unaffected(self):
        """R11.1 gained a tank branch, and R11.2 still holds in mode 5: a case whose steps decide them the same way on both versions is not flagged."""
        for unchanged in ('TC-097', 'TC-098', 'TC-101', 'TC-102'):
            self.assertIn(unchanged, self.result['unaffected'])

    def test_an_added_branch_flips_a_case_that_reaches_it(self):
        """No v1 case puts the tank below 5 %; one that does, without citing R11.1, is a silent flip of the added branch."""
        found = reach([case('X1', 'R3.1', 'pump_state=Dosing; dose_mode=2; tank_level=12->4', 'pump_run_cmd=0; inlet_valve_cmd=0')])
        self.assertEqual(labels(found), {'X1': 'silent_flip'})
        self.assertEqual([(w['clause'], w['change'], w['was'], w['now']) for w in found['affected'][0]['why']], [('R11.1', 'structural', None, True)])   # unsaid on version 1 (no fault input given), holding on version 2

    def test_a_clause_that_now_sets_another_value_is_found_cited_or_not(self):
        """The reviewer's probe: R7.2 changed from "shall be 0" to "shall be 1". A case citing R7.2 and one reaching Fault through R11.1 both hold R7.2 on both
        versions; what it sets differs, so the first is expectation_may_change and the second a silent flip. Read through change_walk.projected, and through an
        item written again on the new version."""
        from ontology_poc_generator import case_reach
        spec2 = SPEC.replace('R7.2 In Fault the pump run command shall be 0', 'R7.2 In Fault the pump run command shall be 1')
        self.assertNotEqual(spec2, SPEC)
        old = items()
        r72 = next(i for i, v in old.items() if v['clause'] == 'R7.2')
        then = json.loads(json.dumps(old[r72]['content']['then']).replace('"to": "0"', '"to": "1"'))
        written = {'reqrule:eeeeeeeeeeee-a': {**old[r72], 'content': {**old[r72]['content'], 'then': then}, 'clause': 'R7.2'}}
        cases = [case('Y4', 'R7.2', 'pump_state=Fault; dose_mode=2', 'pump_run_cmd=0'),
                 case('Y3', 'R11.1', 'pump_state=Dosing; dose_mode=2; flow_sensor_ok=1->0', 'pump_state=Fault; pump_run_cmd=0'),
                 case('Y5', 'R2.2', 'pump_state=Dosing; dose_mode=2; tank_level=50', 'pump_run_cmd=1')]
        for cur in ({}, written):
            found = case_reach.reach(cases, passages_of(SPEC), passages_of(spec2), old, cur, VOCABULARY, STATE_NAMES)
            self.assertEqual(labels(found), {'Y4': 'expectation_may_change', 'Y3': 'silent_flip'}, cur)
            self.assertEqual(found['unaffected'], ['Y5'])
            by = {a['id']: a for a in found['affected']}
            self.assertEqual([(w['kind'], w['clause'], w['sets']) for w in by['Y4']['why']], [('changed', 'R7.2', True)])
            self.assertEqual([(w['kind'], w['clause'], w['was'], w['now'], w['sets']) for w in by['Y3']['why']], [('flip', 'R7.2', True, True, True)])

    def test_a_case_that_rests_on_a_clause_no_one_can_read_now_is_cannot_tell_not_unaffected(self):
        """R3.1's first "0" becomes "1": two "0"s in the clause, so which number moved cannot be read (change_walk.projected gives nothing), and no one wrote
        R3.1 again. A case where the old R3.1 held, not citing it, is "cannot tell" (D24: fail toward the reader looking again), counted apart from unaffected; a
        case citing it may change; a case R3.1 never reached is unaffected."""
        from ontology_poc_generator import case_reach
        spec2 = SPEC.replace('inlet valve command to 0 and the pump run command to 0', 'inlet valve command to 1 and the pump run command to 0')
        self.assertNotEqual(spec2, SPEC)
        cases = [case('Z1', 'R2.2', 'pump_state=Dosing; dose_mode=2; tank_level=12->8', 'pump_run_cmd=0'),
                 case('Z2', 'R3.1', 'pump_state=Dosing; dose_mode=2; tank_level=12->8', 'inlet_valve_cmd=0'),
                 case('Z3', 'R2.2', 'pump_state=Dosing; dose_mode=2; tank_level=50', 'pump_run_cmd=1')]
        found = case_reach.reach(cases, passages_of(SPEC), passages_of(spec2), items(), {}, VOCABULARY, STATE_NAMES)
        self.assertEqual([u['clause'] for u in found['unread']], ['R3.1'])
        self.assertEqual(labels(found), {'Z2': 'expectation_may_change'})
        self.assertEqual([c['id'] for c in found['cannot_tell']], ['Z1'])
        self.assertEqual(found['unaffected'], ['Z3'])
        self.assertEqual((found['counts']['affected'], found['counts']['cannot_tell'], found['counts']['unaffected'], found['counts']['of']), (1, 1, 1, 3))
        z1 = found['cannot_tell'][0]
        self.assertEqual([(w['kind'], w['clause']) for w in z1['why']], [('unread', 'R3.1')])
        self.assertEqual(z1['says']['en'], "Can't tell: clause R3.1 changed in a way OntoPoc can't read; check by hand")
        self.assertEqual(z1['says']['zh'], '说不准：条款 R3.1 的改动 OntoPoc 读不出来；请人工核对')

    def test_a_renumbered_citation_does_not_hide_a_clause_no_one_can_read(self):
        """Version 2 renumbers R2.3 to R2.4; here R3.1's first "0" also becomes "1", which cannot be read. A case citing R2.3 whose steps reach R3.1 is "cannot
        tell", not "renumber only": the renumber is listed among its reasons, the unread clause decides the label."""
        from ontology_poc_generator import case_reach
        spec2 = SPEC_V2.replace('inlet valve command to 0 and the pump run command to 0', 'inlet valve command to 1 and the pump run command to 0')
        self.assertNotEqual(spec2, SPEC_V2)
        cases = [case('W1', 'R2.3', 'pump_state=Dosing; dose_mode=6; tank_level=12->8', 'pump_state=Maintenance'),
                 case('W2', 'R2.3', 'pump_state=Dosing; dose_mode=6; tank_level=50', 'pump_state=Maintenance')]
        found = case_reach.reach(cases, passages_of(SPEC), passages_of(spec2), items(), current(), VOCABULARY, STATE_NAMES)
        self.assertIn('R3.1', [u['clause'] for u in found['unread']])
        self.assertEqual(labels(found), {'W2': 'renumber_only'})
        self.assertEqual([c['id'] for c in found['cannot_tell']], ['W1'])
        self.assertEqual(sorted((w['kind'], w['clause']) for w in found['cannot_tell'][0]['why']), [('renumbered', 'R2.3'), ('unread', 'R3.1')])
        self.assertIn('R3.1', found['cannot_tell'][0]['says']['en'])

    def test_a_changed_clause_no_item_reads_is_named_with_the_cases_where_its_old_reading_held(self):
        """Without R11.1 written again on version 2, nothing reads its new words: it is listed as unread, with the cases where the old R11.1 held, and a case
        citing it is looked at."""
        found = reach(with_r11_1=False)
        unread = {u['clause']: u['held_in'] for u in found['unread']}
        self.assertEqual(set(unread), {'R11.1'})
        self.assertIn('TC-053', unread['R11.1'])   # a leak: R11.1 held, and the case does not cite it
        self.assertIn('TC-053', [c['id'] for c in found['cannot_tell']])   # so it cannot be told: not unaffected
        self.assertNotIn('TC-053', found['unaffected'])
        by = {a['id']: a for a in found['affected']}
        self.assertEqual(by['TC-097']['label'], 'expectation_may_change')
        self.assertTrue(any(w.get('unread') for w in by['TC-097']['why']))

    def test_the_module_asks_no_model(self):
        from ontology_poc_generator import case_reach
        source = Path(case_reach.__file__).read_text(encoding='utf-8')
        for door in ('ask_model', 'model_gateway', 'agent_harness', 'workspace_llm', 'complete_json'):
            self.assertNotIn(door, source)


# Invented branch-library lending rules: R1.1 flags a loan overdue past a number of days; each later rule reads the one before (R2.1 reads R1.1, R3.1 reads
# R2.1, ... R8.1 reads R7.1), so R8.1 is seven references from R1.1. Version 2 changes R1.1's number only.
LENDING_OUTPUTS = ['overdue_flag', 'reminder_flag', 'borrowing_hold', 'fine_flag', 'branch_notice', 'desk_review', 'committee_notice', 'account_review']
LENDING_VOCABULARY = rule_items.read_vocabulary(
    [{'term': 'overdue_days', 'kind': 'input', 'values': '0..365', 'unit': 'days', 'description': 'Days past the due date'}]
    + [{'term': t, 'kind': 'output', 'values': '0|1', 'unit': '', 'description': t.replace('_', ' ')} for t in LENDING_OUTPUTS])
LENDING_STATES = rule_items.read_states([], LENDING_VOCABULARY)
LENDING_IDS = [f'reqrule:{n + 1:012x}-l' for n in range(len(LENDING_OUTPUTS))]


def lending_spec(days: int) -> str:
    lines = ['# Branch lending rules', '', f'R1.1 When a loan is more than {days} days overdue, the overdue flag shall be 1.']
    for k in range(1, len(LENDING_OUTPUTS)):
        lines += ['', f'R{k + 1}.1 When the conditions of R{k}.1 hold, the {LENDING_OUTPUTS[k].replace("_", " ")} shall be 1.']
    return '\n'.join(lines) + '\n'


def lending_items() -> dict:
    """The rule items on version 1, as case_check.judge reads them."""
    out = {}
    for k, term in enumerate(LENDING_OUTPUTS):
        when = {'all': [{'form': 'threshold', 'term': 'overdue_days', 'op': 'gt', 'value': 14, 'unit': 'days'}]} if k == 0 else \
            {'all': [{'form': 'refers_to', 'item': LENDING_IDS[k - 1], 'said': f'R{k}.1'}]}
        content = rule_items.validate({'kind': 'state', 'when': when, 'then': [{'form': 'set', 'term': term, 'to': '1'}]}, LENDING_VOCABULARY, LENDING_STATES,
                                      targets=set(LENDING_IDS))
        out[LENDING_IDS[k]] = {'content': content, 'clause': f'R{k + 1}.1'}
    return out


class DeepReferenceReachTests(unittest.TestCase):
    """The reference walk follows to the end: a case citing R8.1, seven references from the changed R1.1, may change; the chain is its reason."""

    def test_a_case_seven_references_from_the_changed_clause_may_change(self):
        from ontology_poc_generator import case_reach
        cases = [case('K1', 'R8.1', 'overdue_days=20', 'account_review=1'),   # the chain held here on version 1
                 case('K2', 'R8.1', 'overdue_days=3', 'account_review=0')]    # it never held: nothing it rests on moved
        found = case_reach.reach(cases, passages_of(lending_spec(14)), passages_of(lending_spec(10)), lending_items(), {}, LENDING_VOCABULARY, LENDING_STATES)
        self.assertEqual([(c['kind'], c['old']['label']) for c in found['changes']], [('value', 'R1.1')])
        self.assertEqual(labels(found), {'K1': 'expectation_may_change'})
        self.assertEqual(found['unaffected'], ['K2'])
        reference = next(w for w in found['affected'][0]['why'] if w['kind'] == 'reference')
        self.assertEqual((reference['clause'], reference['via']), ('R8.1', ['R7.1', 'R6.1', 'R5.1', 'R4.1', 'R3.1', 'R2.1', 'R1.1']))


URL = '/api/workspace/case-check/change-reach'


class ChangeReachServiceTests(ChangeWalkCase):
    """Through the service: the rule items confirmed on version 1, the arm-2 case set uploaded as a dataset, version 2 uploaded and confirmed, R11.1 written again
    on it. The reach reads; nothing is written, and every item still went back (D24)."""

    def prepare(self):
        self.start()
        self.confirmed_items()
        self.ok(self.ann.post('/api/workspace/datasets/upload', {'files': [part('arm2-cases.csv', ARM2), part('executed-records.csv', RECORDS_TEXT)]}))
        self.new_version(SPEC_V2, confirm=True)
        self.ok(self.ann.post('/api/workspace/rule-items', {'document': self.doc['id'], 'passage': self.passage(R11_1_V2), 'quote': R11_1_V2, 'suffix': 'a',
                                                             'vocabulary': 'term', 'states': STATES, **r11_1_v2()}))

    def reach(self, who=None, status=200, cases='arm2-cases', **more):
        return self.ok((who or self.bob).get(f'{URL}?document={url_quote(self.doc["id"], safe="")}&cases={cases}', **more), status)

    def test_the_route_finds_the_eighteen(self):
        self.prepare()
        before = self.states()
        found = self.reach()
        self.assertEqual((found['from']['n'], found['to']['n']), (1, 2))
        self.assertEqual({c: labels(found).get(c) for c in STALE}, STALE)
        self.assertLessEqual(set(labels(found)) - set(STALE), set(EXPLAINED))
        self.assertEqual(self.states(), before)   # nothing written
        self.assertEqual({s for c, s in self.states().items() if c not in ('R12.2',)}, {'needs_look'})   # D24: every item citing the document went back all the same
        self.assertIn('D24', self.reach(headers={'Accept-Language': 'en'})['note'])
        self.assertEqual(self.model.calls, 0)

    def test_who_may_see_it(self):
        self.prepare()
        self.assertEqual(access.route_role('GET', URL), 'builder')
        self.reach(who=self.vera, status=403)
        self.reach(status=404, cases='nothing')
        self.ok(self.bob.get(f'{URL}?document=document%3A0000000000000000&cases=arm2-cases'), 404)
        ids = {u['username']: u['id'] for u in self.ok(self.admin.get('/api/users'))['users']}
        self.ok(self.admin.post('/api/workspace/permissions', {'type': 'pump_state_map', 'visible_to': [ids['ann'], ids['bob']]}))
        self.assertEqual(set(self.reach(who=self.carl, status=403)), {'error'})   # a builder a type list leaves off: refused, as the case check


if __name__ == '__main__':
    unittest.main()
