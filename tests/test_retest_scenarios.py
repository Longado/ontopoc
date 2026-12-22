"""Which test cases to rerun after a requirement document changes: acceptance scenarios for case reach (case_reach, D30), run through the service.

An invented clear-well plant controller. A shared definition holds one number (water counts as disinfected after at least 30 min of chlorine contact); rules
refer to it, rules refer to those, and one unrelated rule (the filter alarm above 4 NTU of turbidity) has its own number that never changes. Each scenario
builds the workspace through the HTTP API (a vocabulary type, the document confirmed, the rule items proposed and confirmed, a case set uploaded as a
dataset with one case per rule on its boundary, each citing its rule's clause), uploads and confirms a new version that changes only the shared number (30
to 40 min; scenario renumber_only gives one clause a new number instead), and asks GET /api/workspace/case-check/change-reach for the changed document
(with for=<the rules document> when the definition is in its own document: the cross-document reach of ops/briefs/retest-card.md, section 2.3).

The expected outcome of every case is written below from first principles, before anything was run: which cases' expectations really change when the number
changes, which do not. Every boundary case puts the contact time at 30 min, held on version 1 (at least 30) and not on version 2 (at least 40), so every
case resting on the definition, however it rests on it, expects something else now. The filter case never sets the contact time: nothing it rests on moved.
Labels are case reach's own (case_reach.LABELS), plus "unaffected" and "cannot_tell" for its two other lists. The asserts are exact: no rerun missing, no
unrelated case included.

The copied-value labels follow the retest card (section 3, its note for these sets), which came after the first expectations and changed them: in one
document, a case citing the copy whose steps cross the old-to-new window is a silent flip (the definition's own item holds on one version only) with a
may_copy reason naming the copy; with the definition in another document it is labelled may_copy, a label case reach does not have yet.

No model is called anywhere (the service runs on a gateway that fails on any call)."""

