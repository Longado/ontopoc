"""Rule items that refer to each other in a loop (the Lead's decision of 2026-12-22 on the acceptance suite's cycle scenario).

Walked on the invented dosing-pump controller (tests/fixtures/dosing). A rule item reads what it refers or links to (rule_items.targets_of), and it cannot be
confirmed while one of those waits; so items that read each other, directly or through a longer loop, could never be confirmed again once one went back.

- Writing a reference that would close a loop is refused (409) on every path that writes an item (a proposal, an edit, written readings, a reading picked), with
  a message naming the loop ("R3.1 → R3.2 → R3.1: a rule can't depend on itself; ..."), in both languages. A self-reference is the loop of one.
- A loop already stored (an older workspace, a restore) traps no one: confirming one of its items is refused naming the loop and saying to edit one of its
  items; editing one so it no longer refers into the loop lets them be confirmed in order. Nothing is confirmed by itself, and the two-person rule stands.
- Everything that follows references ends on a stored loop: the list, the read, the standing, the lineage drawing, the change walk, the change reach, the
  case check.
- The loop message names only the items the reader may see (D-2); a loop through one they may not see is said without naming it.
No model is called anywhere."""
import json
import sqlite3
import unittest
from urllib.parse import quote as url_quote

from ontology_poc_generator import accounts, rule_items
from ontology_poc_generator.lang import speaking
from ontology_poc_generator.workspace_store import open_workspace
from tests.test_case_check import CASES_TEXT, RECORDS_TEXT
from tests.test_case_reach import ARM2
from tests.test_change_walk import SPEC_V2
from tests.test_rule_items import EN, ITEMS_URL, SPEC_NAME, STATES, DosingCase, entry, part

LOW_TANK = {'form': 'threshold', 'term': 'tank_level', 'op': 'lt', 'value': 10, 'unit': '%'}
SET_DRY_RUN = [{'form': 'set', 'term': 'first_fault', 'to': 'dry_run'}]
WALK_URL = '/api/workspace/change-walk'
REACH_URL = '/api/workspace/case-check/change-reach'
CHECK_URL = '/api/workspace/case-check'


def refers(*items, how='all', extra=()):
    return {how: [*extra, *({'form': 'refers_to', 'item': i} for i in items)]}


class LoopCase(DosingCase):
    """R3.1 (A) reads the tank level; R3.2 (B) refers to A; R3.3 (C) refers to B. All three proposed by ann and confirmed by bob."""

    def chain(self, confirm=True, states=STATES):
        self.start()
        self.propose('R3.1', states=states)
        self.propose('R3.2', when=refers(self.ids['R3.1']))
        self.propose('R3.3', when=refers(self.ids['R3.2']), then=SET_DRY_RUN)
        if confirm:
            for clause in ('R3.1', 'R3.2', 'R3.3'):
                self.confirm(clause)

    def refused(self, clause, *chain, **changes) -> dict:
        """Proposing `clause` with `changes` is refused (409), naming the loop in both languages; nothing it would have written was kept."""
        before = {c: self.read(i) for c, i in self.ids.items()}
        said = {}
        for lang, headers in (('en', EN), ('zh', {'Accept-Language': 'zh'})):
            status, body = self.ann.post(ITEMS_URL, self.payload(entry(clause), **changes), headers=headers)
            self.assertEqual(status, 409, body)
            said[lang] = body['error']
            self.assertIn(' → '.join(chain), said[lang])
        self.assertIn("a rule can't depend on itself", said['en'])
        self.assertIn('规则不能依赖自己', said['zh'])
        self.assertEqual({c: self.read(i) for c, i in self.ids.items()}, before)   # no state, version or reference moved
        return said

    def store(self, clause, state=None, **content):
        """`clause`'s item rewritten in the workspace file, as an older workspace or a restore holds it: what it reads follows, nothing else is checked."""
        item = self.ids[clause]
        conn = sqlite3.connect(self.out / 'workspace.sqlite')
        try:
            stored = json.loads(conn.execute('SELECT content_json FROM element_state WHERE element_id = ?', (item,)).fetchone()[0])
            stored.update(content)
            conn.execute('UPDATE element_state SET content_json = ?, state = COALESCE(?, state), version = version + 1 WHERE element_id = ?',
                         (json.dumps(stored, ensure_ascii=False, sort_keys=True), state, item))
            conn.executemany('INSERT OR IGNORE INTO element_dep(element_id, depends_on) VALUES (?, ?)', [(item, t) for t in rule_items.targets_of(stored)])
            conn.commit()
        finally:
            conn.close()

    def confirm_refused(self, clause, *chain) -> dict:
        item = self.read(self.ids[clause])
        said = {}
        for lang, headers in (('en', EN), ('zh', {'Accept-Language': 'zh'})):
            status, body = self.bob.post(f'{ITEMS_URL}/confirm', {'id': item['id'], 'version': item['version'], 'answered': []}, headers=headers)
            self.assertEqual(status, 409, body)
            said[lang] = body['error']
            self.assertIn(' → '.join(chain), said[lang])
        self.assertIn('edit one of them', said['en'])
        self.assertIn('改其中一条', said['zh'])
        return said


