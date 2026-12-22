"""A requirement document's new version, clause by clause (B3, P0.5 of Definition A): which numbered clauses changed and how, what that reaches, and only
what is affected goes back for another look.

Walked on the invented dosing-pump controller (tests/fixtures/dosing): spec-v2.md changes exactly four numbered clauses of spec-v1.md, one of each kind:
R2.3 is renumbered R2.4 (renumber only), R4.1 is removed, R11.1 gains a branch in its any-group of three (structural), and R11.2 changes one number
(value only). Its title says "version 2": text outside a numbered clause, reported apart. The fixture is synthetic and proves mechanics only; it says
nothing about real requirement documents.

- Every new version sends back every rule item citing the document (D24, ops/DECISIONS.md, which replaces D22.6): whether a citation still stands is not
  decided from the text. The walk labels each sent-back item "clause changed" (its own clause's words changed, or it is gone) or "clause unchanged" (the
  document changed around it, renumbered or not), with also_at when its old words now also appear under another number; changed ones come first.
- Every probe of the four review rounds (sentences and paragraphs added after, before or inside R1.1, number-like text, list lines, a section lead-in, an
  edited heading, every label form) sends the item back, each with its label.
- The walk lists the changed clauses, the sent-back items, the siblings in the same all/any group of a clause-changed item (each flagged: its negative may flip),
  the items that refer or link to a clause-changed one, and the conflict pairs added and removed. It ends with one packet per confirmer, delivered as one notice.
- The items that refer or link to a changed one are followed to the end, however deep (no silent cap): each listed once, at its smallest depth, a cycle
  ending the walk (invented branch-library lending rules, ReferrerDepthTests).
- A change record keeps the old and new clause, who approved the version and which version it is; it is read back after it is written (D-3).
- Walk counts and packets never name an item the reader may not see (D-2). No model is called anywhere."""
import json
import unittest
from pathlib import Path
from urllib.parse import quote as url_quote

from tests.test_rule_items import EN, FIXTURE, ITEMS, ITEMS_URL, SPEC, SPEC_NAME, STATES, DosingCase, part

WALK_URL = '/api/workspace/change-walk'
SPEC_V2 = (FIXTURE / 'spec-v2.md').read_text(encoding='utf-8')
RENUMBER_ONLY = SPEC.replace('R2.3 When dose_mode is 6', 'R2.4 When dose_mode is 6')
VALUE_ONLY = SPEC.replace('R11.2 In dose mode 3 or 5', 'R11.2 In dose mode 1 or 5')
STRUCTURAL_ONLY = SPEC.replace('when leak_sensor is 1, or when the line pressure is above 9 bar', 'when leak_sensor is 1, when the tank level is below 5 %, or when the line pressure is above 9 bar')
ADDS_A_CONFLICT = SPEC.replace('R2.1 In dose modes 1, 5 and 6', 'R2.1 In dose modes 1, 4 and 6')   # mode 4 is also one where R2.2 runs the pump
CLAUSES = [e['clause'] for e in ITEMS]
# The four numbered changes, and the title: "DP-20 dosing-pump controller: ..., version 2" starts with what the walk reads as a clause number of the
# "REQ-001" form (recheck of 42d268fa: unread forms fail toward another look), so the title change is listed as a value change of "DP-20".
V2_KINDS = [('removed', 'R4.1', None), ('renumber', 'R2.3', 'R2.4'), ('structural', 'R11.1', 'R11.1'), ('value', 'DP-20', 'DP-20'), ('value', 'R11.2', 'R11.2')]
CONFIRMABLE = [e['clause'] for e in ITEMS if not e.get('expect_question')]   # R12.2 fits no form: it waits as a question


def blank(body):
    """A body with its times taken out: two workspaces built one after the other differ in nothing else."""
    if isinstance(body, dict):
        return {k: None if k.endswith('_at') else blank(v) for k, v in body.items()}
    if isinstance(body, list):
        return [blank(v) for v in body]
    return body


def kinds(walk: dict) -> list[tuple]:
    return sorted((c['kind'], (c['old'] or {}).get('label'), (c['new'] or {}).get('label')) for c in walk['changes'])


class ChangeWalkCase(DosingCase):
    def confirmed_items(self):
        self.propose_all()
        for clause in CONFIRMABLE:
            self.confirm(clause)

    def new_version(self, text, confirm=False, who=None):
        doc = self.ok((who or self.ann).post('/api/workspace/documents/upload', part(SPEC_NAME, text)))
        if confirm:
            doc = self.ok(self.bob.post('/api/workspace/documents/confirm', {'id': doc['id'], 'version': doc['version']}))
        return doc

    def walk(self, who=None, status=200, document=None, **more):
        return self.ok((who or self.bob).get(f'{WALK_URL}?document={url_quote(document or self.doc["id"], safe="")}', **more), status)

    def history(self, who=None, status=200, **more):
        return self.ok((who or self.bob).get(f'{WALK_URL}/history?document={url_quote(self.doc["id"], safe="")}', **more), status)

    def states(self) -> dict:
        return {c: self.read(self.ids[c])['state'] for c in CLAUSES}

    def clause_of(self, item_id: str) -> str:
        return next(c for c, i in self.ids.items() if i == item_id)


R1_1 = 'R1.1 When start_cmd changes from 0 to 1 while the pump is in Standby, the controller shall enter Priming.'
EXCEPTION = 'This does not apply while leak_alarm is 1.'
NUMBER_LIKE = ['IP67 pumps are exempt from this.', 'CO2 above 5 % blocks this.', 'R1.3 overrides this when leak_alarm is 1.', 'R2 does not apply then.']
# (name, the new version, R1.1's label, the kind of its clause's change): the reviewer's probes, each added around R1.1 in the dosing fixture
PROBES = [
    ('G: a sentence after the quote, in its paragraph', SPEC.replace(R1_1, R1_1 + ' ' + EXCEPTION), 'clause_changed', 'structural'),
    ('G2: a sentence between the number and the quote', SPEC.replace('R1.1 When start_cmd', 'R1.1 The following applies in Maintenance only. When start_cmd'), 'clause_changed', 'structural'),
    ('G3: an unnumbered paragraph after it', SPEC.replace(R1_1 + '\n', R1_1 + '\n\n' + EXCEPTION + '\n'), 'clause_changed', 'structural'),
    ('a list line without a full stop after it', SPEC.replace(R1_1 + '\n', R1_1 + '\n\nExcept while leak_alarm is 1\n'), 'clause_changed', 'structural'),
    ('a dash list line after it', SPEC.replace(R1_1 + '\n', R1_1 + '\n\n- except while leak_alarm is 1\n'), 'clause_changed', 'structural'),
    *[(f'"{t}" in its paragraph', SPEC.replace(R1_1, R1_1 + ' ' + t), 'clause_changed', 'structural') for t in NUMBER_LIKE],
    *[(f'"{t}" as the next paragraph', SPEC.replace(R1_1 + '\n', R1_1 + '\n\n' + t + '\n'), 'clause_unchanged', None) for t in NUMBER_LIKE],
    ('a section lead-in under R1 Start-up', SPEC.replace('R1 Start-up\n', 'R1 Start-up\n\nThe following applies in Maintenance only.\n'), 'clause_unchanged', None),
    ('the heading edited', SPEC.replace('R1 Start-up', 'R1 Start-up (Maintenance mode only)'), 'clause_unchanged', None),
    ('an exception just before it', SPEC.replace(R1_1, 'Except while leak_alarm is 1:\n\n' + R1_1), 'clause_unchanged', None),
    ('R1.1 edited, its old words again as R13.1', SPEC.replace(R1_1, 'R1.1 When start_cmd changes from 0 to 1 while the pump is in Standby and leak_sensor is 0, '
                                                                  'the controller shall enter Priming.') + '\nR13 Moved text\n\n' + R1_1.replace('R1.1 ', 'R13.1 ') + '\n',
     'clause_changed', 'structural'),
]


class SendBackTests(ChangeWalkCase):
    """D24: a new version sends back every item citing the document; the walk says which ones to look at first."""

    def sent_back(self, text):
        self.new_version(text)
        after = self.states()
        self.assertEqual([c for c in CONFIRMABLE if after[c] != 'needs_look'], [])   # every confirmed item went back
        return self.walk()

    def test_a_renumber_only_version_sends_everything_back_each_labelled_unchanged(self):
        self.start()
        self.confirmed_items()
        walk = self.sent_back(RENUMBER_ONLY)
        self.assertEqual(kinds(walk), [('renumber', 'R2.3', 'R2.4')])
        self.assertEqual(sorted(self.clause_of(t['id']) for t in walk['touched']), sorted(CLAUSES))
        self.assertEqual({t['label'] for t in walk['touched']}, {'clause_unchanged'})
        self.assertEqual([t['change'] for t in walk['touched'] if self.clause_of(t['id']) == 'R2.3'], ['renumber'])
        self.assertEqual((walk['siblings'], walk['referrers'], walk['counts']['clause_changed']), ([], [], 0))
        self.confirm('R2.3', status=409)   # confirming again is a person's act: cited again on the new version, then confirmed
        self.assertEqual(self.model.calls, 0)

    def test_a_value_only_change_labels_only_the_citing_item_changed(self):
        self.start()
        self.confirmed_items()
        walk = self.sent_back(VALUE_ONLY)
        self.assertEqual(kinds(walk), [('value', 'R11.2', 'R11.2')])
        self.assertEqual([(self.clause_of(t['id']), t['label'], t['change']) for t in walk['touched'] if t['label'] == 'clause_changed'], [('R11.2', 'clause_changed', 'value')])
        self.assertEqual(walk['touched'][0]['id'], self.ids['R11.2'])   # clause changed first

    def test_every_review_probe_sends_the_item_back_with_its_label(self):
        for name, text, label, change in PROBES:
            with self.subTest(probe=name):
                self.start()
                self.confirmed_items()
                walk = self.sent_back(text)
                r1_1 = next(t for t in walk['touched'] if t['id'] == self.ids['R1.1'])
                self.assertEqual((r1_1['label'], r1_1['change']), (label, change))
                if label == 'clause_changed':
                    self.assertEqual(walk['touched'][0]['label'], 'clause_changed')   # first in the walk
                    bob = next(p for p in walk['packets'] if p['person'] == 'Bob')
                    self.assertEqual(bob['touched'][0]['label'], 'clause_changed')   # and first in the packet
                if name.startswith('R1.1 edited'):
                    self.assertEqual(r1_1['also_at'], ['R13.1'])
                told = [n for n in self.ok(self.bob.get('/api/workspace/notices'))['notices'] if (n.get('definition') or {}).get('kind') == 'document']
                self.assertEqual(len(told), 1)
                self.confirm('R1.1', status=409)
                self.doCleanups()


