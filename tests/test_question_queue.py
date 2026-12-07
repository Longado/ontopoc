"""The question queue (D30): the judgement calls a document's rule items and an imported case set leave open, as one list, each owned and ruled on by a person.

Why: in the P0.2 rehearsal a direct AI wrote and updated case suites well, but made interpretive choices silently (eval-rehearsal/arm2-v2-adjudication.md,
kept outside the repository: TC-085 picked one reading of R9.1 after the R4.1 it refers to was deleted; TC-206 left R11.1's Fault against R2.4's Maintenance
open). The queue turns each such choice into a question with an owner and a ruling record.

Walked on the invented dosing-pump controller (tests/fixtures/dosing), with the direct AI's v1 case set (independent/direct-ai-cases-v1.csv) checked:
- version 1 raises five conflicts between state rules (R2.2/R3.1 and R2.2/R11.2 on the run command, R2.3/R6.3 and R2.3/R11.1 on the state, R3.1/R3.2 on the
  inlet valve, the last with the cases whose conflict note names it), seven questions from the case check's conflict notes that no pair holds, and a reading
  question for a clause written two ways;
- version 2 raises R9.1's reference to the removed R4.1 (TC-085's question), and R2.4 against the new R11.1, whose tank branch is TC-206's conflict; a ruling made
  on version 1 is open again, saying why, and one whose question version 2 no longer raises is superseded.
- A ruling records who, when, the option and a one-line reason, read back; a two-reading question is ruled through choose, so the picker does not also confirm.
- A viewer sees only questions on items they may see (confirmed ones), never a case check question; ruling is a builder's.

The fixture is invented: it proves the mechanics only. No model is called anywhere."""
import json
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import quote as url_quote

from ontology_poc_generator import access, rule_items
from tests.test_case_check import RECORDS_TEXT
from tests.test_case_reach import ARM2, R11_1_V2, r11_1_v2
from tests.test_rule_items import FIXTURE
from tests.test_change_walk import SPEC_V2, ChangeWalkCase
from tests.test_rule_items import ITEMS_URL, STATES, entry, part
from tests.test_rule_levels import sentence

URL = '/api/workspace/questions-queue'
ARM2_V2 = (FIXTURE / 'independent' / 'direct-ai-cases-v2.csv').read_text(encoding='utf-8')   # the direct AI's own update of its set for version 2
EN = {'Accept-Language': 'en'}
V1_CONFLICTS = [('R2.2', 'R3.1', 'pump_run_cmd'), ('R2.2', 'R11.2', 'pump_run_cmd'), ('R2.3', 'R6.3', 'pump_state'), ('R2.3', 'R11.1', 'pump_state'),
                ('R3.1', 'R3.2', 'inlet_valve_cmd')]
R11_2_V2 = 'In dose mode 1 or 5, the pump run command shall be 0 while flow_sensor_ok is 0'
R2_4 = 'When dose_mode is 6, the controller shall enter Maintenance'


def by_source(listed: dict, source: str) -> list[dict]:
    return [q for q in listed['questions'] if q['source'] == source]


def conflict(listed: dict, a: str, b: str) -> dict:
    return next(q for q in by_source(listed, 'conflict') if q['clauses'] == [a, b])


