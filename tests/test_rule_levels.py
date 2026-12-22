"""Confirmation in levels (B2, P0.4 of Definition A): how far what an output rests on has been checked.

Three levels, computed, never typed in: drafted (the default), validated by use (a pure-code use check passed: for each condition of a rule item a positive and a
negative example, the negative changing the result while the other conditions are held, as in unique-cause MC/DC), confirmed by a named person (with who, when,
and whether it was two-person or a labelled self-confirmation). An output's level is the lowest level of everything it reads (workspace_store.reads_now). Two
identical drafts earn no level, only a "look here first" flag. A person picks one of 2-4 written readings and is recorded as its proposer.

Walked on the invented dosing-pump controller (tests/fixtures/dosing). The fixture proves mechanics only: it is synthetic, and says nothing about whether the use
check finds the defects of anyone's real requirements. No model is called anywhere here."""
import json
import sqlite3
import unittest
from pathlib import Path
from urllib.parse import quote as url_quote

from ontology_poc_generator import rule_items, rule_levels
from ontology_poc_generator.lang import speaking
from tests.test_rule_items import FIXTURE, ITEMS, ITEMS_URL, STATE_NAMES, VOCABULARY, DosingCase, entry

READINGS = json.loads((FIXTURE / 'readings-v1.json').read_text(encoding='utf-8'))['sentences']
STANDING = '/api/workspace/agent/standing'
FIELDS = ('kind', 'start', 'when', 'then', 'links')
# a condition that cannot fail while its sibling is held: tank_level < 15 is true whenever tank_level < 10 is
COUPLED = {'all': [{'form': 'threshold', 'term': 'tank_level', 'op': 'lt', 'value': 10, 'unit': '%'}, {'form': 'threshold', 'term': 'tank_level', 'op': 'lt', 'value': 15, 'unit': '%'}]}


def sentence(clause: str) -> dict:
    return next(s for s in READINGS if s['clause'] == clause)


IDS = {x['clause']: f'reqrule:{n:012x}-a' for n, x in enumerate(ITEMS)}   # made-up ids for the fixture's items, to fill its "@R4.1" references


def stored(e: dict, targets=frozenset()) -> dict:
    """A fixture item as the validator stores it, references filled with made-up ids."""
    from tests.test_rule_items import filled
    return rule_items.validate({k: filled(v, IDS) for k, v in e.items() if k in (*FIELDS, 'no_form')}, VOCABULARY, STATE_NAMES, targets=set(IDS.values()) | set(targets))


REFERRED = {IDS[e['clause']]: stored(e) for e in ITEMS}   # what a reference reads through to: the item it names, as stored


def check(item: dict, referred=None) -> dict:
    return rule_levels.use_check(item, VOCABULARY, STATE_NAMES, REFERRED if referred is None else referred)


def holds(item: dict, world: dict) -> bool:
    return rule_levels.holds(item, world, VOCABULARY, STATE_NAMES, REFERRED)


X_ID, Y_ID = 'reqrule:00000000000a-x', 'reqrule:00000000000b-y'
LEAK = {'form': 'value', 'term': 'leak_sensor', 'equals': '1'}
X = {'kind': 'state', 'when': {'all': [LEAK]}, 'then': [{'form': 'reach', 'state': 'Fault'}]}
Y = {'kind': 'state', 'when': {'all': [{'form': 'refers_to', 'item': X_ID}, LEAK]}, 'then': [{'form': 'set', 'term': 'pump_run_cmd', 'to': '0'}]}   # leak_sensor=1 twice


def conditions(item: dict) -> int:
    """How many conditions an item has: its start state and each condition of its groups."""
    def count(node):
        if node is None:
            return 0
        if 'all' in node or 'any' in node:
            return sum(count(m) for m in next(iter(node.values())))
        return 1
    return (1 if item.get('start') else 0) + count(item.get('when'))


# --- the use check, without a service -----------------------------------------------------------------------------------------------------------------