# (case, label, why) per scenario. TC-DEF cites the definition, TC-L<n> the rule n links down the chain from it, TC-UNREL the filter rule.
EXPECTED = {
    'links_complete': [
        ('TC-DEF', 'expectation_may_change', 'cites the definition, whose number moved: 30 min held on version 1 and does not on version 2'),
        ('TC-L1', 'expectation_may_change', 'cites a rule that refers to the definition: the outlet opened at 30 min and does not now'),
        ('TC-L2', 'expectation_may_change', 'cites a rule that refers to that rule: what it rests on two links down moved'),
        ('TC-UNREL', 'unaffected', 'the filter rule has its own number, unchanged, and the case never sets the contact time'),
    ],
    'copied_value': [
        ('TC-DEF', 'expectation_may_change', 'cites the definition, whose number moved'),
        ('TC-L1', 'expectation_may_change', 'cites a rule that refers to the definition'),
        ('TC-L2', 'silent_flip', 'cites a rule that restates the old 30 min on the same term and unit instead of referring: it may copy the old value (a may_copy '
                                 'reason), and its steps at 30 min make the definition hold on version 1 only; a person says whether it should have followed'),
        ('TC-UNREL', 'unaffected', 'own number, unchanged; never sets the contact time'),
    ],
    'renumber_only': [
        ('TC-DEF', 'renumber_only', 'the definition got a new number with the same words: only the citation is stale'),
        ('TC-L1', 'unaffected', 'cites an unchanged clause; the item it refers to kept its words and its number 30'),
        ('TC-L2', 'unaffected', 'cites an unchanged clause; nothing it rests on changed in meaning'),
        ('TC-UNREL', 'unaffected', 'cites an unchanged clause'),
    ],
    'six_level_chain': [
        ('TC-DEF', 'expectation_may_change', 'cites the definition, whose number moved'),
        *[(f'TC-L{n}', 'expectation_may_change', f'cites the rule {n} reference{"s" if n > 1 else ""} down from the definition: it rests on the moved number')
          for n in range(1, 7)],
        ('TC-UNREL', 'unaffected', 'own number, unchanged; never sets the contact time'),
    ],
    'separate_links_complete': [
        ('TC-DEF', 'expectation_may_change', 'cites the definition (in its own document), whose number moved'),
        ('TC-L1', 'expectation_may_change', 'cites a rule (rules document) that refers to the definition (definitions document): the reference crosses documents'),
        ('TC-L2', 'expectation_may_change', 'cites a rule that refers to that rule'),
        ('TC-UNREL', 'unaffected', 'own number, unchanged; never sets the contact time'),
    ],
    'separate_copied_value': [
        ('TC-DEF', 'expectation_may_change', 'cites the definition, whose number moved'),
        ('TC-L1', 'expectation_may_change', 'cites a rule that refers to the definition across documents'),
        ('TC-L2', 'may_copy', 'cites a rule in the other document that restates the old 30 min instead of referring: it may copy the old value'),
        ('TC-UNREL', 'unaffected', 'own number, unchanged; never sets the contact time'),
    ],
    'separate_six_level_chain': [
        ('TC-DEF', 'expectation_may_change', 'cites the definition, whose number moved'),
        *[(f'TC-L{n}', 'expectation_may_change', f'cites the rule {n} reference{"s" if n > 1 else ""} down from the definition, across documents')
          for n in range(1, 7)],
        ('TC-UNREL', 'unaffected', 'own number, unchanged; never sets the contact time'),
    ],
    'cycle': [
        ('TC-DEF', 'expectation_may_change', 'cites the definition, whose number moved'),
        ('TC-L1', 'expectation_may_change', 'cites a rule that holds when the definition holds or when the cycle partner holds: on version 2 at 30 min only the '
                                            'cycle could hold it, which nothing starts'),
        ('TC-L2', 'expectation_may_change', 'cites the cycle partner, which reads the first rule: it rests on the definition through the cycle'),
        ('TC-UNREL', 'unaffected', 'own number, unchanged; never sets the contact time'),
    ],
    'diamond': [
        ('TC-DEF', 'expectation_may_change', 'cites the definition, whose number moved'),
        ('TC-L1', 'expectation_may_change', 'cites one of the two rules that refer to the definition'),
        ('TC-L1B', 'expectation_may_change', 'cites the other rule that refers to the definition'),
        ('TC-L2', 'expectation_may_change', 'cites the rule that reads both: two paths to the moved number, listed once'),
        ('TC-UNREL', 'unaffected', 'own number, unchanged; never sets the contact time'),
    ],
    # Variants where a silent flip cannot stand in: the gap cases' steps leave the contact time unsaid (only the turbidity, at 2 NTU, is given), so no item
    # resting on the definition is decided on either version, and only the reference walk or the copy check can flag the case. The definition's case and
    # the filter case keep their steps.
    'copied_value_unsaid': [
        ('TC-DEF', 'expectation_may_change', 'cites the definition, whose number moved (its steps still cross the window)'),
        ('TC-L1', 'expectation_may_change', 'cites a rule that refers to the definition (its steps still cross the window)'),
        ('TC-L2', 'may_copy', 'cites the copy, contact time unsaid: no flip can show it, only the copy check (which takes no step filter, retest card 2.3)'),
        ('TC-UNREL', 'unaffected', 'own number, unchanged; never sets the contact time'),
    ],
    'six_level_chain_unsaid': [
        ('TC-DEF', 'expectation_may_change', 'cites the definition, whose number moved'),
        *[(f'TC-L{n}', 'expectation_may_change', f'cites the rule {n} references down; its steps cross the window') for n in range(1, 5)],
        ('TC-L5', 'expectation_may_change', 'five references down, contact time unsaid: its expectation rests on the moved number all the same, which a '
                                            'dependency sheet would list; only the reference walk can say so'),
        ('TC-L6', 'expectation_may_change', 'six references down, contact time unsaid: only a reference walk that follows all six levels can say so'),
        ('TC-UNREL', 'unaffected', 'own number, unchanged; never sets the contact time'),
    ],
    'separate_links_complete_unsaid': [
        ('TC-DEF', 'expectation_may_change', 'cites the definition, whose number moved'),
        ('TC-L1', 'expectation_may_change', 'refers across documents, contact time unsaid: only the cross-document reference can flag it'),
        ('TC-L2', 'expectation_may_change', 'two references down across documents, contact time unsaid'),
        ('TC-UNREL', 'unaffected', 'own number, unchanged; never sets the contact time'),
    ],
    'separate_copied_value_unsaid': [
        ('TC-DEF', 'expectation_may_change', 'cites the definition, whose number moved'),
        ('TC-L1', 'expectation_may_change', 'refers across documents, contact time unsaid'),
        ('TC-L2', 'may_copy', 'the copy in the other document, contact time unsaid: only the copy check can flag it'),
        ('TC-UNREL', 'unaffected', 'own number, unchanged; never sets the contact time'),
    ],
    'separate_six_level_chain_unsaid': [
        ('TC-DEF', 'expectation_may_change', 'cites the definition, whose number moved'),
        *[(f'TC-L{n}', 'expectation_may_change', f'{n} reference{"s" if n > 1 else ""} down across documents, contact time unsaid') for n in range(1, 7)],
        ('TC-UNREL', 'unaffected', 'own number, unchanged; never sets the contact time'),
    ],
    # The control: TC-L2's steps put the contact time at 50 min, clearly above both 30 and 40, so the definition holds on both versions and the case's own
    # expectation (the clear-well pump starts) is the same on both. The precise reading is "unchanged"; case reach is expected to list it all the same,
    # with the reference as its one reason (no flip): a reference is a pointer for a person, and the walk does not read the referring item again on the new
    # side ("what it held on may be gone"). Listing it costs one look; dropping it would rest on a reading of the new side the reach does not make.
    'outside_window': [
        ('TC-DEF', 'expectation_may_change', 'cites the definition, whose number moved'),
        ('TC-L1', 'expectation_may_change', 'cites a rule that refers to the definition; steps at 30 min'),
        ('TC-L2', 'expectation_may_change', 'the control at 50 min: listed by its reference alone, no flip'),
        ('TC-UNREL', 'unaffected', 'own number, unchanged; never sets the contact time'),
    ],
}