class LoopWriteTests(LoopCase):
    def test_a_two_item_loop_is_refused(self):
        self.chain()
        self.refused('R3.1', 'R3.1', 'R3.2', 'R3.1', when=refers(self.ids['R3.2'], how='any', extra=[LOW_TANK]))

    def test_a_three_item_loop_is_refused(self):
        self.chain()
        self.refused('R3.1', 'R3.1', 'R3.3', 'R3.2', 'R3.1', when=refers(self.ids['R3.3'], how='any', extra=[LOW_TANK]))

    def test_a_self_reference_is_refused(self):
        self.chain()
        self.refused('R3.1', 'R3.1', 'R3.1', when=refers(self.ids['R3.1'], how='any', extra=[LOW_TANK]))

    def test_a_loop_through_a_release_or_a_link_is_refused(self):
        self.chain()
        released = {'all': [{'form': 'released', 'item': self.ids['R3.2']}]}
        self.refused('R3.1', 'R3.1', 'R3.2', 'R3.1', kind='event', when=released)
        self.refused('R3.1', 'R3.1', 'R3.3', 'R3.2', 'R3.1', links=[{'kind': 'verifies', 'to': self.ids['R3.3']}])

    def test_a_loop_in_written_readings_is_refused(self):
        self.chain()
        readings = [{'kind': 'state', 'when': refers(self.ids['R3.2'], how='any', extra=[LOW_TANK]), 'then': entry('R3.1')['then']},
                    {'kind': 'state', 'when': {'all': [{**LOW_TANK, 'value': 12}]}, 'then': entry('R3.1')['then']}]
        body = self.payload(entry('R3.1'), readings=readings)
        for k in ('kind', 'when', 'then'):
            body.pop(k)
        status, said = self.ann.post(ITEMS_URL, body, headers=EN)
        self.assertEqual(status, 409, said)
        self.assertIn('R3.1 → R3.2 → R3.1', said['error'])

    def test_a_reading_picked_on_a_stored_loop_is_refused_and_an_edit_breaks_it(self):
        self.chain()
        readings = [{'kind': 'state', 'when': refers(self.ids['R3.2'], how='any', extra=[{'form': 'value', 'term': 'dose_mode', 'equals': '6'}]),
                     'then': entry('R2.3')['then']},
                    {k: entry('R2.3')[k] for k in ('kind', 'when', 'then')}]
        body = self.payload(entry('R2.3'), readings=readings)
        for k in ('kind', 'when', 'then'):
            body.pop(k)
        made = self.ok(self.ann.post(ITEMS_URL, body))   # R3.2 does not read R2.3 yet: no loop
        self.ids['R2.3'] = made['id']
        self.store('R3.2', when=refers(self.ids['R3.1'], self.ids['R2.3'], how='any'))   # now it does, as a restored file may hold it
        item = self.read(made['id'])
        status, said = self.bob.post(f'{ITEMS_URL}/choose', {'id': made['id'], 'version': item['version'], 'reading': 1}, headers=EN)
        self.assertEqual(status, 409, said)
        self.assertIn('R2.3 → R3.2 → R2.3', said['error'])
        self.assertEqual(self.read(made['id'])['version'], item['version'])
        self.propose('R2.3')   # written again with one reading: it no longer reads R3.2
        self.confirm('R2.3')