class UseCheckTests(unittest.TestCase):
    def test_every_condition_of_the_fixture_gets_a_positive_and_a_negative(self):
        for e in ITEMS:
            item = stored(e)
            got = check(item)
            if item['then'] is None or not conditions(item):   # R12.2 fits no form; R7.1 and R8.1 have no condition to vary
                self.assertEqual(got['status'], 'skipped', e['clause'])
                self.assertEqual(got['conditions'], [], e['clause'])
                continue
            self.assertEqual(got['status'], 'passed', (e['clause'], got))
            self.assertEqual(len(got['conditions']), conditions(item), e['clause'])
            for c in got['conditions']:
                self.assertNotIn('problem', c, (e['clause'], c))
                self.assertTrue(holds(item, c['positive']), (e['clause'], c))   # the positive gives the result
                self.assertFalse(holds(item, c['negative']), (e['clause'], c))   # the negative does not

    def test_a_negative_changes_its_own_condition_and_holds_the_others(self):
        item = stored(entry('R11.2'))   # dose mode 3 or 5, and flow_sensor_ok is 0
        got = check(item)
        self.assertEqual(got['status'], 'passed')
        for c in got['conditions']:
            changed = {k for k in c['positive'] if c['positive'][k] != c['negative'].get(k)}
            self.assertTrue(changed)
            self.assertLessEqual(changed, set(c['reads']), c)   # only what this condition reads moved
        self.assertEqual([c['key'] for c in got['conditions']], ['when.0', 'when.1'])
        any_group = stored(entry('R11.1'))   # three conditions in an any-group: each is shown deciding alone
        for c in check(any_group)['conditions']:
            self.assertTrue(holds(any_group, c['positive']))
            self.assertFalse(holds(any_group, c['negative']))

    def test_a_negative_that_cannot_fail_blocks_validation(self):
        coupled = check(rule_items.validate({'kind': 'state', 'when': COUPLED, 'then': [{'form': 'set', 'term': 'pump_run_cmd', 'to': '0'}]}, VOCABULARY, STATE_NAMES))
        self.assertEqual(coupled['status'], 'failed')
        self.assertEqual([c.get('problem') for c in coupled['conditions']], [None, 'cannot_fail'])   # < 10 can decide; < 15 cannot while < 10 is held
        every = check(rule_items.validate({'kind': 'state', 'when': {'all': [{'form': 'value_set', 'term': 'dose_mode', 'one_of': ['1', '2', '3', '4', '5', '6']}]},
                                           'then': [{'form': 'set', 'term': 'pump_run_cmd', 'to': '0'}]}, VOCABULARY, STATE_NAMES))
        self.assertEqual((every['status'], every['conditions'][0]['problem']), ('failed', 'cannot_fail'))   # every dose mode: it is never false
        masked = check(rule_items.validate({'kind': 'state', 'when': {'any': [{'form': 'value', 'term': 'leak_sensor', 'equals': '1'},
                                                                              {'form': 'threshold', 'term': 'tank_level', 'op': 'ge', 'value': 0}]},
                                            'then': [{'form': 'set', 'term': 'pump_run_cmd', 'to': '0'}]}, VOCABULARY, STATE_NAMES))
        self.assertEqual([c['problem'] for c in masked['conditions']], ['cannot_fail', 'cannot_fail'])   # tank_level >= 0 always holds, so leak_sensor never decides

    def test_a_reference_is_read_through_to_the_conditions_it_names(self):
        x, y = (rule_items.validate(i, VOCABULARY, STATE_NAMES, targets={X_ID}) for i in (X, Y))
        got = check(y, {X_ID: x})
        self.assertEqual(got['status'], 'failed')   # leak_sensor=1 can never be false while X's conditions hold
        self.assertEqual([c.get('problem') for c in got['conditions']], ['cannot_fail', 'cannot_fail'])
        alone = check(rule_items.validate({**Y, 'when': {'all': [{'form': 'refers_to', 'item': X_ID}, {'form': 'value', 'term': 'stop_cmd', 'equals': '1'}]}}, VOCABULARY, STATE_NAMES, targets={X_ID}), {X_ID: x})
        self.assertEqual(alone['status'], 'passed')   # a reference with a condition of its own beside it
        self.assertIn('leak_sensor', alone['conditions'][0]['reads'])   # the reference reads what X's conditions read
        unread = check(y, {})   # X cannot be read: not taken as a free yes or no
        self.assertEqual((unread['status'], unread['conditions'][0]['problem']), ('failed', 'not_expanded'))

    def test_a_reference_cycle_ends_and_fails_closed(self):
        x = rule_items.validate({**X, 'when': {'all': [LEAK, {'form': 'refers_to', 'item': Y_ID}]}}, VOCABULARY, STATE_NAMES, targets={Y_ID})
        y = rule_items.validate({**Y, 'when': {'all': [{'form': 'refers_to', 'item': X_ID}, {'form': 'value', 'term': 'stop_cmd', 'equals': '1'}]}}, VOCABULARY, STATE_NAMES, targets={X_ID})
        for item in (x, y):
            got = check(item, {X_ID: x, Y_ID: y})
            self.assertEqual(got['status'], 'failed')
            self.assertIn('not_expanded', [c.get('problem') for c in got['conditions']])

    def test_a_condition_that_only_flips_with_another_says_so(self):
        a, b = LEAK, {'form': 'value', 'term': 'stop_cmd', 'equals': '1'}
        xor = check(rule_items.validate({'kind': 'state', 'when': {'any': [{'all': [a, {'form': 'not', 'of': b}]}, {'all': [{'form': 'not', 'of': a}, b]}]},
                                         'then': [{'form': 'set', 'term': 'pump_run_cmd', 'to': '0'}]}, VOCABULARY, STATE_NAMES))
        self.assertEqual({c['problem'] for c in xor['conditions']}, {'cannot_fail'})
        with speaking('en'):
            said = rule_levels.why('cannot_fail')
        self.assertIn('alone', said)
        self.assertIn('held', said)
        self.assertNotIn('always holds', said)   # it need not: changing a and b together would flip it

    def test_the_use_check_asks_no_model(self):
        source = Path(rule_levels.__file__).read_text(encoding='utf-8')
        for door in ('ask_model', 'model_gateway', 'agent_harness', 'workspace_llm', 'complete_json'):
            self.assertNotIn(door, source)

    def test_the_fixture_has_three_sentences_with_two_readings_each(self):
        self.assertEqual([s['clause'] for s in READINGS], ['R1.3', 'R7.2', 'R10.1'])
        for s in READINGS:
            read = [rule_items.validate(r, VOCABULARY, STATE_NAMES) for r in s['readings']]
            self.assertEqual(len(read), 2)
            self.assertNotEqual(read[0], read[1])