import csv
import io
import json
import sqlite3
import unittest
from urllib.parse import quote as url_quote

from ontology_poc_generator import rule_items
from tests.test_rule_items import ITEMS_URL, NoModel, confirm_type, filled, part, passage_of
from tests.test_two_person import SigningTestCase

REACH_URL = '/api/workspace/case-check/change-reach'
VOCABULARY_CSV = '''term,kind,values,unit,description
contact_time,input,0..120,min,Chlorine contact time of the water in the clear well
turbidity,input,0..10,NTU,Turbidity after the filters
disinfected,output,0|1,,The water counts as disinfected
outlet_valve_cmd,output,0|1,,Outlet valve command
clearwell_pump_cmd,output,0|1,,Clear-well pump command
tower_inlet_cmd,output,0|1,,Tower inlet command
supply_lamp,output,0|1,,Supply lamp
booster_pump_cmd,output,0|1,,Booster pump command
release_record,output,0|1,,Release record written
filter_alarm,output,0|1,,Filter alarm
'''
INTRO = 'This document is invented for tests. Every clause is its own paragraph and starts with its number.'
OLD, NEW = 'at least 30 min', 'at least 40 min'


def _set(term):
    return [{'form': 'set', 'term': term, 'to': '1'}]


def _refers(*cases, how='all'):
    return {how: [{'form': 'refers_to', 'item': f'@{c}', 'said': c} for c in cases]}


CONTACT_30 = {'all': [{'form': 'threshold', 'term': 'contact_time', 'op': 'ge', 'value': 30, 'unit': 'min'}]}
# (case, sentence, the item: when, the output it sets): the rules a scenario draws from
DEFINITION = ('TC-DEF', f'Water counts as disinfected when its chlorine contact time is {OLD}', CONTACT_30, 'disinfected')
UNRELATED = ('TC-UNREL', 'When the turbidity is above 4 NTU, the controller shall set the filter alarm to 1',
             {'all': [{'form': 'threshold', 'term': 'turbidity', 'op': 'gt', 'value': 4, 'unit': 'NTU'}]}, 'filter_alarm')