class QueueCase(ChangeWalkCase):
    def prepare(self, check=True):
        self.start()
        self.confirmed_items()
        if check:
            self.ok(self.ann.post('/api/workspace/datasets/upload', {'files': [part('arm2-cases.csv', ARM2), part('executed-records.csv', RECORDS_TEXT)]}))
            self.ok(self.ann.post('/api/workspace/case-check/run', {'document': self.doc['id'], 'cases': 'arm2-cases', 'records': 'executed-records'}))

    def listed(self, who=None, status=200, **more):
        return self.ok((who or self.bob).get(URL, **more), status)

    def rule(self, q: dict, option: str, reason='read against the spec', who=None, status=200, **more):
        body = {'id': q['id'], 'basis': q['basis'], 'option': option, 'reason': reason, **more}
        return self.ok((who or self.carl).post(URL + '/rule', body), status)

    def version_two(self):
        """Version 2 uploaded and confirmed; R2.4, R11.1 and R11.2 written again on it (R4.1 cannot be: its clause is gone)."""
        self.new_version(SPEC_V2, confirm=True)
        for quote, rule in ((R2_4, {k: entry('R2.3')[k] for k in ('kind', 'when', 'then')}), (R11_1_V2, r11_1_v2()),
                            (R11_2_V2, {**{k: entry('R11.2')[k] for k in ('kind', 'then')},
                                        'when': {'all': [{'form': 'value_set', 'term': 'dose_mode', 'one_of': ['1', '5']}, {'form': 'value', 'term': 'flow_sensor_ok', 'equals': '0'}]}})):
            self.ok(self.ann.post(ITEMS_URL, {'document': self.doc['id'], 'passage': self.passage(quote), 'quote': quote, 'suffix': 'a', 'vocabulary': 'term',
                                              'states': STATES, **rule}))


class VersionOneTests(QueueCase):
    def test_version_one_raises_its_conflicts_and_the_case_checks(self):
        self.prepare()
        listed = self.listed(headers=EN)
        found = [(q['clauses'][0], q['clauses'][1], q['options'][0]['says']['en'].split('=')[0].split(' ')[-1]) for q in by_source(listed, 'conflict')]
        self.assertEqual(sorted(found), sorted(V1_CONFLICTS))
        valve = conflict(listed, 'R3.1', 'R3.2')
        self.assertEqual(valve['cases'], ['TC-026', 'TC-031', 'TC-032', 'TC-033', 'TC-068'])   # the case check's conflict notes on that pair, added to it
        self.assertIn('tank_level < 10 %', valve['statement']['en'])   # the world where both hold
        self.assertTrue(valve['statement']['zh'])
        self.assertEqual([o['key'] for o in valve['options']], ['a', 'b'])
        self.assertIn('R3.1 wins: inlet_valve_cmd=0', valve['options'][0]['says']['en'])
        state = conflict(listed, 'R2.3', 'R11.1')   # R11.1's Fault against R2.3's Maintenance: each branch of R11.1 with dose_mode 6
        self.assertIn('flow_sensor_ok is 0', state['statement']['en'])
        checks = by_source(listed, 'case_check')
        # the conflict notes no pair above holds (an event rule against a state rule, a latch, an undecided item), and 2 events undoing another rule's
        # write: after a stop with the tank below 20 %, R10.1 opens the valve and R6.1 closes it 30 s after the run command fell (TC-058), and the reverse
        # on a second stop (TC-092); whether the refill R10.1 opens ends there is the spec owner's call, not the last writer's
        self.assertEqual(len(checks), 9)
        undone = sorted((q['cases'], q['clauses']) for q in checks if 'undoing it' in q['statement']['en'])
        self.assertEqual(undone, [(['TC-058'], ['R10.1', 'R6.1']), (['TC-092'], ['R6.1', 'R10.1'])])
        self.assertEqual({q['check'] for q in checks}, {'conflict_note'})
        reset = next(q for q in checks if q['cases'] == ['TC-084'])
        self.assertEqual(reset['clauses'], ['R8.2', 'R11.1'])
        self.assertEqual((by_source(listed, 'reading'), by_source(listed, 'reference')), ([], []))
        for q in listed['questions']:
            self.assertEqual((q['owner'], q['status'], q['owner_named']), ('Bob', 'open', False))   # bob confirmed the document
            self.assertTrue(q['id'].startswith('q:') and q['statement']['en'] and q['statement']['zh'] and q['basis'])
        self.assertEqual(listed['counts'], {'open': 15, 'ruled': 0, 'superseded': 0, 'of': 15, 'by_source': {'reading': 0, 'reference': 0, 'conflict': 5, 'case_check': 9, 'no_form': 1}})
        self.assertEqual(self.listed(headers=EN), listed)   # the same twice: ids are stable
        self.assertEqual(self.model.calls, 0)

    def test_a_ruling_records_who_when_the_option_and_why_and_reads_back(self):
        self.prepare(check=False)
        q = conflict(self.listed(), 'R3.1', 'R3.2')
        ruled = self.rule(q, 'a', reason='R3.1 protects the pump: below 10 % the valve stays shut')
        self.assertEqual((ruled['status'], ruled['ruling']['by'], ruled['ruling']['option'], ruled['ruling']['reason'], ruled['ruling']['via']),
                         ('ruled', 'Carl', 'a', 'R3.1 protects the pump: below 10 % the valve stays shut', 'queue'))
        self.assertTrue(ruled['ruling']['at'])
        self.assertEqual(conflict(self.listed(), 'R3.1', 'R3.2'), ruled)   # read back as written
        listed = self.listed()
        self.assertEqual(listed['questions'][-1]['id'], q['id'])   # open first: a ruled one goes after them
        self.assertEqual((listed['counts']['open'], listed['counts']['ruled']), (5, 1))   # R12.2 fits no form: a question too

    def test_a_ruling_is_refused_on_a_stale_basis_a_bad_option_or_no_reason(self):
        self.prepare(check=False)
        q = conflict(self.listed(), 'R3.1', 'R3.2')
        self.rule({**q, 'basis': 'x'}, 'a', status=409)
        self.rule(q, 'c', status=400)
        for reason in ('', '   ', 'two\nlines', 'x' * 201, None):
            self.rule(q, 'a', reason=reason, status=400)
        self.rule({**q, 'id': 'q:000000000000'}, 'a', status=404)
        self.rule(q, 'a', status=400, colour='red')
        self.rule(q, 'a', who=self.vera, status=403)
        self.assertEqual(access.route_role('POST', URL + '/rule'), 'builder')
        self.assertEqual(access.route_role('GET', URL), 'viewer')
        self.assertEqual(conflict(self.listed(), 'R3.1', 'R3.2')['status'], 'open')   # nothing was kept

    def test_a_builder_names_another_owner(self):
        self.prepare(check=False)
        q = conflict(self.listed(), 'R3.1', 'R3.2')
        self.ok(self.bob.post(URL + '/rule', {'id': q['id'], 'owner': 'Nobody'}), 400)
        named = self.ok(self.bob.post(URL + '/rule', {'id': q['id'], 'owner': 'Carl'}))
        self.assertEqual((named['owner'], named['owner_named'], named['status']), ('Carl', True, 'open'))

    def test_a_ruling_goes_stale_when_an_item_it_rests_on_changes(self):
        self.prepare(check=False)
        q = conflict(self.listed(), 'R3.1', 'R3.2')
        self.rule(q, 'a')
        self.propose('R3.2', when={'all': [{'form': 'threshold', 'term': 'tank_level', 'op': 'lt', 'value': 12, 'unit': '%'}]})
        again = conflict(self.listed(headers=EN), 'R3.1', 'R3.2')
        self.assertEqual((again['id'], again['status'], again['ruling']), (q['id'], 'open', None))
        self.assertIn('R3.2 has changed', again['reopened']['en'])
        self.assertTrue(again['reopened']['zh'])