# --- through the service ----------------------------------------------------------------------------------------------------------------------------

class LevelCase(DosingCase):
    def level(self, clause_or_id, who=None, **more):
        return self.read(self.ids.get(clause_or_id, clause_or_id), who=who, **more)['level']

    def send_back(self, doc, reason='clause R4 is being rewritten'):
        found = self.ok(self.bob.get(f'/api/workspace/documents/{url_quote(doc["id"], safe="")}'))
        self.ok(self.carl.post('/api/workspace/documents/send-back', {'id': doc['id'], 'version': found['version'], 'reason': reason}))

    def two_person(self, on: bool):
        self.ok(self.admin.post('/api/settings', {'two_person': on}))

    def standing(self, client, element_id=None, status=200):
        path = STANDING + (f'?id={url_quote(element_id, safe="")}' if element_id else '')
        return self.ok(client.get(path), status)


class LevelTests(LevelCase):
    def test_a_passed_use_check_makes_an_item_validated_and_a_named_person_confirms_it(self):
        self.start()
        item = self.propose('R1.1')
        self.assertEqual(item['use_check']['status'], 'passed')
        self.assertEqual(item['level'], {'level': 'validated_by_use', 'own': 'validated_by_use', 'how': None, 'held_by': []})
        self.assertEqual(item['confirmation'], None)
        self.propose('R7.1')   # no condition to vary: nothing was validated by use
        self.assertEqual(self.level('R7.1')['level'], 'drafted')
        self.propose('R12.2')   # fits no form: a question, drafted
        self.assertEqual((self.read(self.ids['R12.2'])['use_check']['status'], self.level('R12.2')['level']), ('skipped', 'drafted'))
        done = self.confirm('R1.1')
        self.assertEqual(done['level'], {'level': 'confirmed', 'own': 'confirmed', 'how': 'two_person', 'held_by': []})
        self.assertEqual({k: done['confirmation'][k] for k in ('by', 'how')}, {'by': 'Bob', 'how': 'two_person'})
        self.assertTrue(done['confirmation']['at'])
        self.assertEqual(self.model.calls, 0)

    def test_one_drafted_dependency_makes_the_output_drafted(self):
        self.start(basis=False)   # the vocabulary and the state map wait for a second person
        item = self.propose('R1.1')
        self.assertEqual(item['level']['own'], 'validated_by_use')
        self.assertEqual(item['level']['level'], 'drafted')
        self.assertIn('objtype:term', item['level']['held_by'])
        self.confirm_basis()
        self.assertEqual(self.level('R1.1')['level'], 'validated_by_use')
        # an item it refers to whose use check failed is drafted, and so is what reads it
        self.propose('R4.1', when=COUPLED)
        self.assertEqual(self.read(self.ids['R4.1'])['use_check']['status'], 'failed')
        self.assertEqual(self.level('R4.1')['level'], 'drafted')
        reader = self.propose('R9.1')
        self.assertEqual(reader['level']['own'], 'validated_by_use')
        self.assertEqual(reader['level']['level'], 'drafted')
        self.assertEqual(reader['level']['held_by'], [self.ids['R4.1']])

    def test_identical_drafts_earn_only_a_flag(self):
        self.start()
        lone = self.propose('R1.1')
        alone = lone['level']
        twin = self.propose('R1.1', suffix='b')   # propose() keeps the last id under the clause: put the first one back
        self.ids['R1.1'] = lone['id']
        first = self.read(lone['id'])
        self.assertEqual(first['level'], alone)   # agreeing with another draft raises nothing
        self.assertEqual(twin['level'], alone)
        self.assertEqual(first['look_here_first'], [twin['id']])
        self.assertEqual(twin['look_here_first'], [first['id']])
        # drafts that fail their use check stay drafted however many agree
        failing = [self.propose('R4.1', suffix=s, when=COUPLED) for s in ('a', 'b', 'c')]
        for got in failing:
            self.assertEqual(self.level(got['id'])['level'], 'drafted')
            self.assertEqual(len(self.read(got['id'])['look_here_first']), 2)
        other = self.propose('R4.1', suffix='d')   # a different reading of the same clause is no twin
        self.assertEqual(other['look_here_first'], [])
        # a confirmed item is no longer a draft: its twin loses the flag
        self.confirm(self.ids['R1.1'])
        self.assertEqual(self.read(twin['id'])['look_here_first'], [])

    def test_a_sent_back_dependency_lowers_the_level_at_once(self):
        self.start()
        self.propose('R1.1')
        self.propose('R4.1')
        self.confirm('R1.1')
        self.confirm('R4.1')
        other = self.put_doc('# Panel notes\n\nThe pump run command shall be 0 when the line pressure has stayed above 8 bar.\n', 'panel-notes.md')
        quote = 'The pump run command shall be 0 when the line pressure has stayed above 8 bar'
        panel = self.ok(self.ann.post(ITEMS_URL, {'document': other['id'], 'passage': self.passage(quote, other), 'quote': quote, 'vocabulary': 'term', 'states': rule_items_states(),
                                                  'kind': 'state', 'when': {'all': [{'form': 'refers_to', 'item': self.ids['R4.1'], 'said': 'R4.1'}]},
                                                  'then': [{'form': 'set', 'term': 'pump_run_cmd', 'to': '0'}]}))
        self.assertEqual(panel['level']['level'], 'validated_by_use')   # it reads R4.1, confirmed
        self.assertEqual(self.level('R1.1')['level'], 'confirmed')
        self.send_back(self.doc)   # the specification R4.1 cites goes back
        after = self.read(panel['id'])
        self.assertEqual(after['state'], 'checked')   # the panel item itself did not move
        self.assertEqual(after['level']['own'], 'validated_by_use')
        self.assertEqual(after['level']['level'], 'drafted')
        self.assertIn(self.ids['R4.1'], after['level']['held_by'])
        self.assertIn(self.doc['id'], after['level']['held_by'])
        self.assertEqual(self.level('R1.1')['level'], 'drafted')

    def test_the_level_says_whether_a_confirmation_was_two_person_or_a_labelled_self_confirmation(self):
        self.start()
        self.propose('R1.1')
        self.confirm('R1.1')
        self.two_person(False)
        self.propose('R4.1')
        self.confirm('R4.1', who=self.ann)   # her own proposal, with two-person confirmation off: allowed and labelled
        own = self.read(self.ids['R4.1'])
        self.assertEqual(own['level'], {'level': 'confirmed', 'own': 'confirmed', 'how': 'self', 'held_by': []})
        self.assertEqual((own['confirmation']['by'], own['confirmation']['how']), ('Ann', 'self'))
        self.assertEqual(self.level('R1.1')['how'], 'two_person')
        self.two_person(True)
        self.propose('R9.1')   # reads R1.1 (two-person) and R4.1 (self-confirmed)
        reader = self.confirm('R9.1')
        self.assertEqual((reader['level']['level'], reader['level']['how'], reader['confirmation']['how']), ('confirmed', 'self', 'two_person'))   # its own was two-person; it rests on a self-confirmation

    def test_each_confirmation_records_who_started_it(self):
        self.start()
        for clause in ('R1.1', 'R2.3', 'R3.1'):
            self.propose(clause)
        item = self.ids['R1.1']
        said = self.ok(self.bob.post(f'{ITEMS_URL}/confirm', {'id': item, 'version': self.read(item)['version'], 'started': 'whenever'}), 400)
        self.assertIn('started', said['error'])
        for clause, started in (('R1.1', 'system'), ('R3.1', 'own')):
            item = self.ids[clause]
            written = self.ok(self.bob.post(f'{ITEMS_URL}/confirm', {'id': item, 'version': self.read(item)['version'], 'started': started}))
            self.assertEqual(written['confirmation']['started'], started)
            self.assertEqual(self.read(item)['confirmation'], written['confirmation'])   # read back as written
        self.assertIsNone(self.confirm('R2.3', answered=['near:dose-mode|dose_mode'])['confirmation']['started'])   # not said: not guessed