CHAIN = [('When the water counts as disinfected, the controller shall open the outlet valve', 'outlet_valve_cmd'),
         ('When the outlet valve may open, the controller shall start the clear-well pump', 'clearwell_pump_cmd'),
         ('When the clear-well pump may start, the controller shall open the tower inlet', 'tower_inlet_cmd'),
         ('When the tower inlet may open, the controller shall light the supply lamp', 'supply_lamp'),
         ('When the supply lamp may light, the controller shall start the booster pump', 'booster_pump_cmd'),
         ('When the booster pump may start, the controller shall write a release record', 'release_record')]


def chain(n: int) -> list[tuple]:
    """TC-L1 refers to the definition, TC-L<k> to TC-L<k-1>."""
    return [(f'TC-L{k}', CHAIN[k - 1][0], _refers('TC-DEF' if k == 1 else f'TC-L{k - 1}'), CHAIN[k - 1][1]) for k in range(1, n + 1)]


COPIED = ('TC-L2', f'When the chlorine contact time is {OLD}, the controller shall start the clear-well pump', CONTACT_30, 'clearwell_pump_cmd')
CYCLE = [('TC-L1', 'When the water counts as disinfected or the clear-well pump may start, the controller shall open the outlet valve',
          _refers('TC-DEF'), 'outlet_valve_cmd'),
         ('TC-L2', CHAIN[1][0], _refers('TC-L1'), 'clearwell_pump_cmd')]
CYCLE_CLOSED = ('TC-L1', _refers('TC-DEF', 'TC-L2', how='any'))   # TC-L1 proposed again once TC-L2 exists: the cycle TC-L1 -> TC-L2 -> TC-L1
DIAMOND = [chain(1)[0],
           ('TC-L1B', 'When the water counts as disinfected, the controller shall start the clear-well pump', _refers('TC-DEF'), 'clearwell_pump_cmd'),
           ('TC-L2', 'When the outlet valve may open and the clear-well pump may start, the controller shall light the supply lamp',
            _refers('TC-L1', 'TC-L1B'), 'supply_lamp')]
# name: (the rules between the definition and the unrelated rule, the definition in its own document, renumber instead of the value change, close a cycle)
SCENARIOS = {
    'links_complete': (chain(2), False, False, False),
    'copied_value': ([chain(1)[0], COPIED], False, False, False),
    'renumber_only': (chain(2), False, True, False),
    'six_level_chain': (chain(6), False, False, False),
    'separate_links_complete': (chain(2), True, False, False),
    'separate_copied_value': ([chain(1)[0], COPIED], True, False, False),
    'separate_six_level_chain': (chain(6), True, False, False),
    'cycle': (CYCLE, False, False, True),
    'diamond': (DIAMOND, False, False, False),
}
UNSAID = 'turbidity=2'   # the contact time left unsaid: nothing resting on the definition is decided on either version
SCENARIOS.update({f'{name}_unsaid': SCENARIOS[name] for name in ('copied_value', 'six_level_chain', 'separate_links_complete', 'separate_copied_value',
                                                                 'separate_six_level_chain')})
SCENARIOS['outside_window'] = SCENARIOS['links_complete']
# {scenario: {case: its steps}} where they are not the boundary's (contact_time=30)
STEPS = {'copied_value_unsaid': {'TC-L2': UNSAID},
         'six_level_chain_unsaid': {'TC-L5': UNSAID, 'TC-L6': UNSAID},
         'separate_links_complete_unsaid': {f'TC-L{n}': UNSAID for n in (1, 2)},
         'separate_copied_value_unsaid': {f'TC-L{n}': UNSAID for n in (1, 2)},
         'separate_six_level_chain_unsaid': {f'TC-L{n}': UNSAID for n in range(1, 7)},
         'outside_window': {'TC-L2': 'contact_time=50'}}