class UndoQuestionTests(QueueCase):
    def test_an_event_undoing_another_rules_write_is_a_question_naming_both(self):
        """R9.2 reopening the valve R5.1's leak shut: the case check's conflict note names both rules, and the queue asks which holds there (never settled
        by who wrote last). An invented case on the invented fixture: mechanics only."""
        self.prepare(check=False)
        cases = ('id,purpose,requirements,version,steps,expected\n'
                 'U1,the valve after a leak and a pressure release,R9.2 R5.1,1,pump_state=Priming; line_pressure=8.5 for 3 s; leak_sensor=0->1; line_pressure=6,inlet_valve_cmd=1\n')
        self.ok(self.ann.post('/api/workspace/datasets/upload', {'files': [part('undo-cases.csv', cases), part('executed-records.csv', RECORDS_TEXT)]}))
        self.ok(self.ann.post('/api/workspace/case-check/run', {'document': self.doc['id'], 'cases': 'undo-cases', 'records': 'executed-records'}))
        listed = self.listed(headers=EN)
        undo = [q for q in by_source(listed, 'case_check') if q['cases'] == ['U1'] and 'undoing it' in q['statement']['en']]
        self.assertEqual(len(undo), 1, [q['statement']['en'] for q in by_source(listed, 'case_check')])
        self.assertEqual((undo[0]['clauses'], undo[0]['check']), (['R5.1', 'R9.2'], 'conflict_note'))
        self.assertIn('R5.1 gives inlet_valve_cmd=0; then R9.2 sets inlet_valve_cmd=1, undoing it', undo[0]['statement']['en'])
        self.assertTrue(undo[0]['statement']['zh'])
        self.assertEqual([o['says']['en'] for o in undo[0]['options']], ['R5.1: inlet_valve_cmd=0', 'R9.2: inlet_valve_cmd=1'])