class ReferenceTests(LevelCase):
    def test_a_reference_that_repeats_its_condition_is_not_validated(self):
        self.start()
        self.propose('R1.1')   # R9.1 names these two
        self.propose('R4.1')
        x = self.propose('R6.3')   # from Flushing, leak_sensor is 1
        y = self.propose('R9.1', suffix='y', start=None, links=[], when={'all': [{'form': 'refers_to', 'item': x['id']}, LEAK]})
        self.assertEqual(y['use_check']['status'], 'failed')
        self.assertEqual(y['level']['level'], 'drafted')
        self.assertEqual(self.propose('R9.1')['level']['level'], 'validated_by_use')   # R9.1 reads through to R4.1, which it does not repeat

    def test_a_reference_cycle_stays_drafted(self):
        """A write that would close a cycle is refused (test_rule_item_loops); one already stored, as an older workspace or a restore holds it, stays drafted."""
        self.start()
        x = self.propose('R2.3')
        y = self.propose('R6.3', when={'all': [{'form': 'refers_to', 'item': x['id']}, {'form': 'value', 'term': 'stop_cmd', 'equals': '1'}]})
        self.assertEqual(y['level']['level'], 'validated_by_use')
        closing = {'all': [{'form': 'value', 'term': 'dose_mode', 'equals': '6'}, {'form': 'refers_to', 'item': y['id']}]}   # each would refer to the other
        self.propose('R2.3', status=409, when=closing)
        stored = rule_items.validate({**{k: entry('R2.3')[k] for k in ('kind', 'then')}, 'when': closing}, VOCABULARY, STATE_NAMES, {y['id']})
        conn = sqlite3.connect(self.out / 'workspace.sqlite')
        content = {**json.loads(conn.execute('SELECT content_json FROM element_state WHERE element_id = ?', (x['id'],)).fetchone()[0]), 'when': stored['when']}
        conn.execute('UPDATE element_state SET content_json = ?, version = version + 1 WHERE element_id = ?', (json.dumps(content, ensure_ascii=False, sort_keys=True), x['id']))
        conn.execute('INSERT INTO element_dep(element_id, depends_on) VALUES (?, ?)', (x['id'], y['id']))
        conn.commit()
        conn.close()
        self.assertEqual(self.read(y['id'])['level']['level'], 'drafted')   # its check read X as it was: stale
        x = self.propose('R2.3', when=closing)   # the words stored: nothing is written, the check is run again
        self.assertEqual((x['use_check']['status'], x['level']['level']), ('failed', 'drafted'))
        y = self.propose('R6.3', when={'all': [{'form': 'refers_to', 'item': x['id']}, {'form': 'value', 'term': 'stop_cmd', 'equals': '1'}]})   # the same words: run again
        self.assertEqual((y['use_check']['status'], y['level']['level']), ('failed', 'drafted'))