class LevelTests(ChangeWalkCase):
    """With confirmation in levels (rule_levels, B2): an item a new version sends back loses its level at once."""

    def test_a_structural_change_sends_the_item_back_and_its_level_drops_to_drafted(self):
        self.start()
        self.confirmed_items()
        self.assertEqual(self.read(self.ids['R11.1'])['level']['level'], 'confirmed')
        newer = self.new_version(STRUCTURAL_ONLY)
        item = self.read(self.ids['R11.1'])
        self.assertEqual(item['state'], 'needs_look')
        self.assertEqual((item['level']['own'], item['level']['level']), ('drafted', 'drafted'))   # at once, while the new version waits
        self.ok(self.bob.post('/api/workspace/documents/confirm', {'id': newer['id'], 'version': newer['version']}))
        item = self.read(self.ids['R11.1'])
        self.assertEqual((item['state'], item['level']['own'], item['level']['level']), ('needs_look', 'drafted', 'drafted'))   # still, once it is confirmed
        self.assertEqual(self.read(self.ids['R1.1'])['level']['level'], 'drafted')   # an item whose clause did not change went back too (D24)


LABEL_FORMS = [('DS-1', 'DS-2'), ('REQ-001', 'REQ-002'), ('(a)', '(b)'), ('1)', '2)'), ('§4.2', '§4.3'), ('R1.1:', 'R1.2:'), ('R1.1', 'R1.2'), ('4.2.1', '4.2.2')]
QUOTE = 'the pump shall run'


def passages_of(markdown: str) -> list[dict]:
    """Passages as a document is read (paragraphs, a Markdown "#" taken off), for the clause functions alone."""
    import re
    paragraphs = [re.sub(r'\s+', ' ', p).strip().lstrip('#').strip() for p in re.split(r'\n\s*\n', markdown) if p.strip('# \n')]
    return [{'id': f'p{n}', 'where': f'paragraph {n}', 'text': t} for n, t in enumerate(paragraphs, start=1)]


class LabelFormTests(unittest.TestCase):
    """The walk's label in every label form the reviewer probed (8 forms, 3 cases each): an exception added as the next paragraph changes the clause; a change
    to the next clause, or a renumber of this one, leaves its words unchanged. Labels only: the item goes back in every case (D24)."""

    def label(self, old: str, new: str) -> str:
        from ontology_poc_generator import change_walk, rule_items
        before = passages_of(old)
        cited = next(p for p in before if QUOTE in p['text'])
        anchor = rule_items.anchor('document:t', rule_items.clause_of(cited['text'], QUOTE)[0])
        return change_walk.clause_label(before, passages_of(new), 'document:t', anchor, QUOTE)['label']

    def test_every_label_form(self):
        for first, second in LABEL_FORMS:
            with self.subTest(label=first):
                old = f'# Pump rules\n\n{first} When start_cmd is 1 {QUOTE}.\n\n{second} When stop_cmd is 1 the pump shall stop.\n'
                self.assertEqual(self.label(old, old.replace(f'{QUOTE}.\n', f'{QUOTE}.\n\n{EXCEPTION}\n')), 'clause_changed')
                self.assertEqual(self.label(old, old.replace('stop_cmd is 1', 'stop_cmd is 0')), 'clause_unchanged')
                self.assertEqual(self.label(old, f'# Pump rules\n\nIntro.\n\n' + old.split('\n\n', 1)[1].replace(first, first.replace('1', '7'), 1)), 'clause_unchanged')


def refers(*targets: str, linked: tuple[str, ...] = ()) -> dict:
    """An item's content that refers to each of `targets` (refers_to) and links to each of `linked` (uses), as referrers() reads it."""
    return {'when': {'all': [{'form': 'refers_to', 'item': t} for t in targets]}, 'then': {'ordered': False, 'results': []},
            'links': [{'kind': 'uses', 'to': t} for t in linked]}


def lending_chain(levels: int) -> dict[str, dict]:
    """Invented branch-library lending rules: L0 (the overdue rule, R1.1) and `levels` rules each referring to the one before (R2.1 reads R1.1, R3.1 reads
    R2.1, ...)."""
    items = {'L000': {'clause': 'R1.1', 'when': {'all': []}, 'then': {'ordered': False, 'results': []}, 'links': []}}
    for n in range(1, levels + 1):
        items[f'L{n:03d}'] = {**refers(f'L{n - 1:03d}'), 'clause': f'R{n + 1}.1'}
    return items


class ReferrerDepthTests(unittest.TestCase):
    """The reference walk follows to the end: no silent cap on how deep. Each item once, at its smallest depth, breadth first; an item already listed is
    not followed again, so a cycle ends."""

    def walked(self, touched, items):
        from ontology_poc_generator import change_walk
        return change_walk.referrers(touched, items, lambda i: i)

    def test_a_six_level_chain_is_listed_whole(self):
        reached = self.walked(['L000'], lending_chain(6))
        self.assertEqual([(r['id'], r['of'], r['depth']) for r in reached], [(f'L{n:03d}', f'L{n - 1:03d}', n) for n in range(1, 7)])
        self.assertEqual([r['clause'] for r in reached], [f'R{n + 1}.1' for n in range(1, 7)])

    def test_a_thirty_level_chain_is_listed_whole(self):
        reached = self.walked(['L000'], lending_chain(30))
        self.assertEqual([(r['id'], r['depth']) for r in reached], [(f'L{n:03d}', n) for n in range(1, 31)])

    def test_a_cycle_ends_the_walk_and_each_item_is_listed_once(self):
        """R1.1 changed; the renewal rule reads it, the fee rule reads the renewal rule and the waiver rule, and the waiver rule reads the fee rule back."""
        items = {'overdue': {'clause': 'R1.1', **refers('waiver')}, 'renewal': {'clause': 'R2.1', **refers('overdue')},
                 'fee': {'clause': 'R3.1', **refers('renewal', 'waiver')}, 'waiver': {'clause': 'R4.1', **refers('fee', 'overdue')}}
        reached = self.walked(['overdue'], items)
        self.assertEqual(sorted((r['id'], r['of'], r['depth']) for r in reached), [('fee', 'renewal', 2), ('renewal', 'overdue', 1), ('waiver', 'overdue', 1)])
        self.assertEqual(len({r['id'] for r in reached}), len(reached))
        self.assertNotIn('overdue', [r['id'] for r in reached])   # the changed item itself is not its own referrer

    def test_a_diamond_lists_an_item_once_at_its_smaller_depth(self):
        """The hold rule is reached twice: straight from the changed rule (depth 1) and through the reminder and notice rules (depth 3). It is listed once,
        at depth 1, whichever path the order meets first."""
        items = {'a-overdue': {'clause': 'R1.1', **refers()}, 'b-reminder': {'clause': 'R2.1', **refers('a-overdue')},
                 'c-notice': {'clause': 'R3.1', **refers(linked=('b-reminder',))}, 'd-hold': {'clause': 'R4.1', **refers('c-notice', 'a-overdue')}}
        reached = self.walked(['a-overdue'], items)
        self.assertEqual([(r['id'], r['of'], r['via'], r['depth']) for r in reached],
                         [('b-reminder', 'a-overdue', 'refers_to', 1), ('d-hold', 'a-overdue', 'refers_to', 1), ('c-notice', 'b-reminder', 'uses', 2)])