class ReadingTests(QueueCase):
    def test_a_two_reading_question_is_ruled_through_choose_and_the_picker_does_not_confirm(self):
        self.prepare(check=False)
        s = sentence('R10.1')
        made = self.ok(self.ann.post(ITEMS_URL, {'document': self.doc['id'], 'passage': self.passage(s['quote']), 'quote': s['quote'], 'suffix': 'r', 'vocabulary': 'term',
                                                 'states': STATES, 'readings': s['readings']}))
        q = by_source(self.listed(headers=EN), 'reading')[0]
        self.assertEqual((q['items'], q['clauses'], [o['key'] for o in q['options']]), ([made['id']], ['R10.1'], ['0', '1']))
        self.assertIn('R10.1 is written 2 ways', q['statement']['en'])
        ruled = self.rule(q, '1', who=self.bob, reason='the valve opens only below 20 %')
        self.assertEqual((ruled['status'], ruled['ruling']['by'], ruled['ruling']['option'], ruled['ruling']['via']), ('ruled', 'Bob', '1', 'queue'))
        item = self.read(made['id'])
        self.assertEqual((item['chosen'], item['proposed_by'], item['state']), (1, 'Bob', 'checked'))   # picked through choose: bob put it forward; not confirmed
        self.confirm(made['id'], who=self.bob, status=403)   # D22.5: who picked it does not also confirm it
        self.confirm(made['id'], who=self.carl)
        self.assertEqual(by_source(self.listed(), 'reading')[0]['status'], 'ruled')

    def test_a_reading_picked_through_choose_itself_reads_as_ruled_there(self):
        self.prepare(check=False)
        s = sentence('R7.2')
        made = self.ok(self.ann.post(ITEMS_URL, {'document': self.doc['id'], 'passage': self.passage(s['quote']), 'quote': s['quote'], 'suffix': 'r', 'vocabulary': 'term',
                                                 'states': STATES, 'readings': s['readings']}))
        self.ok(self.bob.post(ITEMS_URL + '/choose', {'id': made['id'], 'version': made['version'], 'reading': 0}))
        q = by_source(self.listed(), 'reading')[0]
        self.assertEqual((q['status'], q['ruling']['by'], q['ruling']['via'], q['ruling']['reason']), ('ruled', 'Bob', 'choose', None))


    def test_a_two_reading_clause_whose_readings_disagree_with_the_stored_item_says_so(self):
        """R1.3's two written readings both say "during Priming"; the stored item (as #150 corrects it) does not. Whether Priming is implied is the call."""
        self.prepare(check=False)
        body = self.payload(entry('R1.3'))
        body.pop('start', None)   # #150 drops it from the fixture itself
        stored = self.ok(self.ann.post(ITEMS_URL, body))
        s = sentence('R1.3')
        self.assertTrue(all(r.get('start') == 'Priming' for r in s['readings']))
        made = self.ok(self.ann.post(ITEMS_URL, {'document': self.doc['id'], 'passage': self.passage(s['quote']), 'quote': s['quote'], 'suffix': 'r', 'vocabulary': 'term',
                                                 'states': STATES, 'readings': s['readings']}))
        q = by_source(self.listed(headers=EN), 'reading')[0]
        self.assertEqual((q['items'], q['differs']), ([made['id'], stored['id']], [stored['id']]))
        self.assertIn(f'{stored["id"]}, on the same clause, reads it a way none of these does', q['statement']['en'])
        self.assertTrue(q['statement']['zh'])


    def test_a_reading_already_ruled_is_not_ruled_again(self):
        """Once a reading is picked (and here confirmed by another), ruling it again, even the same way, is refused: the record would name someone other than the
        picker, the confirmer among them."""
        self.prepare(check=False)
        s = sentence('R10.1')
        made = self.ok(self.ann.post(ITEMS_URL, {'document': self.doc['id'], 'passage': self.passage(s['quote']), 'quote': s['quote'], 'suffix': 'r', 'vocabulary': 'term',
                                                 'states': STATES, 'readings': s['readings']}))
        self.rule(by_source(self.listed(), 'reading')[0], '1', who=self.bob)
        self.confirm(made['id'], who=self.carl)
        q = by_source(self.listed(), 'reading')[0]
        self.rule(q, '1', who=self.carl, reason='agree', status=409)
        q = by_source(self.listed(), 'reading')[0]
        self.assertEqual((q['status'], q['ruling']['by']), ('ruled', 'Bob'))