ONLY_REASONS = {'outside_window': {'TC-L2': ['reference']}}   # the control: its reference and nothing else (no flip at 50 min)
# the cases whose rule refers (through refers_to) to the definition, directly or not: their reasons must include the reference, ending at the definition
REFERRING = {name: [r[0] for r in rules if r is not COPIED] for name, (rules, *_rest) in SCENARIOS.items()}
# the cases whose rule restates the definition's old number: their reasons must include a may_copy reason on the contact time (retest card, 2.3)
COPYING = {name: [r[0] for r in rules if r is COPIED] for name, (rules, *_rest) in SCENARIOS.items()}


def text(title: str, sections: list[tuple[str, list[tuple[str, str]]]]) -> str:
    body = ''.join(f'{heading}\n\n' + ''.join(f'{label} {sentence}.\n\n' for label, sentence in clauses) for heading, clauses in sections)
    return f'# {title}\n\n{INTRO}\n\n{body}'


class RetestScenarioCase(SigningTestCase):
    """One scenario through the service: built, changed, and its change reach read back (helpers shared with the probe of the observed table)."""

    def ok(self, response, status=200):
        self.assertEqual(response[0], status, response[1])
        return response[1]

    def start(self):
        self.model = NoModel()
        ctx = self.service(gateway=self.model)
        base, self.out = ctx.__enter__()
        self.addCleanup(ctx.__exit__, None, None, None)
        team = self.people(base, 'ann', 'bob')
        self.ann, self.bob = team['ann'], team['bob']
        self.ok(self.ann.post('/api/workspace/datasets/upload', {'files': [part('plant-terms.csv', VOCABULARY_CSV)]}))
        self.ok(self.ann.post('/api/workspace/types', {'english_name': 'plant_term', 'name': 'Plant term', 'dataset': 'plant-terms', 'key': ['term'],
                                                       'properties': [{'column': c} for c in ('term', 'kind', 'values', 'unit', 'description')]}))
        confirm_type(self.bob, 'plant_term')

    def upload(self, name: str, body: str) -> dict:
        doc = self.ok(self.ann.post('/api/workspace/documents/upload', part(name, body)))
        return self.ok(self.bob.post('/api/workspace/documents/confirm', {'id': doc['id'], 'version': doc['version']}))

    def propose(self, doc: dict, sentence: str, when: dict, output: str) -> str:
        body = {'document': doc['id'], 'passage': passage_of(self.ann, doc, sentence), 'quote': sentence, 'suffix': 'a', 'vocabulary': 'plant_term',
                'kind': 'state', 'when': filled(when, self.ids), 'then': _set(output)}
        return self.ok(self.ann.post(ITEMS_URL, body))['id']

    def confirm(self, item_id: str):
        item = self.ok(self.bob.get(f'{ITEMS_URL}/{url_quote(item_id, safe="")}'))
        answered = [q['key'] for q in item['questions'] if q['kind'] == 'near_miss']
        self.ok(self.bob.post(f'{ITEMS_URL}/confirm', {'id': item_id, 'version': item['version'], 'answered': answered}))

    def store_cycle(self):
        """TC-L1 made to also read TC-L2, closing the cycle, in the workspace file itself: as an older workspace or a restore holds it (a write that closes
        a cycle of references is refused once the loop check lands; case reach must still end on one that is stored)."""
        case, when = CYCLE_CLOSED
        stored = rule_items.validate({'kind': 'state', 'when': filled(when, self.ids), 'then': _set('outlet_valve_cmd')},
                                     rule_items.read_vocabulary(csv.DictReader(io.StringIO(VOCABULARY_CSV))), None, {self.ids['TC-DEF'], self.ids['TC-L2']})
        conn = sqlite3.connect(self.out / 'workspace.sqlite')
        try:
            content = {**json.loads(conn.execute('SELECT content_json FROM element_state WHERE element_id = ?', (self.ids[case],)).fetchone()[0]), 'when': stored['when']}
            conn.execute('UPDATE element_state SET content_json = ?, version = version + 1 WHERE element_id = ?',
                         (json.dumps(content, ensure_ascii=False, sort_keys=True), self.ids[case]))
            conn.execute('INSERT INTO element_dep(element_id, depends_on) VALUES (?, ?)', (self.ids[case], self.ids['TC-L2']))
            conn.commit()
        finally:
            conn.close()
        item = self.ok(self.bob.get(f'{ITEMS_URL}/{url_quote(self.ids[case], safe="")}'))
        self.assertEqual(item['when'], stored['when'])   # the service reads the stored cycle

    def scenario(self, name: str) -> dict:
        """Build scenario `name`, upload the new version, and return (the change reach, {case: clause label})."""
        rules, separate, renumber, cycle = SCENARIOS[name]
        self.start()
        self.ids = {}
        def_label = 'D1.1' if separate else 'W1.1'
        labels = {'TC-DEF': def_label, 'TC-UNREL': 'W4.1', **{case: f'W2.{n}' for n, (case, *_x) in enumerate(rules, start=1)}}
        defs = [('D1 Definitions' if separate else 'W1 Definitions', [(def_label, DEFINITION[1])])]
        rest = [('W2 Outlet and supply', [(labels[c], s) for c, s, *_x in rules]), ('W4 Filters', [('W4.1', UNRELATED[1])])]
        if separate:
            def_name, def_title = 'clearwell-definitions.md', 'Clear-well plant: shared definitions'
            def_doc = self.upload(def_name, text(def_title, defs))
            rule_doc = self.upload('clearwell-rules.md', text('Clear-well plant controller: rules', rest))
        else:
            def_name, def_title = 'clearwell-requirements.md', 'Clear-well plant controller: requirements'
            def_doc = rule_doc = self.upload(def_name, text(def_title, defs + rest))
        for case, sentence, when, output in [DEFINITION, *rules, UNRELATED]:
            self.ids[case] = self.propose(def_doc if case == 'TC-DEF' else rule_doc, sentence, when, output)
        for case in self.ids:
            self.confirm(self.ids[case])
        if cycle:
            self.store_cycle()
        rows = [{'id': case, 'purpose': f'{case} on its boundary', 'requirements': labels[case], 'version': '1',
                 'steps': STEPS.get(name, {}).get(case, 'turbidity=5' if case == 'TC-UNREL' else 'contact_time=30'), 'expected': f'{output}=1'}
                for case, _s, _w, output in [DEFINITION, *rules, UNRELATED]]
        out = io.StringIO()
        writer = csv.DictWriter(out, fieldnames=['id', 'purpose', 'requirements', 'version', 'steps', 'expected'], lineterminator='\n')
        writer.writeheader()
        writer.writerows(rows)
        self.ok(self.ann.post('/api/workspace/datasets/upload', {'files': [part('clearwell-cases.csv', out.getvalue())]}))
        old = text(def_title, defs if separate else defs + rest)
        new = old.replace(f'{def_label} Water', f'{def_label[:-1]}2 Water') if renumber else old.replace(OLD, NEW, 1)
        self.assertEqual(new.count(OLD), old.count(OLD) - (0 if renumber else 1))   # only the shared number (a copy elsewhere stays)
        self.upload(def_name, new)
        self.docs = def_doc, rule_doc
        for_rules = f'&for={url_quote(rule_doc["id"], safe="")}' if separate else ''   # the cases were written for the rules document (retest card, 2.4)
        found = self.ok(self.bob.get(f'{REACH_URL}?document={url_quote(def_doc["id"], safe="")}&cases=clearwell-cases{for_rules}'))
        self.assertEqual(self.model.calls, 0)
        return found, labels