class StoredLoopTests(LoopCase):
    def test_a_stored_loop_names_itself_on_confirm_and_an_edit_out_of_it_lets_both_be_confirmed(self):
        self.chain()
        self.store('R3.1', state='checked', when=refers(self.ids['R3.2'], how='any', extra=[LOW_TANK]))   # R3.1 -> R3.2 -> R3.1, as a restore may bring it
        self.store('R3.2', state='needs_look')
        self.confirm_refused('R3.1', 'R3.1', 'R3.2', 'R3.1')
        self.confirm_refused('R3.2', 'R3.2', 'R3.1', 'R3.2')
        shown = self.read(self.ids['R3.1'], headers=EN)
        self.assertFalse(shown['may_confirm'])
        self.assertTrue(any('R3.1 → R3.2 → R3.1' in p for p in shown['problems']), shown['problems'])
        # an edit that keeps the loop is refused like a new one
        self.refused('R3.1', 'R3.1', 'R3.2', 'R3.1', when=refers(self.ids['R3.2'], how='any', extra=[{**LOW_TANK, 'value': 12}]))
        # ann edits R3.1 so it no longer refers into the loop: nothing is confirmed by that alone
        self.propose('R3.1', when={'all': [{**LOW_TANK, 'value': 12}]})
        self.assertEqual((self.read(self.ids['R3.1'])['state'], self.read(self.ids['R3.2'])['state']), ('checked', 'needs_look'))
        self.confirm('R3.1', who=self.ann, status=403)   # who changed it does not confirm it
        self.confirm('R3.2', status=409)   # R3.1, which it reads, still waits
        self.confirm('R3.1')
        self.confirm('R3.2')
        self.assertEqual({c: self.read(self.ids[c])['state'] for c in ('R3.1', 'R3.2', 'R3.3')}, {'R3.1': 'confirmed', 'R3.2': 'confirmed', 'R3.3': 'confirmed'})

    def test_a_stored_self_reference_names_itself_on_confirm(self):
        self.chain()
        self.store('R3.1', state='checked', when=refers(self.ids['R3.1'], how='any', extra=[LOW_TANK]))
        self.confirm_refused('R3.1', 'R3.1', 'R3.1')
        self.propose('R3.1', when={'all': [{**LOW_TANK, 'value': 12}]})
        self.confirm('R3.1')

    def test_every_walk_ends_on_stored_loops(self):
        self.chain()
        self.store('R3.1', state='checked', when=refers(self.ids['R3.2'], self.ids['R3.3'], how='any', extra=[LOW_TANK]))   # loops of two and of three
        self.store('R3.2', state='needs_look')
        self.propose('R2.3')
        self.store('R2.3', when=refers(self.ids['R2.3'], how='any', extra=[{'form': 'value', 'term': 'dose_mode', 'equals': '6'}]))   # a loop of one
        self.propose('R4.1')
        self.store('R4.1', kind='event', when={'all': [{'form': 'released', 'item': self.ids['R4.1']}]})   # a release of itself
        self.propose('R1.1')
        self.confirm('R1.1')
        listed = self.ok(self.bob.get(f'{ITEMS_URL}?document={url_quote(self.doc["id"], safe="")}'))
        self.assertEqual({i['id'] for i in listed['items']}, set(self.ids.values()))
        for item in self.ids.values():
            self.read(item)
        self.ok(self.bob.get('/api/workspace/agent/standing'))
        self.ok(self.bob.get('/api/workspace/graph/lineage'))
        self.ok(self.ann.post('/api/workspace/datasets/upload', {'files': [part('external-cases.csv', CASES_TEXT), part('executed-records.csv', RECORDS_TEXT),
                                                                           part('arm2-cases.csv', ARM2)]}))
        self.ok(self.ann.post(f'{CHECK_URL}/run', {'document': self.doc['id'], 'cases': 'external-cases', 'records': 'executed-records'}))
        self.ok(self.bob.get(f'{CHECK_URL}?document={url_quote(self.doc["id"], safe="")}'))
        new = self.ok(self.ann.post('/api/workspace/documents/upload', part(SPEC_NAME, SPEC_V2.replace('below 15 %', 'below 16 %'))))   # R3.2 changes, R4.1 is gone, R2.3 is renumbered
        self.ok(self.bob.post('/api/workspace/documents/confirm', {'id': new['id'], 'version': new['version']}))
        walked = self.ok(self.bob.get(f'{WALK_URL}?document={url_quote(self.doc["id"], safe="")}'))
        self.assertLessEqual({self.ids['R3.1'], self.ids['R3.3']}, {r['id'] for r in walked['referrers']})   # into the loop from R3.2, each once
        self.assertEqual(len(walked['referrers']), len({r['id'] for r in walked['referrers']}))
        self.ok(self.bob.get(f'{REACH_URL}?document={url_quote(self.doc["id"], safe="")}&cases=arm2-cases'))
        self.assertEqual(self.model.calls, 0)