class WalkTests(ChangeWalkCase):
    def test_the_diff_finds_four_changes_of_four_kinds(self):
        self.start()
        self.confirmed_items()
        self.new_version(SPEC_V2)
        walk = self.walk()
        self.assertEqual(kinds(walk), V2_KINDS)
        self.assertEqual(walk['other_text'], [])   # the title is read as clause "DP-20" (V2_KINDS); the introduction did not change
        self.assertEqual((walk['from']['n'], walk['to']['n']), (1, 2))
        self.assertTrue(walk['anchored'])
        changed = [(self.clause_of(t['id']), t['label'], t['change']) for t in walk['touched'] if t['label'] == 'clause_changed']
        self.assertEqual(changed, [('R4.1', 'clause_changed', 'removed'), ('R11.1', 'clause_changed', 'structural'), ('R11.2', 'clause_changed', 'value')])
        self.assertEqual([t['label'] for t in walk['touched']][:3], ['clause_changed'] * 3)   # first, in the document's order
        self.assertEqual(sorted(self.clause_of(t['id']) for t in walk['touched']), sorted(CLAUSES))   # every item citing the document went back (D24)

    def test_a_structural_change_flags_every_sibling_negative(self):
        self.start()
        self.confirmed_items()
        self.new_version(STRUCTURAL_ONLY)
        walk = self.walk(headers=EN)
        self.assertEqual(kinds(walk), [('structural', 'R11.1', 'R11.1')])
        siblings = [s for s in walk['siblings'] if s['item'] == self.ids['R11.1']]
        self.assertEqual([s['path'] for s in siblings], ['when.any[0]', 'when.any[1]', 'when.any[2]'])   # every branch, though none of their words changed
        self.assertEqual({(s['group'], s['may_flip']) for s in siblings}, {('any', 'negative')})
        said = [s['says'] for s in siblings]
        self.assertEqual(said, ['flow_sensor_ok is 0', 'leak_sensor is 1', 'line_pressure > 9 bar'])
        self.assertEqual(len(walk['siblings']), 3)

    def test_the_walk_reaches_referrers_and_conflict_pairs(self):
        self.start()
        self.confirmed_items()
        before = self.states()
        self.new_version(SPEC_V2)
        after = self.states()
        self.assertEqual(sorted(c for c in CLAUSES if after[c] != before[c]), sorted(CONFIRMABLE))   # everything citing it (D24)
        walk = self.walk()
        self.assertEqual([(self.clause_of(r['id']), r['via'], self.clause_of(r['of']), r['depth']) for r in walk['referrers']],
                         [('R9.1', 'refers_to', 'R4.1', 1), ('R9.2', 'released', 'R9.1', 2)])
        self.assertEqual([sorted(c['clauses']) for c in walk['conflicts']['removed']], [['R11.2', 'R2.2']])   # mode 3 no longer runs into R2.2
        self.assertEqual(walk['conflicts']['added'], [])
        value = [s for s in walk['siblings'] if s['item'] == self.ids['R11.2']]
        self.assertEqual([(s['path'], s['group'], s['may_flip']) for s in value], [('when.all[1]', 'all', 'negative')])   # flow_sensor_ok is 0, beside the changed mode
        self.assertEqual(walk['counts'], {'changes': 5, 'other_text': 0, 'touched': len(CLAUSES), 'clause_changed': 3, 'siblings': 4, 'referrers': 2, 'conflicts_added': 0, 'conflicts_removed': 1,
                                          'copies': 0, 'copy_check_not_run': 2})

    def test_a_value_change_can_add_a_conflict_pair(self):
        self.start()
        self.confirmed_items()
        self.new_version(ADDS_A_CONFLICT)
        walk = self.walk()
        self.assertEqual([sorted(c['clauses']) for c in walk['conflicts']['added']], [['R2.1', 'R2.2']])
        self.assertEqual(walk['conflicts']['removed'], [])
        self.assertTrue(all(c['projected'] for c in walk['conflicts']['added']))   # read as if only the number changed: a person reads it again

    def test_the_packet_equals_the_walk(self):
        self.start()
        self.confirmed_items()
        self.new_version(SPEC_V2)
        walk = self.walk()
        packets = {p['person']: p for p in walk['packets']}
        self.assertEqual(len(packets), len(walk['packets']))   # one per confirmer
        self.assertLessEqual({'Bob', 'Carl'}, set(packets))
        self.assertNotIn('Ann', packets)   # Ann put every item forward, so she confirms none of them
        for name in packets:   # every builder here may see and confirm every item: each packet is the whole walk
            for key in ('touched', 'siblings', 'referrers', 'conflicts'):
                self.assertEqual(packets[name][key], walk[key], (name, key))
        for who, count in ((self.bob, 1), (self.carl, 1), (self.ann, 0)):
            told = [n for n in self.ok(who.get('/api/workspace/notices'))['notices'] if (n.get('definition') or {}).get('kind') == 'document']
            self.assertEqual(len(told), count, who)
        told = next(n for n in self.ok(self.bob.get('/api/workspace/notices', headers=EN))['notices'] if (n.get('definition') or {}).get('kind') == 'document')
        self.assertIn(SPEC_NAME, told['text'])
        self.assertIn(f'{len(CLAUSES)} rule items were sent back for another look, 3 of them with their clause changed', told['text'])

    def test_the_notice_says_to_look_around_an_unchanged_clause_before_confirming_again(self):
        """D24: an item whose clause text is unchanged goes back because the document changed around it; the notice says to look there first (#147)."""
        self.start()
        self.confirmed_items()
        self.new_version(SPEC_V2)
        for headers, said in ((EN, 'the document changed around it (check what changed around it before confirming again)'),
                              ({'Accept-Language': 'zh'}, '文档在它周围变了，再次确认前先看它周围改了什么')):
            told = next(n for n in self.ok(self.bob.get('/api/workspace/notices', headers=headers))['notices'] if (n.get('definition') or {}).get('kind') == 'document')
            self.assertIn(said, told['text'])

    def test_a_document_with_one_version_has_nothing_to_walk(self):
        self.start()
        walk = self.walk()
        self.assertEqual((walk['changes'], walk['touched'], walk['packets'], walk['from']), ([], [], [], None))
        self.walk(document='document:0000000000000000', status=404)

    def test_a_preview_on_a_copy_writes_nothing(self):
        self.start()
        self.confirmed_items()
        before = self.states()
        doc = self.ok(self.bob.get(f'/api/workspace/documents/{url_quote(self.doc["id"], safe="")}'))
        preview = self.ok(self.ann.post(WALK_URL, part(SPEC_NAME, SPEC_V2)))
        self.assertTrue(preview['preview'])
        self.assertEqual(kinds(preview), V2_KINDS)
        self.assertEqual(self.states(), before)
        self.assertEqual(self.ok(self.bob.get(f'/api/workspace/documents/{url_quote(self.doc["id"], safe="")}'))['version'], doc['version'])
        self.assertEqual(self.ok(self.bob.get('/api/workspace/notices'))['notices'], [])
        self.assertEqual(self.vera.post(WALK_URL, part(SPEC_NAME, SPEC_V2))[0], 403)   # a builder's preview
        self.new_version(SPEC_V2)
        walk = self.walk(who=self.ann)
        for key in ('changes', 'other_text', 'touched', 'siblings', 'referrers', 'conflicts', 'counts', 'packets'):
            self.assertEqual(preview[key], walk[key], key)   # the preview is the walk the upload then makes

    def test_no_model_is_called_and_the_modules_ask_none(self):
        self.start()
        self.confirmed_items()
        self.new_version(SPEC_V2, confirm=True)
        self.walk()
        self.history()
        self.assertEqual(self.model.calls, 0)
        from ontology_poc_generator import change_walk
        source = Path(change_walk.__file__).read_text(encoding='utf-8')
        for door in ('ask_model', 'model_gateway', 'agent_harness', 'workspace_llm', 'complete_json'):
            self.assertNotIn(door, source)


class HistoryTests(ChangeWalkCase):
    def test_a_change_record_keeps_old_and_new_clause_approver_and_version(self):
        self.start()
        self.confirmed_items()
        self.new_version(SPEC_V2)
        self.assertEqual(self.history()['records'], [])   # nothing is recorded before the version is approved
        waiting = self.ok(self.bob.get(f'/api/workspace/documents/{url_quote(self.doc["id"], safe="")}'))
        approved = self.ok(self.carl.post('/api/workspace/documents/confirm', {'id': waiting['id'], 'version': waiting['version']}))
        records = [r for r in self.history()['records'] if (r['old'] or {}).get('label') or (r['new'] or {}).get('label')]   # the numbered clauses
        self.assertEqual(sorted((r['kind'], (r['old'] or {}).get('label'), (r['new'] or {}).get('label')) for r in records),
                         V2_KINDS)
        for r in records:
            self.assertEqual((r['approved_by'], r['version'], r['from_n'], r['to_n']), ('Carl', approved['version'], 1, 2))
        value = next(r for r in records if r['kind'] == 'value' and r['old']['label'] == 'R11.2')
        self.assertIn('dose mode 3 or 5', value['old']['text'])
        self.assertIn('dose mode 1 or 5', value['new']['text'])
        removed = next(r for r in records if r['kind'] == 'removed')
        self.assertIsNone(removed['new'])
        self.assertIn('above 8 bar', removed['old']['text'])
        # once the version is approved, the walk is the last recorded change, with what it still reaches
        self.assertEqual(kinds(self.walk()), V2_KINDS)