class VersionTwoTests(QueueCase):
    def test_version_two_raises_the_r9_1_reference_and_r11_1_against_r2_4(self):
        self.prepare()
        self.version_two()
        listed = self.listed(headers=EN)
        reference = by_source(listed, 'reference')
        self.assertEqual([q['clauses'] for q in reference], [['R9.1', 'R4.1']])   # TC-085's question: R9.1 reads R4.1, which version 2 no longer has
        r = reference[0]
        self.assertIn('R9.1 refers to R4.1, which version 2 no longer has', r['statement']['en'])
        self.assertEqual([o['key'] for o in r['options']], ['void', 'keep_old'])
        self.assertIn('line_pressure > 8 bar', r['options'][1]['says']['en'])
        self.assertEqual(r['cases'], [])   # the check ran on version 1: its cases are not this version's (see the rerun test)
        self.ok(self.ann.post('/api/workspace/case-check/run', {'document': self.doc['id'], 'cases': 'arm2-cases', 'records': 'executed-records'}))
        r = by_source(self.listed(headers=EN), 'reference')[0]
        self.assertEqual(r['cases'], ['TC-085', 'TC-086', 'TC-087', 'TC-088'])   # run on version 2: the cases citing R9.1, or R9.2, which reads it
        pairs = sorted(tuple(q['clauses']) for q in by_source(listed, 'conflict'))
        self.assertEqual(pairs, sorted([('R2.2', 'R3.1'), ('R2.4', 'R6.3'), ('R2.4', 'R11.1'), ('R3.1', 'R3.2')]))   # R11.2 left mode 3: no run-command pair with R2.2
        listed = self.listed(headers=EN)
        tank = conflict(listed, 'R2.4', 'R11.1')
        self.assertIn('tank_level < 5 %', tank['statement']['en'])   # TC-206's conflict: below 5 % in Maintenance
        self.assertEqual(self.model.calls, 0)

    def test_the_direct_ais_own_version_two_set_puts_tc_206_on_r2_4_against_r11_1(self):
        """The set the direct AI updated for version 2, checked on version 2: TC-206 (tank below 5 % in Maintenance) is on the R2.4/R11.1 question, and TC-085
        on R9.1's reference to the removed R4.1."""
        self.prepare(check=False)
        self.version_two()
        self.ok(self.ann.post('/api/workspace/datasets/upload', {'files': [part('arm2-cases-v2.csv', ARM2_V2), part('executed-records.csv', RECORDS_TEXT)]}))
        self.ok(self.ann.post('/api/workspace/case-check/run', {'document': self.doc['id'], 'cases': 'arm2-cases-v2', 'records': 'executed-records'}))
        listed = self.listed(headers=EN)
        self.assertIn('TC-206', conflict(listed, 'R2.4', 'R11.1')['cases'])
        self.assertIn('TC-085', by_source(listed, 'reference')[0]['cases'])

    def test_a_case_check_run_on_an_older_version_raises_no_question_and_says_to_run_it_again(self):
        """Questions come from the current version only: a run on version 1 raises none on version 2 (none counted as open); the listing says the check ran on
        version 1 and is to be run again. A run on version 2 raises its questions again."""
        self.prepare()
        self.assertEqual((self.listed()['counts']['by_source']['case_check'], self.listed()['reruns']), (9, []))   # 2 of them undo notes (VersionOneTests)
        self.version_two()
        listed = self.listed(headers=EN)
        self.assertEqual((by_source(listed, 'case_check'), listed['counts']['by_source']['case_check']), ([], 0))
        self.assertEqual([(r['document'], r['run_version'], r['current_version']) for r in listed['reruns']], [(self.doc['id'], 1, 2)])
        self.assertIn('The case check ran on version 1; run it again on version 2 to see its questions', listed['reruns'][0]['says']['en'])
        self.assertTrue(listed['reruns'][0]['says']['zh'])
        self.assertEqual(self.listed(who=self.vera)['reruns'], [])   # the case check is a builder's: a viewer is not told about it
        self.ok(self.ann.post('/api/workspace/case-check/run', {'document': self.doc['id'], 'cases': 'arm2-cases', 'records': 'executed-records'}))
        again = self.listed()
        self.assertEqual(again['reruns'], [])
        self.assertGreater(again['counts']['by_source']['case_check'], 0)

    def test_a_ruling_on_version_one_is_open_again_on_version_two_or_superseded(self):
        self.prepare(check=False)
        listed = self.listed()
        self.rule(conflict(listed, 'R3.1', 'R3.2'), 'a')
        gone = conflict(listed, 'R2.2', 'R11.2')
        self.rule(gone, 'b', reason='R11.2 protects the pump without flow')
        self.version_two()
        listed = self.listed(headers=EN)
        valve = conflict(listed, 'R3.1', 'R3.2')
        self.assertEqual((valve['status'], valve['ruling']), ('open', None))
        self.assertIn('the document has a new version (version 1 to 2)', valve['reopened']['en'])
        old = next(q for q in listed['questions'] if q['id'] == gone['id'])
        self.assertEqual((old['status'], old['ruling']['option'], old['ruling']['by']), ('superseded', 'b', 'Carl'))
        self.assertEqual(listed['questions'][-1]['status'], 'superseded')
        self.rule(old, 'a', status=409)