def observed(found: dict) -> dict:
    """{case: label}, with "unaffected" and "cannot_tell" for case reach's other two lists."""
    out = {a['id']: a['label'] for a in found['affected']}
    out.update({c['id']: 'cannot_tell' for c in found['cannot_tell']})
    out.update({c: 'unaffected' for c in found['unaffected']})
    return out


class RetestScenarioTests(RetestScenarioCase):
    def check(self, name: str):
        found, labels = self.scenario(name)
        expected = {case: label for case, label, _why in EXPECTED[name]}
        self.assertEqual(found['counts']['of'], len(expected))
        self.assertEqual(observed(found), expected, [(a['id'], a['label'], a['why']) for a in found['affected']])
        by = {a['id']: a for a in found['affected']}
        for case in REFERRING[name]:
            if expected[case] != 'expectation_may_change':
                continue
            reference = [w for w in by[case]['why'] if w['kind'] == 'reference']
            self.assertEqual(len(reference), 1, (case, by[case]['why']))
            self.assertEqual(reference[0]['clause'], labels[case])
            self.assertEqual(reference[0]['via'][-1], labels['TC-DEF'], (case, reference[0]))   # the walk ends at the definition
        for case in COPYING[name]:
            copied = [w for w in by[case]['why'] if w['kind'] == 'may_copy']
            self.assertEqual([(w['clause'], w['term']) for w in copied], [(labels[case], 'contact_time')], (case, by[case]['why']))
        for case, kinds in ONLY_REASONS.get(name, {}).items():
            self.assertEqual([w['kind'] for w in by[case]['why']], kinds, (case, by[case]['why']))

    def test_links_complete(self):
        self.check('links_complete')

    @unittest.expectedFailure   # waits on: copied values (TC-L2 restates 30 min: today a silent flip of the definition over its steps, with no may_copy reason)
    def test_copied_value(self):
        self.check('copied_value')

    def test_renumber_only(self):
        self.check('renumber_only')

    def test_six_level_chain(self):
        self.check('six_level_chain')

    # Case reach reads the rule items of the changed document only (case_check._items) and has no for=: the rules document's references to the definition
    # are not followed, and its cases come out as silent flips (or unaffected, asked on the rules document).
    @unittest.expectedFailure   # waits on: cross-document reach
    def test_separate_links_complete(self):
        self.check('separate_links_complete')

    @unittest.expectedFailure   # waits on: cross-document reach, copied values
    def test_separate_copied_value(self):
        self.check('separate_copied_value')

    @unittest.expectedFailure   # waits on: cross-document reach
    def test_separate_six_level_chain(self):
        self.check('separate_six_level_chain')

    def test_cycle(self):
        self.check('cycle')

    def test_diamond(self):
        self.check('diamond')


    # Variants with the gap cases' contact time unsaid: a silent flip cannot stand in for the walk or the copy check.
    @unittest.expectedFailure   # waits on: copied values (TC-L2 unaffected today: no flip can stand in)
    def test_copied_value_unsaid(self):
        self.check('copied_value_unsaid')

    # TC-L5 is five references down, inside today's walk, and still unaffected: a same-document reference counts only when the cited item held over the
    # case's steps (case_reach.reach), and with the contact time unsaid it never does. Lead decision (retest-card.md): the reference stays when the steps
    # leave the changed condition unsaid.
    @unittest.expectedFailure   # waits on: unsaid steps in case reach (card 1 build 2)
    def test_six_level_chain_unsaid(self):
        self.check('six_level_chain_unsaid')

    @unittest.expectedFailure   # waits on: cross-document reach
    def test_separate_links_complete_unsaid(self):
        self.check('separate_links_complete_unsaid')

    @unittest.expectedFailure   # waits on: cross-document reach, copied values
    def test_separate_copied_value_unsaid(self):
        self.check('separate_copied_value_unsaid')

    @unittest.expectedFailure   # waits on: cross-document reach
    def test_separate_six_level_chain_unsaid(self):
        self.check('separate_six_level_chain_unsaid')

    # The control's expected reason will gain "same result on both versions" in card 1 build 2 (Lead decision, retest-card.md); today's reason is asserted.
    def test_outside_window(self):
        self.check('outside_window')


if __name__ == '__main__':
    unittest.main()