class WalkAccessTests(ChangeWalkCase):
    """D-2: what a reader is served of a walk, its counts and its packets is the same whether or not the workspace holds a rule item on a document kept
    from them. The variant adds, on a builders-only document, a confirmed item that disagrees with R11.2 (so the change removes that conflict pair)."""

    HIDDEN_QUOTE = 'In dose mode 3 the pump run command shall be 1 even without flow'

    def build(self, hidden: bool) -> dict:
        self.start()
        self.confirmed_items()
        if hidden:
            other = self.put_doc(f'# Service notes\n\n{self.HIDDEN_QUOTE}.\n', 'service-notes.md', builders_only=True)
            body = self.ok(self.ann.post(ITEMS_URL, {'document': other['id'], 'passage': self.passage(self.HIDDEN_QUOTE, other), 'quote': self.HIDDEN_QUOTE,
                                                     'vocabulary': 'term', 'states': STATES, 'suffix': 'h', 'kind': 'state',
                                                     'when': {'all': [{'form': 'value', 'term': 'dose_mode', 'equals': '3'}]},
                                                     'then': [{'form': 'set', 'term': 'pump_run_cmd', 'to': '1'}]}))
            self.ids['hidden'] = body['id']
            self.confirm('hidden')
        self.new_version(SPEC_V2)
        seen = {'bob waiting': self.walk()}
        seen['vera waiting'] = self.vera.get(f'{WALK_URL}?document={url_quote(self.doc["id"], safe="")}')
        waiting = self.ok(self.bob.get(f'/api/workspace/documents/{url_quote(self.doc["id"], safe="")}'))
        self.ok(self.carl.post('/api/workspace/documents/confirm', {'id': waiting['id'], 'version': waiting['version']}))
        for headers in ({}, EN):
            seen[f'vera {headers}'] = self.walk(who=self.vera, headers=headers)
            seen[f'vera history {headers}'] = self.history(who=self.vera, headers=headers)
        return seen

    def test_walk_counts_and_packets_do_not_reveal_an_item_on_a_document_the_reader_may_not_read(self):
        plain = self.build(hidden=False)
        self.doCleanups()
        hidden = self.build(hidden=True)
        hidden_id = self.ids['hidden']
        self.assertIn(hidden_id, json.dumps(hidden['bob waiting']))   # a builder reads every document: the pair is in their walk
        self.assertEqual(plain['vera waiting'][0], 404)   # the new version waits: a viewer reads no waiting document
        self.assertEqual(hidden['vera waiting'], plain['vera waiting'])
        for key in [k for k in plain if k.startswith('vera ') and k != 'vera waiting']:
            self.assertEqual(blank(hidden[key]), blank(plain[key]), key)
            self.assertNotIn(hidden_id, json.dumps(hidden[key]))
            self.assertNotIn('service-notes.md', json.dumps(hidden[key]))


# --- the copy check (retest card, build 1) ------------------------------------------------------------------------------------------------------------------
# Invented: a greenhouse climate controller. "Climate definitions" D1.1 says heat stress is an air temperature above 32 °C; version 2 makes it 30. A rule that
# restates 32 on air_temp with no reference to D1.1 "may copy" its old value: listed after the referrers, with its state as it is (D24: a copy is pointed at,
# never sent back; the Lead's decision of 2026-12-22).

def th(term: str, op: str, value) -> dict:
    return {'form': 'threshold', 'term': term, 'op': op, 'value': value}


UNITS = {'air_temp': '°C', 'soil_temp': '°C', 'line_pressure': 'kPa', 'humidity': '%'}
D1_1 = 'Heat stress holds when the air temperature is above 32 °C'
D1_1_CHANGE = {'kind': 'value', 'old': {'label': 'D1.1', 'text': f'D1.1 {D1_1}.'}, 'new': {'label': 'D1.1', 'text': f'D1.1 {D1_1.replace("32", "30")}.'}}


def unit_of(content: dict, term: str):
    return UNITS.get(term)


def climate_rule(clause: str, when, quote: str = 'The fan command shall be 1 in the house', vocabulary: str = 'climate_term', document: str = 'document:rules') -> dict:
    return {'clause': clause, 'document': document, 'vocabulary': vocabulary, 'quote': quote, 'kind': 'state', 'when': when,
            'then': {'ordered': False, 'results': [{'form': 'set', 'term': 'fan_cmd', 'to': '1'}]}, 'links': []}


SOURCE = climate_rule('D1.1', {'all': [th('air_temp', 'gt', 32)]}, D1_1, document='document:defs')