class WhoSeesTests(QueueCase):
    def test_a_viewer_sees_only_questions_on_items_they_may_see_and_no_case_check(self):
        self.prepare()
        s = sentence('R10.1')
        self.ok(self.ann.post(ITEMS_URL, {'document': self.doc['id'], 'passage': self.passage(s['quote']), 'quote': s['quote'], 'suffix': 'r', 'vocabulary': 'term',
                                          'states': STATES, 'readings': s['readings']}))
        mine = self.listed()
        seen = self.listed(who=self.vera)
        self.assertEqual({q['source'] for q in seen['questions']}, {'conflict'})   # the reading waits (a viewer reads confirmed items only); the case check is a builder's
        self.assertEqual([q['id'] for q in seen['questions']], [q['id'] for q in by_source(mine, 'conflict')])
        self.rule(seen['questions'][0], 'a', who=self.vera, status=403)

    def test_a_question_naming_an_item_the_reader_cannot_see_is_not_shown(self):
        self.prepare(check=False)
        hidden = self.ids['R3.2']
        real = rule_items.visible
        with mock.patch.object(rule_items, 'visible', side_effect=lambda conn, row, user, seen=frozenset(): row is not None and row['element_id'] != hidden and real(conn, row, user, seen)):
            listed = self.listed()
        self.assertFalse(any(hidden in q['items'] for q in listed['questions']))
        self.assertNotIn('R3.2', json.dumps(listed))

    def test_a_question_on_a_document_the_reader_may_not_read_is_refused(self):
        self.prepare(check=False)
        self.ok(self.bob.get(f'{URL}?document=document%3A0000000000000000'), 404)
        self.assertEqual(len(self.ok(self.bob.get(f'{URL}?document={url_quote(self.doc["id"], safe="")}'))['questions']), 6)   # five conflicts and R12.2, which fits no form