class StandingLevelTests(LevelCase):
    def test_an_item_reading_something_the_reader_may_not_see_is_not_theirs_to_see(self):
        self.start()
        self.propose('R1.1')
        self.confirm('R1.1')
        hidden = self.put_doc('# Service notes\n\nWhen dose_mode is 6, the controller shall enter Maintenance.\n', 'service-notes.md', builders_only=True)
        self.assertEqual(self.level('R1.1', who=self.vera)['level'], 'confirmed')
        conn = sqlite3.connect(self.out / 'workspace.sqlite')   # the vocabulary type comes to read a builders-only document (no route makes this today)
        conn.execute('INSERT INTO element_dep(element_id, depends_on) VALUES (?, ?)', ('objtype:term', hidden['id']))
        conn.commit()
        conn.close()
        nothing = self.read('reqrule:ffffffffffff-a', who=self.vera, status=404)
        self.assertEqual(self.read(self.ids['R1.1'], who=self.vera, status=404), nothing)   # no level worked out over what she cannot see
        self.assertNotIn(self.ids['R1.1'], json.dumps(self.standing(self.vera)))
        self.assertEqual(self.standing(self.vera, self.ids['R1.1'], status=404), self.standing(self.vera, 'reqrule:ffffffffffff-a', status=404))
        self.assertEqual(self.level('R1.1')['level'], 'confirmed')   # a builder reads every document: still theirs


    def test_the_standing_carries_the_level_on_rule_items_only(self):
        self.start()
        self.propose('R1.1')
        self.propose('R2.3')
        self.confirm('R1.1')
        entries = {e['id']: e for e in self.standing(self.bob)['definitions']}
        rules = {i: e for i, e in entries.items() if i.startswith('reqrule:')}
        self.assertEqual(set(rules), {self.ids['R1.1'], self.ids['R2.3']})
        for i, e in entries.items():
            self.assertEqual('level' in e, i.startswith('reqrule:'), i)
        self.assertEqual((rules[self.ids['R1.1']]['kind'], rules[self.ids['R1.1']]['confirmed'], rules[self.ids['R1.1']]['level']['level']), ('rule', True, 'confirmed'))
        self.assertEqual(rules[self.ids['R2.3']]['level'], self.read(self.ids['R2.3'])['level'])   # the same level the read route gives
        self.assertEqual(self.standing(self.bob, self.ids['R1.1']), rules[self.ids['R1.1']])   # one by id

    def test_a_viewer_reads_the_level_of_confirmed_rule_items_and_nothing_of_the_others(self):
        self.start()
        self.propose('R1.1')
        self.propose('R2.3')
        self.confirm('R1.1')
        hidden = self.put_doc('# Service notes\n\nWhen dose_mode is 6, the controller shall enter Maintenance.\n', 'service-notes.md', builders_only=True)
        quote = 'When dose_mode is 6, the controller shall enter Maintenance'
        secret = self.ok(self.ann.post(ITEMS_URL, {'document': hidden['id'], 'passage': self.passage(quote, hidden), 'quote': quote, 'vocabulary': 'term', 'states': rule_items_states(),
                                                   **{k: entry('R2.3')[k] for k in ('kind', 'when', 'then')}}))
        self.confirm(secret['id'])
        seen = self.standing(self.vera)
        rules = [e for e in seen['definitions'] if e['id'].startswith('reqrule:')]
        self.assertEqual([e['id'] for e in rules], [self.ids['R1.1']])
        said = json.dumps(seen, ensure_ascii=False)
        for word in (self.ids['R2.3'], secret['id'], 'service-notes', 'who_can_confirm'):
            self.assertNotIn(word, said)
        nothing = self.standing(self.vera, 'reqrule:ffffffffffff-a', status=404)
        self.assertEqual(self.standing(self.vera, self.ids['R2.3'], status=404), nothing)   # waiting: the same answer as for one that does not exist
        self.assertEqual(self.standing(self.vera, secret['id'], status=404), nothing)   # on a builders-only document
        self.assertEqual(self.level('R1.1', who=self.vera)['level'], 'confirmed')