class LoopUseCheckTests(unittest.TestCase):
    def test_the_use_check_ends_on_loops_and_fails_closed(self):
        from tests.test_rule_items import STATE_NAMES, VOCABULARY
        from ontology_poc_generator import rule_levels
        ids = [f'reqrule:00000000000{n}-a' for n in range(3)]
        def item(n, *more):
            return {'kind': 'state', 'start': None, 'when': refers(*more, how='any', extra=[{**LOW_TANK, 'value': 10 + n}]), 'then': {'ordered': False, 'results': SET_DRY_RUN}, 'links': []}
        loops = {'one': {ids[0]: item(0, ids[0])}, 'two': {ids[0]: item(0, ids[1]), ids[1]: item(1, ids[0])},
                 'three': {ids[0]: item(0, ids[1]), ids[1]: item(1, ids[2]), ids[2]: item(2, ids[0])},
                 'released': {ids[0]: {**item(0), 'kind': 'event', 'when': {'all': [{'form': 'released', 'item': ids[1]}]}},
                              ids[1]: {**item(1), 'kind': 'event', 'when': {'all': [{'form': 'released', 'item': ids[0]}]}}}}
        for name, referred in loops.items():
            for own in referred:
                found = rule_levels.use_check(referred[own], VOCABULARY, STATE_NAMES, referred)
                self.assertIn(found['status'], ('failed', 'passed'), name)
                if name != 'released':   # a reference read through to a loop stays opaque: not counted as passed
                    self.assertEqual(found['status'], 'failed', name)
                    self.assertTrue(any(c.get('problem') == 'not_expanded' for c in found['conditions']), (name, found))
                rule_levels.holds(referred[own], {'tank_level': 5}, VOCABULARY, STATE_NAMES, referred)


class LoopVisibilityTests(LoopCase):
    def test_a_loop_through_an_item_the_reader_may_not_see_is_not_named_to_them(self):
        """R3.1 reads no state map; R3.2 and R3.3 read pump_state_map, which an admin makes visible to ann and bob only: carl may not see them."""
        self.chain(states=None)
        self.store('R3.1', state='checked', when=refers(self.ids['R3.2'], how='any', extra=[LOW_TANK]))
        self.store('R3.2', state='needs_look')
        ids = {u['username']: u['id'] for u in self.ok(self.admin.get('/api/users'))['users']}
        self.ok(self.admin.post('/api/workspace/permissions', {'type': 'pump_state_map', 'visible_to': [ids['ann'], ids['bob']]}))
        hidden = [self.ids['R3.2'], self.ids['R3.3']]
        for item in self.ids.values():   # carl sees none of the loop, as for an item that is not there
            self.assertEqual(self.carl.get(f'{ITEMS_URL}/{url_quote(item, safe="")}')[0], 404)
            self.assertEqual(self.carl.post(f'{ITEMS_URL}/confirm', {'id': item, 'version': 1})[0], 404)
        listed = json.dumps(self.ok(self.carl.get(ITEMS_URL)))
        self.assertFalse([i for i in self.ids.values() if i in listed])
        conn = open_workspace(self.out / 'workspace.sqlite')
        try:
            carl = accounts.get_user(conn, ids['carl'])
            bob = accounts.get_user(conn, ids['bob'])
            loop = [self.ids['R3.1'], self.ids['R3.2'], self.ids['R3.1']]
            with speaking('en'):
                to_carl, to_bob = rule_items.loop_note(conn, carl, loop), rule_items.loop_note(conn, bob, loop)
            with speaking('zh'):
                to_carl_zh = rule_items.loop_note(conn, carl, loop)
        finally:
            conn.close()
        self.assertIn('R3.1 → R3.2 → R3.1', to_bob)
        for said in (to_carl, to_carl_zh):
            self.assertNotIn('R3.2', said)
            self.assertNotIn('R3.1', said)   # not even the part they could see: where the loop runs is itself kept from them
            self.assertFalse([i for i in hidden if i in said])
        self.assertIn('cannot see', to_carl)
        self.assertIn('看不到', to_carl_zh)


if __name__ == '__main__':
    unittest.main()