class CopyCheckTests(unittest.TestCase):
    """copy_sources() and copies(): pure functions, no I/O and no model. A copy is the same vocabulary and term, the same old number compared as a number under
    any comparison, with no reference; off-by-one, derived numbers, another term or vocabulary and time bounds are not flagged (Lead decision C)."""

    def sources(self, pairs):
        from ontology_poc_generator import change_walk
        return change_walk.copy_sources(pairs, unit_of)

    def flagged(self, candidates: dict, skip=()):
        from ontology_poc_generator import change_walk
        sources, not_run = self.sources([('d1', SOURCE, D1_1_CHANGE)])
        self.assertEqual(not_run, [])
        listed, more, _ = change_walk.copy_listing(change_walk.copies(sources, {'d1': SOURCE, **candidates}, {'d1', *skip}, lambda i: i), lambda i: i)
        self.assertEqual(more, 0)
        return listed

    def test_a_value_change_on_a_threshold_is_one_source(self):
        self.assertEqual(self.sources([('d1', SOURCE, D1_1_CHANGE)]),
                         ([{'item': 'd1', 'clause': 'D1.1', 'label': 'D1.1', 'vocabulary': 'climate_term', 'term': 'air_temp', 'unit': '°C', 'op': 'gt',
                            'old': 32, 'new': 30, 'path': 'when.all[0].value'}], []))

    def test_the_greenhouse_examples_that_are_flagged_with_their_tier_and_flags(self):
        found = self.flagged({
            'a-normal': climate_rule('V9.1', {'all': [th('air_temp', 'le', 32)]}, 'Normal climate holds in the house'),
            'b-seedlings': climate_rule('V4.1', {'all': [th('air_temp', 'le', 32)]}, 'For seedlings the shade command shall be 0 while the air temperature is at most 32 °C'),
            'c-fan': climate_rule('V8.1', {'all': [th('air_temp', 'gt', 32)]}, 'The fan command shall be 1 in hot air'),
            'd-alarm': climate_rule('V3.1', {'all': [th('air_temp', 'gt', 32)]}, 'The alarm panel shall show heat stress per D1.1 while the air temperature is above 32 °C'),
        })
        self.assertEqual([(c['id'], c['tier'], c['names_clause'], c['states_number']) for c in found],
                         [('d-alarm', 1, True, True), ('c-fan', 2, False, False), ('a-normal', 3, False, False), ('b-seedlings', 3, False, True)])   # tier, then order
        self.assertEqual(found[0], {'id': 'd-alarm', 'clause': 'V3.1', 'document': 'document:rules', 'term': 'air_temp', 'unit': '°C', 'op': 'gt', 'old': 32,
                                    'path': 'when.all[0].value', 'tier': 1, 'names_clause': True, 'states_number': True,
                                    'of': [{'item': 'd1', 'clause': 'D1.1', 'op': 'gt', 'new': 30, 'tier': 1}], 'of_more': 0})
        self.assertEqual((found[3]['op'], found[3]['of'][0]['op'], found[3]['of'][0]['tier']), ('le', 'gt', 3))

    def test_the_greenhouse_examples_that_are_not_flagged(self):
        refers_and_restates = climate_rule('V2.1', {'all': [{'form': 'refers_to', 'item': 'd1'}, th('air_temp', 'gt', 32)]}, 'When heat stress (D1.1) holds the vents open')
        self.assertEqual([c['id'] for c in self.flagged({'v2': refers_and_restates})], ['v2'])   # it holds the number: only being reached leaves it out
        self.assertEqual(self.flagged({'v2': refers_and_restates}, skip={'v2'}), [])   # the walk's skip: it is reached by reference
        self.assertEqual(self.flagged({
            'new-value': climate_rule('V7.1', {'all': [th('air_temp', 'gt', 30)]}),
            'other-term': climate_rule('V5.1', {'all': [th('soil_temp', 'gt', 32)]}),
            'off-by-one': climate_rule('V9.2', {'all': [th('air_temp', 'lt', 33)]}),
            'derived': climate_rule('V6.1', {'all': [th('air_temp', 'gt', 35)]}),
            'doubled': climate_rule('V6.2', {'all': [th('air_temp', 'gt', 64)]}),
            'other-vocabulary': climate_rule('V9.3', {'all': [th('air_temp', 'gt', 32)]}, vocabulary='term'),
            'time-bound': climate_rule('V9.4', {'all': [{'form': 'duration', 'of': th('soil_temp', 'gt', 20), 'at_least': {'value': 32, 'unit': 's'}}]}),
            'no-form': {**climate_rule('V9.5', None), 'then': None},
        }), [])

    def test_every_comparison_on_the_old_number_is_flagged_and_one_off_is_not(self):
        from ontology_poc_generator import rule_items
        for op in rule_items.OPS:
            with self.subTest(op=op):
                self.assertEqual([(c['op'], c['tier']) for c in self.flagged({'x': climate_rule('V9.1', {'all': [th('air_temp', op, 32)]})})], [(op, 2 if op == 'gt' else 3)])
                for near in (31, 33, 32.5):
                    self.assertEqual(self.flagged({'x': climate_rule('V9.1', {'all': [th('air_temp', op, near)]})}), [], near)

    def test_the_number_is_compared_as_a_number(self):
        self.assertEqual([c['id'] for c in self.flagged({'x': climate_rule('V9.1', {'all': [th('air_temp', 'gt', 32.0)]})})], ['x'])

    def test_a_threshold_anywhere_in_the_condition_is_read(self):
        found = self.flagged({
            'a-any': climate_rule('V9.1', {'any': [{'form': 'value', 'term': 'vent_cmd', 'equals': '1'}, th('air_temp', 'ge', 32)]}),
            'b-not': climate_rule('V9.2', {'all': [{'form': 'not', 'of': th('air_temp', 'gt', 32)}]}),
            'c-duration': climate_rule('V9.3', {'all': [{'form': 'duration', 'of': th('air_temp', 'gt', 32), 'at_least': {'value': 5, 'unit': 'min'}}]}),
            'd-nested': climate_rule('V9.4', {'any': [{'all': [{'form': 'value', 'term': 'vent_cmd', 'equals': '0'}, th('air_temp', 'lt', 32)]}]}),
        })
        self.assertEqual(sorted((c['id'], c['path']) for c in found),
                         [('a-any', 'when.any[1].value'), ('b-not', 'when.all[0].of.value'), ('c-duration', 'when.all[0].of.value'), ('d-nested', 'when.any[0].all[1].value')])

    def test_the_clause_is_named_only_as_a_whole_token(self):
        for quote, named in (('Heat stress per D1.1 holds here', True), ('Heat stress per D1.1.', True), ('Heat stress per D1.10 holds here', False),
                             ('Heat stress per D1.1.2 holds here', False), ('Heat stress per XD1.1 holds here', False)):
            with self.subTest(quote=quote):
                [found] = self.flagged({'x': climate_rule('V9.1', {'all': [th('air_temp', 'gt', 32)]}, quote)})
                self.assertEqual((found['names_clause'], found['tier']), (named, 1 if named else 2))

    def test_the_check_says_when_it_did_not_run_and_never_guesses(self):
        two_fields = climate_rule('D1.1', {'all': [th('air_temp', 'gt', 32), th('soil_temp', 'gt', 32)]}, D1_1, document='document:defs')
        modes = {'kind': 'value', 'old': {'label': 'D2.1', 'text': 'D2.1 In house modes 3 or 5 the fan command shall be 1.'},
                 'new': {'label': 'D2.1', 'text': 'D2.1 In house modes 1 or 5 the fan command shall be 1.'}}
        value_set = {**climate_rule('D2.1', {'all': [{'form': 'value_set', 'term': 'house_mode', 'one_of': ['3', '5']}]}), 'document': 'document:defs'}
        unread = {'kind': 'value', 'old': {'label': 'D9.1', 'text': 'D9.1 Night holds when the light level is below 20 lx.'},
                  'new': {'label': 'D9.1', 'text': 'D9.1 Night holds when the light level is below 25 lx.'}}
        self.assertEqual(self.sources([('d1', two_fields, D1_1_CHANGE)]), ([], [{'clause': 'D1.1', 'why': 'not_certain'}]))   # the old number in two fields
        self.assertEqual(self.sources([('d2', value_set, modes)]), ([], [{'clause': 'D2.1', 'why': 'not_a_threshold'}]))   # a code, not a threshold
        self.assertEqual(self.sources([(None, None, unread)]), ([], [{'clause': 'D9.1', 'why': 'no_item'}]))   # no item reads it: the term is unknown
        self.assertEqual(self.sources([(None, None, unread), ('d2', value_set, modes)])[1], [{'clause': 'D9.1', 'why': 'no_item'}, {'clause': 'D2.1', 'why': 'not_a_threshold'}])

    def change(self, label, old, new, where='paragraph 4'):
        return {'kind': 'value', 'old': {'label': label, 'text': f'{label} {old}' if label else old, 'where': where},
                'new': {'label': label, 'text': f'{label} {new}' if label else new, 'where': where}}

    def test_a_signed_number_a_separator_or_a_clock_time_is_not_read_as_a_number(self):
        """The walk reads numbers without their sign, and "1,012" or "17:00" as two numbers (_NUMBER): the copy check then says it did not run, never names a
        term whose number did not change (the review's two probes, a decimal comma and a clock time)."""
        from ontology_poc_generator import change_walk
        probes = [
            ('a sign', 'Frost holds when the air temperature is below -5 °C while the line pressure is above 5 kPa.', ('-5', '-8'),
             {'all': [th('air_temp', 'lt', -5), th('line_pressure', 'gt', 5)]}),
            ('a thousands separator', 'Storm holds when the line pressure is above 1,012 kPa and the soil temperature is above 12 °C.', ('1,012', '1,015'),
             {'all': [th('line_pressure', 'gt', 1012), th('soil_temp', 'gt', 12)]}),
            ('a decimal comma', 'Heat stress holds when the air temperature is above 32,5 °C.', ('32,5', '30,5'), {'all': [th('air_temp', 'gt', 32.5)]}),
            ('a clock time', 'Night holds after 17:00 when the air temperature is below 12 °C.', ('17:00', '18:00'), {'all': [th('air_temp', 'lt', 12)]}),
            ('a plus sign', 'Drift holds when the soil temperature is +4 °C above the air temperature of 20 °C.', ('+4', '+6'), {'all': [th('soil_temp', 'gt', 4)]}),
            # round 2 of the review: a dash used as the minus sign, and a space as the thousands separator
            ('an en dash as minus', 'Frost holds when the air temperature is below \u20135 °C while the line pressure is above 5 kPa.', ('\u20135', '\u20138'),
             {'all': [th('air_temp', 'lt', -5), th('line_pressure', 'gt', 5)]}),
            ('a hyphen sign U+2010', 'Frost holds when the air temperature is below \u20105 °C while the line pressure is above 5 kPa.', ('\u20105', '\u20108'),
             {'all': [th('air_temp', 'lt', -5), th('line_pressure', 'gt', 5)]}),
            ('a space as thousands separator', 'Storm holds when the line pressure is above 1 012 kPa and the soil temperature is above 12 °C.', ('1 012', '1 015'),
             {'all': [th('line_pressure', 'gt', 1012), th('soil_temp', 'gt', 12)]}),
            ('a grouped number at the end of a sentence', 'Storm holds when the soil temperature is above 12 °C and the line pressure is above 1 012.', ('1 012.', '1 015.'),
             {'all': [th('soil_temp', 'gt', 12), th('line_pressure', 'gt', 1012)]}),
            ('a grouped number with decimals', 'Storm holds when the soil temperature is above 12.5 °C and the line pressure is above 1 012.5 kPa.', ('1 012.5', '1 015.5'),
             {'all': [th('soil_temp', 'gt', 12.5), th('line_pressure', 'gt', 1012.5)]}),
            ('a narrow no-break space as thousands separator','Storm holds when the line pressure is above 1\u202f012 kPa and the soil temperature is above 12 °C.',
             ('1\u202f012', '1\u202f015'), {'all': [th('line_pressure', 'gt', 1012), th('soil_temp', 'gt', 12)]}),
        ]
        for name, text, (was, now), when in probes:
            with self.subTest(probe=name):
                item = climate_rule('D1.1', when, text.split(' when')[0], document='document:defs')
                sources, not_run = self.sources([('d1', item, self.change('D1.1', text, text.replace(was, now)))])
                self.assertEqual((sources, not_run), ([], [{'clause': 'D1.1', 'why': 'not_certain'}]))
                self.assertEqual(change_walk.copies(sources, {'d1': item, 'x': climate_rule('V1.1', {'all': [th('line_pressure', 'ge', 5)]})}, {'d1'}, lambda i: i), [])
        # a hyphen inside a clause number ("DS-1", "per DS-2") is no sign: the check still runs
        sources, not_run = self.sources([('d1', SOURCE, self.change('DS-1', f'{D1_1} (see DS-2).', f'{D1_1.replace("32", "30")} (see DS-2).'))])
        self.assertEqual(([(s['term'], s['old'], s['new']) for s in sources], not_run), ([('air_temp', 32, 30)], []))
        # nor is an en dash in a clause number or a range ("DS\u20131", "5\u201310 minutes"): the check still runs
        for tail in (' (see DS\u20132).', ' for 5\u201310 minutes.'):
            with self.subTest(tail=tail):
                sources, not_run = self.sources([('d1', SOURCE, self.change('DS-1', f'{D1_1}{tail}', f'{D1_1.replace("32", "30")}{tail}'))])
                self.assertEqual(([(s['term'], s['old'], s['new']) for s in sources], not_run), ([('air_temp', 32, 30)], []))

    def test_a_threshold_that_cannot_be_read_is_skipped_never_raised(self):
        from ontology_poc_generator import change_walk
        sources, _ = self.sources([('d1', SOURCE, D1_1_CHANGE)])
        broken = {'x': climate_rule('V9.1', {'all': [{'form': 'threshold', 'term': 'air_temp', 'value': 32}]}),
                  'y': climate_rule('V9.2', {'all': [{'form': 'threshold', 'op': 'gt', 'value': 32}]}),
                  'z': climate_rule('V9.3', {'all': [th('air_temp', 'gt', 'warm')]}),
                  'w': climate_rule('V9.4', {'all': [{'form': 'threshold', 'term': 'air_temp', 'op': ['gt'], 'value': 32}]}),   # an op that is no string
                  'v': climate_rule('V9.5', {'all': [{'form': 'threshold', 'term': 'air_temp', 'op': {'gt': 1}, 'value': 32}]})}
        self.assertEqual(change_walk.copies(sources, {'d1': SOURCE, **broken}, {'d1'}, lambda i: i), [])
        no_op = climate_rule('D1.1', {'all': [{'form': 'threshold', 'term': 'air_temp', 'value': 32}]}, D1_1, document='document:defs')
        self.assertEqual(self.sources([('d1', no_op, D1_1_CHANGE)]), ([], [{'clause': 'D1.1', 'why': 'not_certain'}]))

    def test_a_copy_of_two_numbers_of_one_item_is_listed_once_per_number(self):
        from ontology_poc_generator import change_walk
        text = 'Heat stress holds when the air temperature is above 32 °C and the humidity is above 80 %.'
        item = climate_rule('D4.1', {'all': [th('air_temp', 'gt', 32), th('humidity', 'gt', 80)]}, text[:-1], document='document:defs')
        sources, not_run = self.sources([('d4', item, self.change('D4.1', text, text.replace('32', '30').replace('80', '85')))])
        self.assertEqual(([(s['term'], s['old'], s['new']) for s in sources], not_run), ([('air_temp', 32, 30), ('humidity', 80, 85)], []))
        both = climate_rule('V9.1', {'all': [th('air_temp', 'gt', 32), th('humidity', 'ge', 80)]})
        found = change_walk.copy_listing(change_walk.copies(sources, {'d4': item, 'x': both}, {'d4'}, lambda i: i), lambda i: i)[0]
        self.assertEqual([(c['id'], c['of'][0]['item'], c['term'], c['old'], c['path']) for c in found],
                         [('x', 'd4', 'air_temp', 32, 'when.all[0].value'), ('x', 'd4', 'humidity', 80, 'when.all[1].value')])
        self.assertEqual(change_walk.copy_count(found), 1)   # the walk's count says items (the screen's words), so one item copying two numbers is one

    def test_a_change_outside_numbered_clauses_is_not_run_and_says_so(self):
        text = 'Heat stress holds when the air temperature is above 32 °C.'
        item = climate_rule(None, {'all': [th('air_temp', 'gt', 32)]}, text[:-1], document='document:defs')
        sources, not_run = self.sources([('d0', item, self.change(None, text, text.replace('32', '30'), where='paragraph 2'))])
        self.assertEqual((sources, not_run), ([], [{'clause': 'paragraph 2', 'why': 'not_numbered'}]))   # never a clause None

    def test_a_signed_number_in_the_quote_is_not_the_old_number(self):
        from ontology_poc_generator import change_walk
        sources, _ = self.sources([('d1', SOURCE, D1_1_CHANGE)])
        [found] = change_walk.copies(sources, {'d1': SOURCE, 'x': climate_rule('V9.1', {'all': [th('air_temp', 'gt', 32)]}, 'Unless the air is at -32 °C the fan runs')},
                                     {'d1'}, lambda i: i)
        self.assertFalse(found['states_number'])

    def test_one_entry_per_copy_item_and_old_number_lists_its_source_clauses(self):
        from ontology_poc_generator import change_walk
        other = climate_rule('D5.1', {'all': [th('air_temp', 'ge', 32)]}, 'House two is hot when the air temperature is at least 32 °C', document='document:defs')
        change = {'kind': 'value', 'old': {'label': 'D5.1', 'text': 'D5.1 House two is hot when the air temperature is at least 32 °C.'},
                  'new': {'label': 'D5.1', 'text': 'D5.1 House two is hot when the air temperature is at least 31 °C.'}}
        sources, _ = self.sources([('d1', SOURCE, D1_1_CHANGE), ('d5', other, change)])
        candidate = climate_rule('V9.1', {'all': [th('air_temp', 'ge', 32)]}, 'The fan runs per D1.1 when the air temperature is at least 32 °C')
        [found] = change_walk.copy_listing(change_walk.copies(sources, {'d1': SOURCE, 'd5': other, 'x': candidate}, {'d1', 'd5'}, lambda i: i), lambda i: i)[0]
        self.assertEqual(found['of'], [{'item': 'd1', 'clause': 'D1.1', 'op': 'gt', 'new': 30, 'tier': 1}, {'item': 'd5', 'clause': 'D5.1', 'op': 'ge', 'new': 31, 'tier': 2}])
        self.assertEqual((found['tier'], found['names_clause'], found['of_more']), (1, True, 0))

    def test_a_large_copy_list_is_capped_with_an_honest_count_of_the_rest(self):
        """The security review's size (F1): 300 items citing changed clauses on air_temp 32 and 2,000 rules restating 32, which used to give 600,000 entries.
        Now one entry per rule and old number: at most COPIES_LISTED listed, each naming at most COPY_SOURCES_LISTED clauses, with the rest counted. A reader
        who sees only some sources gets only those, and a rule whose every source is kept from them is neither listed nor counted."""
        import json as _json
        from ontology_poc_generator import change_walk
        pairs, contents = [], {}
        for n in range(300):
            label = f'D{n + 1}.1'
            contents[f's{n:03d}'] = climate_rule(label, {'all': [th('air_temp', 'gt', 32)]}, 'Heat stress holds when the air temperature is above 32 °C', document='document:defs')
            pairs.append((f's{n:03d}', contents[f's{n:03d}'], {'kind': 'value', 'old': {'label': label, 'text': f'{label} {D1_1}.'},
                                                               'new': {'label': label, 'text': f'{label} {D1_1.replace("32", "30")}.'}}))
        contents['h'] = climate_rule('D999.1', {'all': [th('air_temp', 'gt', 33)]}, 'Kept heat holds when the air temperature is above 33 °C', document='document:kept')
        pairs.append(('h', contents['h'], {'kind': 'value', 'old': {'label': 'D999.1', 'text': 'D999.1 Kept heat holds when the air temperature is above 33 °C.'},
                                           'new': {'label': 'D999.1', 'text': 'D999.1 Kept heat holds when the air temperature is above 34 °C.'}}))
        sources, not_run = self.sources(pairs)
        self.assertEqual((len(sources), not_run), (301, []))
        rules = {f'c{n:04d}': climate_rule(f'V{n}.1', {'all': [th('air_temp', 'gt', 32)]}) for n in range(2000)}
        kept = {f'k{n:04d}': climate_rule(f'W{n}.1', {'all': [th('air_temp', 'gt', 33)]}) for n in range(100)}   # copies of the hidden item only
        order = lambda i: i
        found = change_walk.copies(sources, {**contents, **rules, **kept}, set(contents), order)
        self.assertEqual(len(found), 2100)   # one per rule and old number, not one per rule and source
        listed, more, items = change_walk.copy_listing(found, order)
        self.assertEqual((len(listed), more, items), (change_walk.COPIES_LISTED, 2100 - change_walk.COPIES_LISTED, 2100))
        self.assertEqual({(len(c['of']), c['of_more']) for c in listed if c['old'] == 32}, {(change_walk.COPY_SOURCES_LISTED, 300 - change_walk.COPY_SOURCES_LISTED)})
        self.assertLess(len(_json.dumps(listed)), 200_000)
        # a reader who sees one source and every rule but the hidden item's copies' source
        seen = {'s007'}
        mine = set(rules) | set(kept)
        listed, more, items = change_walk.copy_listing(found, order, mine=mine, seen=seen)
        self.assertEqual((len(listed), more, items), (change_walk.COPIES_LISTED, 2000 - change_walk.COPIES_LISTED, 2000))
        self.assertEqual({(tuple(o['item'] for o in c['of']), c['of_more']) for c in listed}, {(('s007',), 0)})
        shown = _json.dumps(listed)
        for hidden in ('"h"', 'D999.1', 's006', 'k0000'):
            self.assertNotIn(hidden, shown)
        self.assertEqual({c['old'] for c in listed}, {32})
        alone = change_walk.copies([s for s in sources if s['item'] != 'h'], {**contents, **rules}, set(contents), order)   # as if the hidden item and its copies were not there
        self.assertEqual(change_walk.copy_listing(alone, order, mine=set(rules), seen=seen), (listed, more, items))
        # only the rules they may confirm, and the cap per packet
        listed, more, items = change_walk.copy_listing(found, order, mine={'c0001', 'c0002', 'k0001'}, seen=seen)
        self.assertEqual(([c['id'] for c in listed], more, items), (['c0001', 'c0002'], 0, 2))

    def test_the_functions_read_nothing_and_ask_no_model(self):
        import inspect
        from ontology_poc_generator import change_walk
        for fn in (change_walk.copy_sources, change_walk.copies, change_walk.copy_listing):
            source = inspect.getsource(fn)
            for door in ('conn', 'execute', 'element_row', 'open(', 'model'):
                self.assertNotIn(door, source, (fn.__name__, door))


