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
    """The reference walk follows to the end: no silent cap on how deep. Each item once, at its smallest depth, breadth first; a cycle ends it."""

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
        self.assertEqual(walk['counts'], {'changes': 5, 'other_text': 0, 'touched': len(CLAUSES), 'clause_changed': 3, 'siblings': 4, 'referrers': 2, 'conflicts_added': 0, 'conflicts_removed': 1})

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


if __name__ == '__main__':
    unittest.main()