class OwnerTests(QueueCase):
    def test_an_owner_who_can_no_longer_rule_is_no_owner(self):
        """The owner is someone who can rule: an active builder or admin. The document's confirmer demoted or disabled leaves the question with no owner, shown
        as such, listed for every builder; a named owner disabled gives it back to the confirmer, while they can rule."""
        self.prepare(check=False)
        users = {u['username']: u for u in self.ok(self.admin.get('/api/users'))['users']}
        q = conflict(self.listed(who=self.carl), 'R3.1', 'R3.2')
        self.assertEqual(q['owner'], 'Bob')
        self.ok(self.admin.post('/api/users/update', {'id': users['bob']['id'], 'role': 'viewer'}))
        listed = self.listed(who=self.carl)
        self.assertEqual({x['owner'] for x in listed['questions']}, {None})
        self.ok(self.admin.post('/api/users/update', {'id': users['bob']['id'], 'role': 'builder'}))
        self.ok(self.carl.post(URL + '/rule', {'id': q['id'], 'owner': 'Ann'}))
        self.assertEqual(conflict(self.listed(who=self.carl), 'R3.1', 'R3.2')['owner'], 'Ann')
        self.ok(self.admin.post('/api/users/disable', {'id': users['ann']['id'], 'disabled': True}))
        named = conflict(self.listed(who=self.carl), 'R3.1', 'R3.2')
        self.assertEqual((named['owner'], named['owner_named']), ('Bob', False))   # the named owner cannot rule: back to the confirmer, who can again
        self.ok(self.admin.post('/api/users/disable', {'id': users['bob']['id'], 'disabled': True}))
        self.assertEqual({x['owner'] for x in self.listed(who=self.carl)['questions']}, {None})

    def test_a_document_with_no_confirmer_who_can_rule_has_no_owner(self):
        """The fixture's document is always confirmed (by bob; start(basis=False) leaves only the vocabulary unconfirmed); when its confirmer cannot rule (here
        no one can: _rulers is empty), there is no owner."""
        from ontology_poc_generator import question_queue
        self.prepare(check=False)
        with mock.patch.object(question_queue, '_rulers', return_value=set()):
            self.assertEqual({x['owner'] for x in self.listed()['questions']}, {None})


class SupersededTests(QueueCase):
    def test_a_superseded_question_shows_a_viewer_no_case_ids(self):
        """A superseded question is rebuilt from what the ruler saw; a reader who may not see the case check sees none of its cases (D-2)."""
        self.prepare()
        q = conflict(self.listed(), 'R3.1', 'R3.2')
        self.assertEqual(q['cases'], ['TC-026', 'TC-031', 'TC-032', 'TC-033', 'TC-068'])
        self.rule(q, 'a')
        self.propose('R3.2', when={'all': [{'form': 'threshold', 'term': 'tank_level', 'op': 'gt', 'value': 90, 'unit': '%'}]})
        self.confirm('R3.2', who=self.carl)
        mine = next(x for x in self.listed()['questions'] if x['id'] == q['id'])
        self.assertEqual((mine['status'], mine['cases']), ('superseded', ['TC-026', 'TC-031', 'TC-032', 'TC-033', 'TC-068']))
        seen = self.listed(who=self.vera)
        theirs = next(x for x in seen['questions'] if x['id'] == q['id'])
        self.assertEqual((theirs['status'], theirs['cases']), ('superseded', []))
        self.assertNotIn('TC-', json.dumps(seen))


class ModuleTests(unittest.TestCase):
    def test_the_module_asks_no_model_and_is_not_the_needed_list(self):
        from ontology_poc_generator import question_queue
        source = Path(question_queue.__file__).read_text(encoding='utf-8')
        for door in ('ask_model', 'model_gateway', 'agent_harness', 'workspace_llm', 'complete_json', 'needed_questions'):
            self.assertNotIn(f'import {door}', source)
            self.assertNotIn(f'{door}.', source)


if __name__ == '__main__':
    unittest.main()