CLIMATE_TERMS = ('term,kind,values,unit,description\n'
                 'air_temp,input,-40..60,°C,Air temperature in the house\n'
                 'line_pressure,input,0..2000,kPa,Line pressure of the misting pump\n'
                 'soil_temp,input,0..60,°C,Soil temperature in the beds\n'
                 + ''.join(f'{t},output,0|1,,{d}\n' for t, d in (('heat_flag', 'Heat stress flag'), ('cold_flag', 'Cold stress flag'), ('vent_cmd', 'Vent command'),
                                                                 ('alarm_cmd', 'Alarm panel lamp'), ('shade_cmd', 'Shade screen command'), ('mist_cmd', 'Misting command'),
                                                                 ('heater_cmd', 'Soil heater command'), ('horn_cmd', 'Alarm horn'), ('fan_cmd', 'Fan command'))))
DEFS_NAME, RULES_NAME = 'climate-definitions.md', 'climate-rules.md'
D1_2 = 'Cold stress holds when the air temperature is below 6 °C'
D3_1 = 'In the propagation house the misting command shall be 1 while the air temperature is above 32 °C'
DEFS = ('# Climate definitions\n\nThis document is invented for tests: a greenhouse climate controller. Every clause is its own paragraph and starts with its '
        f'number.\n\nD1 Climate states\n\nD1.1 {D1_1}.\n\nD1.2 {D1_2}.\n\nD3 Houses\n\nD3.1 {D3_1}.\n')
DEFS_V2 = DEFS.replace(D1_1, D1_1.replace('32', '30'))
V_QUOTES = {
    'V2.1': 'When heat stress (D1.1) holds, the vent command shall be 1',
    'V3.1': 'The alarm panel shall show heat stress per D1.1 while the air temperature is above 32 °C',
    'V4.1': 'For seedlings the shade command shall be 0 while the air temperature is at most 32 °C',
    'V5.1': 'The soil heater command shall be 0 while the soil temperature is above 32 °C',
    'V6.1': 'The alarm horn shall be 1 while the air temperature is above 35 °C',
    'V7.1': 'The vent command shall be 1 while the air temperature is above 30 °C',
    'V8.1': 'The fan command shall be 1 while the air temperature is above 32 °C',
}
RULES = '# Climate rules\n\nThis document is invented for tests. Every clause is its own paragraph and starts with its number.\n\n' + ''.join(f'{c} {q}.\n\n' for c, q in V_QUOTES.items())