class ReadingTests(LevelCase):
    def readings_payload(self, clause: str, **changes) -> dict:
        s = sentence(clause)
        body = {'document': self.doc['id'], 'passage': self.passage(s['quote']), 'quote': s['quote'], 'suffix': 'r', 'vocabulary': 'term', 'states': rule_items_states(),
                'readings': s['readings']}
        return {**body, **changes}

    def choose(self, item_id, reading, who=None, status=200, version=None):
        version = self.read(item_id)['version'] if version is None else version
        return self.ok((who or self.bob).post(f'{ITEMS_URL}/choose', {'id': item_id, 'version': version, 'reading': reading}), status)

    def test_a_person_picks_one_of_the_written_readings_and_becomes_its_proposer(self):
        self.start()
        item = self.ok(self.ann.post(ITEMS_URL, self.readings_payload('R10.1')))
        self.assertEqual(len(item['readings']), 2)
        self.assertEqual((item['when'], item['then'], item['chosen']), (None, None, None))
        self.assertEqual([q['kind'] for q in item['questions']], ['reading'])
        self.assertEqual((item['use_check']['status'], item['level']['level']), ('skipped', 'drafted'))
        self.assertTrue(all(r['says'] for r in item['readings']))
        self.assertTrue(self.confirm(item['id'], status=409)['error'])   # nothing chosen: nothing to confirm
        chosen = self.choose(item['id'], 1)
        expected = rule_items.validate(sentence('R10.1')['readings'][1], VOCABULARY, STATE_NAMES)
        self.assertEqual({k: chosen[k] for k in FIELDS}, {k: expected[k] for k in FIELDS})
        self.assertEqual((chosen['chosen'], chosen['proposed_by'], chosen['questions']), (1, 'Bob', []))
        self.assertEqual(chosen['use_check']['status'], 'passed')
        self.assertEqual(chosen, self.read(item['id']))   # read back as written
        self.confirm(item['id'], who=self.bob, status=403)   # who picked it does not confirm it while two-person confirmation is on
        done = self.confirm(item['id'], who=self.carl)
        self.assertEqual((done['state'], done['level']['how']), ('confirmed', 'two_person'))

    def test_with_one_engineer_the_pick_and_the_confirmation_are_labelled_a_self_confirmation(self):
        self.start()
        self.two_person(False)
        item = self.ok(self.ann.post(ITEMS_URL, self.readings_payload('R7.2')))
        self.choose(item['id'], 0, who=self.bob)
        done = self.confirm(item['id'], who=self.bob)
        self.assertEqual((done['confirmation']['by'], done['confirmation']['how'], done['level']['how']), ('Bob', 'self', 'self'))

    def test_readings_are_checked_like_any_proposal(self):
        self.start()
        one = sentence('R1.3')['readings']
        self.ok(self.ann.post(ITEMS_URL, self.readings_payload('R1.3', readings=one[:1])), 400)   # one reading is no choice
        self.ok(self.ann.post(ITEMS_URL, self.readings_payload('R1.3', readings=one * 3)), 400)   # six, and repeated
        self.ok(self.ann.post(ITEMS_URL, self.readings_payload('R1.3', readings=[one[0], one[0]])), 400)   # the same reading twice
        self.ok(self.ann.post(ITEMS_URL, self.readings_payload('R1.3', readings=[one[0], {**one[1], 'when': {'all': [{'form': 'hysteresis', 'term': 'flow_rate'}]}}])), 400)   # outside the catalogue
        self.ok(self.ann.post(ITEMS_URL, self.readings_payload('R1.3', readings=[one[0], {**one[1], 'when': {'all': [{'form': 'value', 'term': 'flow_rat', 'equals': '1'}]}}])), 400)
        self.ok(self.ann.post(ITEMS_URL, self.readings_payload('R1.3', kind='state')), 400)   # readings, or one rule: not both
        item = self.ok(self.ann.post(ITEMS_URL, self.readings_payload('R1.3')))
        self.choose(item['id'], 2, status=400)
        self.choose(item['id'], 0, version=item['version'] + 5, status=409)
        self.choose(item['id'], 0, who=self.vera, status=403)
        plain = self.propose('R1.1')
        self.choose(plain['id'], 0, status=409)   # an item with no written readings has nothing to choose from
        self.assertEqual(self.model.calls, 0)


def rule_items_states():
    from tests.test_rule_items import STATES
    return STATES


if __name__ == '__main__':
    unittest.main()