def sets(term: str, to: str) -> list[dict]:
    return [{'form': 'set', 'term': term, 'to': to}]


# (clause, document, quote, when, then); Carl puts V3.1 and V4.1 forward, Ann the rest, Bob confirms them all
CLIMATE_ITEMS = [
    ('D1.1', 'defs', D1_1, {'all': [th('air_temp', 'gt', 32)]}, sets('heat_flag', '1')),
    ('D1.2', 'defs', D1_2, {'all': [th('air_temp', 'lt', 6)]}, sets('cold_flag', '1')),
    ('D3.1', 'defs', D3_1, {'all': [th('air_temp', 'gt', 32)]}, sets('mist_cmd', '1')),   # a copy in the same document
    ('V2.1', 'rules', V_QUOTES['V2.1'], {'all': [{'form': 'refers_to', 'item': '@D1.1'}]}, sets('vent_cmd', '1')),   # refers: reached, not a copy
    ('V3.1', 'rules', V_QUOTES['V3.1'], {'all': [th('air_temp', 'gt', 32)]}, sets('alarm_cmd', '1')),   # names D1.1 but holds the number
    ('V4.1', 'rules', V_QUOTES['V4.1'], {'all': [th('air_temp', 'le', 32)]}, sets('shade_cmd', '0')),   # the complement
    ('V5.1', 'rules', V_QUOTES['V5.1'], {'all': [th('soil_temp', 'gt', 32)]}, sets('heater_cmd', '0')),   # another term
    ('V6.1', 'rules', V_QUOTES['V6.1'], {'all': [th('air_temp', 'gt', 35)]}, sets('horn_cmd', '1')),   # its own number
    ('V7.1', 'rules', V_QUOTES['V7.1'], {'all': [th('air_temp', 'gt', 30)]}, sets('vent_cmd', '1')),   # already the new value
]
HIDDEN_COPY = ('V8.1', 'rules', V_QUOTES['V8.1'], {'all': [th('air_temp', 'gt', 32)]}, sets('fan_cmd', '1'))
COPY_SENTENCE = {'en': 'of your items may copy an old value of a changed clause, with no reference between them: check each.',
                 'zh': '条条目可能照抄了改动条款的旧值，二者之间没有引用：请逐条核对。'}
ZH = {'Accept-Language': 'zh'}
# Bob's notice for the dosing walk of spec-v2.md, as it was before the copy check: a walk with no copies keeps it byte for byte
DOSING_NOTICE = {
    'en': '"dosing-spec.md" has a new version: 5 numbered clauses changed. For you: 27 rule items were sent back for another look, 3 of them with their clause '
          'changed (look at these first), the rest with their clause unchanged and the document changed around it (check what changed around it before confirming '
          'again); 4 conditions whose negative may flip, 2 items refer or link to a changed one, conflict pairs +0 / -1.',
    'zh': '《dosing-spec.md》有了新版本：5 条编号条款改了。和你有关的：27 条规则条目退回再看，其中 3 条引用的条款改了（先看这些），其余条款原文没变、文档在它周围变了，'
          '再次确认前先看它周围改了什么；4 个条件的反例可能翻转，2 条条目引用或链接到改了的条目，冲突对新增 0、消失 1。'}


class CopyWalkCase(ChangeWalkCase):
    def climate(self, hidden_copy=False, hidden_source=False, rule=False):
        """The dosing basis, the climate vocabulary (Bob confirms it), both climate documents confirmed and every climate item confirmed by Bob. hidden_copy:
        also V8.1, which reads the state map; hidden_source: D1.1 reads the state map; rule: a row rule keeps the state map's rows from Carl (Ann and Bob see
        every row), so Carl may not see an item that reads it."""
        from tests.test_rule_items import confirm_type, filled
        self.start()
        self.ok(self.ann.post('/api/workspace/datasets/upload', {'files': [part('climate-terms.csv', CLIMATE_TERMS)]}))
        self.ok(self.ann.post('/api/workspace/types', {'english_name': 'climate_term', 'name': 'Climate term', 'dataset': 'climate-terms', 'key': ['term'],
                                                      'properties': [{'column': c} for c in ('term', 'kind', 'values', 'unit', 'description')]}))
        confirm_type(self.bob, 'climate_term')
        self.docs = {'defs': self.put_doc(DEFS, DEFS_NAME), 'rules': self.put_doc(RULES, RULES_NAME)}
        for clause, where, quote, when, then in CLIMATE_ITEMS + ([HIDDEN_COPY] if hidden_copy else []):
            reads_states = (hidden_copy and clause == 'V8.1') or (hidden_source and clause == 'D1.1')
            body = {'document': self.docs[where]['id'], 'passage': self.passage(quote, self.docs[where]), 'quote': quote, 'suffix': 'a', 'vocabulary': 'climate_term',
                    'kind': 'state', 'when': filled(when, self.ids), 'then': then, **({'states': STATES} if reads_states else {})}
            self.ids[clause] = self.ok((self.carl if clause in ('V3.1', 'V4.1') else self.ann).post(ITEMS_URL, body))['id']
            self.confirm(clause)
        if rule:
            users = {u['username']: u['id'] for u in self.ok(self.admin.get('/api/users'))['users']}
            rules = [{'column': 'state_id', 'value': 'S0', 'user_ids': [users['carl']]}, {'column': '', 'value': '', 'user_ids': [users['ann'], users['bob']]}]
            self.ok(self.admin.post('/api/workspace/row-rules', {'type': 'pump_state_map', 'rules': rules}))

    def defs_v2(self):
        return self.ok(self.ann.post('/api/workspace/documents/upload', part(DEFS_NAME, DEFS_V2)))

    def defs_walk(self, who=None, **more):
        return self.walk(who=who, document=self.docs['defs']['id'], **more)

    def climate_states(self) -> dict:
        return {c: self.read(i)['state'] for c, i in self.ids.items()}

    def told(self, who, headers=EN) -> list[str]:
        return [n['text'] for n in self.ok(who.get('/api/workspace/notices', headers=headers))['notices'] if (n.get('definition') or {}).get('kind') == 'document']

    def copied(self, entries) -> list[tuple]:
        return [(self.clause_of(c['id']), c['tier']) for c in entries]


class CopyWalkTests(CopyWalkCase):
    """The copy check in the walk: what may copy the old value of a changed clause, with no reference, in this document and in others."""

    def test_a_copy_in_another_document_is_listed_and_stays_confirmed(self):
        self.climate()
        self.defs_v2()
        walk = self.defs_walk()
        self.assertEqual(kinds(walk), [('value', 'D1.1', 'D1.1')])
        self.assertEqual(self.copied(walk['copies']), [('V3.1', 1), ('D3.1', 2), ('V4.1', 3)])   # after the referrers, in tiers
        self.assertEqual([(self.clause_of(r['id']), r['depth']) for r in walk['referrers']], [('V2.1', 1)])   # reached by reference, so not a copy
        rules = {'id': self.docs['rules']['id'], 'name': RULES_NAME}
        self.assertEqual(walk['copies'][0], {'id': self.ids['V3.1'], 'clause': 'V3.1', 'document': rules, 'term': 'air_temp', 'unit': '°C', 'op': 'gt', 'old': 32,
                                             'path': 'when.all[0].value', 'tier': 1, 'names_clause': True, 'states_number': True,
                                             'of': [{'item': self.ids['D1.1'], 'clause': 'D1.1', 'op': 'gt', 'new': 30, 'tier': 1}], 'of_more': 0, 'state': 'confirmed'})
        self.assertEqual((walk['copies'][2]['op'], walk['copies'][2]['of'][0]['op'], walk['copies'][2]['document'], walk['copies'][2]['state']), ('le', 'gt', rules, 'confirmed'))
        self.assertEqual(walk['copies_more'], 0)
        states = self.climate_states()
        self.assertEqual((states['V3.1'], states['V4.1']), ('confirmed', 'confirmed'))   # listed, not sent back
        self.assertEqual([c['state'] for c in walk['copies']], [states[self.clause_of(c['id'])] for c in walk['copies']])
        self.assertEqual(walk['copy_check_not_run'], [])
        self.assertEqual((walk['counts']['copies'], walk['counts']['copy_check_not_run']), (3, 0))
        self.assertEqual(list(walk['counts'])[-2:], ['copies', 'copy_check_not_run'])   # after the counts there were
        self.assertEqual(self.model.calls, 0)

    def test_a_copy_in_the_same_document_is_listed_with_its_state_unchanged(self):
        self.climate()
        self.defs_v2()
        walk = self.defs_walk()
        same = next(c for c in walk['copies'] if c['id'] == self.ids['D3.1'])
        self.assertEqual((same['document'], same['tier'], same['names_clause'], same['states_number'], same['op'], same['of'][0]['op']),
                         ({'id': self.docs['defs']['id'], 'name': DEFS_NAME}, 2, False, True, 'gt', 'gt'))
        self.assertEqual(same['state'], 'needs_look')   # sent back by D24 like every item citing the document: the copy check only places it
        self.assertEqual(self.read(self.ids['D3.1'])['state'], 'needs_look')
        self.assertNotIn(self.ids['D1.2'], [c['id'] for c in walk['copies']])

    def test_the_copy_check_changes_no_items_state(self):
        """D24: item states after the upload are the same with and without the copy check."""
        from unittest import mock
        from ontology_poc_generator import change_walk
        self.climate()
        self.defs_v2()
        self.assertEqual(len(self.defs_walk()['copies']), 3)
        checked = self.climate_states()
        self.doCleanups()
        self.climate()
        with mock.patch.object(change_walk, 'copies', return_value=[]):
            self.defs_v2()
            self.assertEqual(self.defs_walk()['copies'], [])
        self.assertEqual(self.climate_states(), checked)
        self.assertEqual([checked[c] for c in ('V3.1', 'V4.1', 'D1.1', 'D3.1')], ['confirmed', 'confirmed', 'needs_look', 'needs_look'])

    def test_the_confirmer_of_a_copy_is_told_and_a_packet_of_copies_only_is_sent(self):
        self.climate()
        self.defs_v2()
        packets = {p['person']: p for p in self.defs_walk()['packets']}
        self.assertEqual(self.copied(packets['Bob']['copies']), [('V3.1', 1), ('D3.1', 2), ('V4.1', 3)])
        self.assertEqual(self.copied(packets['Carl']['copies']), [('D3.1', 2)])   # Carl put V3.1 and V4.1 forward: not his to confirm
        ann = packets['Ann']   # she put forward everything else: her packet holds only the copies Carl put forward
        self.assertEqual((ann['touched'], ann['siblings'], ann['referrers'], ann['conflicts']), ([], [], [], {'added': [], 'removed': []}))
        self.assertEqual(self.copied(ann['copies']), [('V3.1', 1), ('V4.1', 3)])
        for lang, headers in (('en', EN), ('zh', ZH)):
            [text] = self.told(self.ann, headers)
            self.assertTrue(text.endswith(('2 ' if lang == 'en' else '你有 2 ') + COPY_SENTENCE[lang]), text)
            [text] = self.told(self.carl, headers)
            self.assertTrue(text.endswith(('1 ' if lang == 'en' else '你有 1 ') + COPY_SENTENCE[lang]), text)
            self.assertEqual(text.count(COPY_SENTENCE[lang]), 1)

    def test_a_reader_who_may_not_see_the_definition_gets_no_copy_line(self):
        self.climate(hidden_source=True, rule=True)
        self.defs_v2()
        carl = self.defs_walk(who=self.carl)
        self.assertEqual((carl['copies'], carl['counts']['copies']), ([], 0))
        self.assertEqual(carl['copy_check_not_run'], [{'clause': 'D1.1', 'why': 'no_item'}])   # as if no item read D1.1: nothing of the kept one shows
        self.assertNotIn(self.ids['D1.1'], json.dumps(carl))
        bob = self.defs_walk()
        self.assertEqual(self.copied(bob['copies']), [('V3.1', 1), ('D3.1', 2), ('V4.1', 3)])
        packets = {p['person']: p for p in bob['packets']}
        self.assertEqual(packets['Carl']['copies'], [])   # he confirms D3.1 but may not see D1.1, the item it may copy
        self.assertEqual(self.copied(packets['Ann']['copies']), [('V3.1', 1), ('V4.1', 3)])
        self.assertTrue(all(COPY_SENTENCE['en'] not in t for t in self.told(self.carl)))
        self.assertTrue(any(COPY_SENTENCE['en'] in t for t in self.told(self.bob)))

    def test_a_copy_kept_from_the_reader_is_neither_listed_nor_counted(self):
        def run(hidden_copy):
            self.climate(hidden_copy=hidden_copy, rule=True)
            self.defs_v2()
            seen = {'carl': self.defs_walk(who=self.carl), 'carl told': self.told(self.carl), 'bob': self.defs_walk()}
            hidden = self.ids.get('V8.1')
            self.doCleanups()
            return seen, hidden
        plain, _ = run(False)
        kept, hidden_id = run(True)
        self.assertIn(hidden_id, [c['id'] for c in kept['bob']['copies']])   # Bob sees every row: the copy is in his walk
        self.assertEqual(blank(kept['carl']), blank(plain['carl']))   # Carl's walk, counts and packets are the same as with no such item
        self.assertNotIn(hidden_id, json.dumps(kept['carl']))
        self.assertEqual(kept['carl told'], plain['carl told'])

    def test_the_adjudicated_dosing_walk_flags_no_copy_and_keeps_its_notice(self):
        """The fixture with the adjudicated cases (27 items, spec-v2.md): thresholds only, so nothing is flagged (the architect measured 0 false flags). Its
        two value changes are the title, read as clause DP-20, which no item reads, and R11.2, a dose-mode code."""
        self.start()
        self.confirmed_items()
        self.new_version(SPEC_V2)
        walk = self.walk()
        self.assertEqual(walk['copies'], [])
        self.assertEqual(walk['copy_check_not_run'], [{'clause': 'DP-20', 'why': 'no_item'}, {'clause': 'R11.2', 'why': 'not_a_threshold'}])
        self.assertEqual((walk['counts']['copies'], walk['counts']['copy_check_not_run']), (0, 2))
        self.assertTrue(walk['packets'])
        self.assertEqual([p['copies'] for p in walk['packets']], [[] for _ in walk['packets']])
        for who in (self.bob, self.carl):
            self.assertEqual(self.told(who, EN), [DOSING_NOTICE['en']])   # byte for byte
            self.assertEqual(self.told(who, ZH), [DOSING_NOTICE['zh']])

    def test_the_walk_and_each_packet_list_at_most_the_cap_and_count_the_rest(self):
        """With the cap set to 1: the walk lists one copy and counts 2 more; counts.copies stays 3; each packet lists one of its own and counts the rest; the notice
        counts every one of the person's items. A reader kept from a copy gets the same list, count and notice as with no such copy."""
        from unittest import mock
        from ontology_poc_generator import change_walk

        def run(hidden_copy):
            self.climate(hidden_copy=hidden_copy, rule=True)
            with mock.patch.object(change_walk, 'COPIES_LISTED', 1):
                self.defs_v2()
                seen = {'bob': self.defs_walk(), 'carl': self.defs_walk(who=self.carl), 'ann told': self.told(self.ann), 'carl told': self.told(self.carl)}
            hidden = self.ids.get('V8.1')
            self.doCleanups()
            return seen, hidden
        plain, _ = run(False)
        bob = plain['bob']
        self.assertEqual((self.copied(bob['copies']), bob['copies_more'], bob['counts']['copies']), ([('V3.1', 1)], 2, 3))
        packets = {p['person']: p for p in bob['packets']}
        self.assertEqual((self.copied(packets['Bob']['copies']), packets['Bob']['copies_more']), ([('V3.1', 1)], 2))
        self.assertEqual((self.copied(packets['Ann']['copies']), packets['Ann']['copies_more']), ([('V3.1', 1)], 1))
        self.assertEqual((len(packets['Carl']['copies']), packets['Carl']['copies_more']), (1, 0))
        [text] = plain['ann told']
        self.assertTrue(text.endswith('2 ' + COPY_SENTENCE['en']), text)   # both of her items, though one is listed
        kept, hidden_id = run(True)
        self.assertEqual(kept['bob']['counts']['copies'], 4)
        self.assertEqual(kept['bob']['copies_more'], 3)
        self.assertEqual(blank(kept['carl']), blank(plain['carl']))   # Carl may not see V8.1: nothing listed, counted or more
        self.assertEqual(kept['carl told'], plain['carl told'])
        self.assertNotIn(hidden_id, json.dumps(kept['carl']))

    def test_a_signed_clause_makes_no_false_copy_and_no_notice(self):
        """The review's end-to-end probe: frost at -5 °C beside a line pressure of 5 kPa; -5 becomes -8. Nothing is listed for the pressure, nobody is told of
        a copy, and the walk says the copy check did not run for D1.1."""
        self.climate()
        frost = 'Frost holds when the air temperature is below -5 °C while the line pressure is above 5 kPa'
        pump = 'The misting pump shall be 0 while the line pressure is at least 5 kPa'
        text = f'# Frost definitions\n\nInvented for tests.\n\nD1.1 {frost}.\n\nD2.1 {pump}.\n\nD3.1 The fan command shall be 1 while the air temperature is below -5 °C.\n'
        doc = self.put_doc(text, 'frost-definitions.md')
        for clause, quote, when in (('F1', frost, {'all': [th('air_temp', 'lt', -5), th('line_pressure', 'gt', 5)]}),
                                    ('F2', pump, {'all': [th('line_pressure', 'ge', 5)]}),
                                    ('F3', 'The fan command shall be 1 while the air temperature is below -5 °C', {'all': [th('air_temp', 'lt', -5)]})):
            body = {'document': doc['id'], 'passage': self.passage(quote, doc), 'quote': quote, 'suffix': 'a', 'vocabulary': 'climate_term', 'kind': 'state',
                    'when': when, 'then': sets('fan_cmd', '1')}
            self.ids[clause] = self.ok(self.ann.post(ITEMS_URL, body))['id']
            self.confirm(clause)
        self.ok(self.ann.post('/api/workspace/documents/upload', part('frost-definitions.md', text.replace(frost, frost.replace('-5', '-8')))))
        walk = self.walk(document=doc['id'])
        self.assertEqual(kinds(walk), [('value', 'D1.1', 'D1.1')])
        self.assertEqual((walk['copies'], walk['copy_check_not_run']), ([], [{'clause': 'D1.1', 'why': 'not_certain'}]))
        for who in (self.ann, self.bob, self.carl):
            for lang, headers in (('en', EN), ('zh', ZH)):
                self.assertTrue(all(COPY_SENTENCE[lang] not in t for t in self.told(who, headers)))

    def test_a_document_with_one_version_has_empty_copy_lists(self):
        self.start()
        walk = self.walk()
        self.assertEqual((walk['copies'], walk['copy_check_not_run'], walk['counts']['copies'], walk['counts']['copy_check_not_run']), ([], [], 0, 0))


if __name__ == '__main__':
    unittest.main()
