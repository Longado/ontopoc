"""A requirement document's new version, clause by clause (B3, P0.5 of Definition A): which numbered clauses changed and how, what that reaches, and only
what is affected goes back for another look.

Walked on the invented dosing-pump controller (tests/fixtures/dosing): spec-v2.md changes exactly four numbered clauses of spec-v1.md, one of each kind:
R2.3 is renumbered R2.4 (renumber only), R4.1 is removed, R11.1 gains a branch in its any-group of three (structural), and R11.2 changes one number
(value only). Its title says "version 2": text outside a numbered clause, reported apart. The fixture is synthetic and proves mechanics only; it says
nothing about real requirement documents.

- A citation stands while its clause anchor (the clause's words, without its number, case or spacing) is in the new version, word for word where it is
  quoted (D22.6, ops/DECISIONS.md). A renumbered clause keeps its citations; a changed or removed one sends back exactly the items that cite it, and what
  reads them; nothing else moves.
- The walk lists the changed clauses, the touched items, the siblings in the same all/any group of a touched item (each flagged: its negative may flip),
  the items that refer or link to a touched one, and the conflict pairs added and removed. It ends with one packet per confirmer, delivered as one notice.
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


class CitationTests(ChangeWalkCase):
    def test_a_renumber_only_version_keeps_every_citation(self):
        self.start()
        self.confirmed_items()
        before = self.states()
        newer = self.new_version(RENUMBER_ONLY)
        self.assertEqual(self.states(), before)   # nothing went back while the new version waits
        walk = self.walk()
        self.assertEqual(kinds(walk), [('renumber', 'R2.3', 'R2.4')])
        self.assertEqual(walk['touched'], [])
        self.ok(self.bob.post('/api/workspace/documents/confirm', {'id': newer['id'], 'version': newer['version']}))
        self.assertEqual(self.states(), before)   # nor once it is confirmed
        item = self.read(self.ids['R2.3'])
        self.assertNotIn('problems', item)   # confirmed: nothing holds it back
        self.assertEqual(self.model.calls, 0)

    def test_a_value_only_change_sends_back_exactly_the_citing_items(self):
        self.start()
        self.confirmed_items()
        before = self.states()
        self.new_version(VALUE_ONLY)
        after = self.states()
        moved = sorted(c for c in CLAUSES if after[c] != before[c])
        self.assertEqual(moved, ['R11.2'])
        self.assertEqual(after['R11.2'], 'needs_look')
        walk = self.walk()
        self.assertEqual(kinds(walk), [('value', 'R11.2', 'R11.2')])
        self.assertEqual([(self.clause_of(t['id']), t['change']) for t in walk['touched']], [('R11.2', 'value')])
        self.confirm('R11.2', status=409)   # its words are gone: cited again before it is confirmed

    def test_a_clause_that_cannot_be_matched_sends_back_what_cites_it(self):
        """D22.6: when anchoring fails (here the clause appears twice in the new version, so it cannot be told which is meant), what cites it goes back."""
        self.start()
        self.confirmed_items()
        before = self.states()
        twice = SPEC.replace('R1.2 When the flow rate', 'R1.1a When start_cmd changes from 0 to 1 while the pump is in Standby, the controller shall enter Priming.\n\nR1.2 When the flow rate')
        self.new_version(twice)
        after = self.states()
        self.assertEqual(sorted(c for c in CLAUSES if after[c] != before[c]), ['R1.1', 'R9.1', 'R9.2'])   # R9.1 uses R1.1 to reach Priming, and R9.2 refers to R9.1: they read it


R1_1 = 'R1.1 When start_cmd changes from 0 to 1 while the pump is in Standby, the controller shall enter Priming.'
EXCEPTION = 'This does not apply while leak_alarm is 1.'
G_SAME_PARAGRAPH = SPEC.replace(R1_1, R1_1 + ' ' + EXCEPTION)   # an exception added after the quoted sentence, in its paragraph
G2_PREAMBLE = SPEC.replace('R1.1 When start_cmd', 'R1.1 The following applies in Maintenance only. When start_cmd')   # a sentence put before it, after its number
G3_NEXT_PARAGRAPH = SPEC.replace(R1_1 + '\n', R1_1 + '\n\n' + EXCEPTION + '\n')   # the exception in the next paragraph, which has no number of its own
EDITED_AND_MOVED = SPEC.replace(R1_1, 'R1.1 When start_cmd changes from 0 to 1 while the pump is in Standby and leak_sensor is 0, the controller shall enter Priming.') \
    + '\nR13 Moved text\n\n' + R1_1.replace('R1.1 ', 'R13.1 ') + '\n'   # R1.1 edited, its old words again under a new number


class LevelTests(ChangeWalkCase):
    """With confirmation in levels (rule_levels, B2): an item the walk sends back loses its level at once, and one whose clause stands keeps it."""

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
        self.assertEqual(self.read(self.ids['R1.1'])['level']['level'], 'confirmed')   # an item whose clause stands is confirmed again with the version


class WholeClauseTests(ChangeWalkCase):
    """A numbered clause runs from its number to the next number or heading: the unnumbered sentences and paragraphs after it are part of it. A citation
    stands only while that whole span, without its number, is the same; a change anywhere in it sends back what cites the clause (review of f90dd486)."""

    def sent_back_with_r1_1(self, text, kind):
        self.start()
        self.confirmed_items()
        before = self.states()
        self.new_version(text)
        after = self.states()
        self.assertEqual(sorted(c for c in CLAUSES if after[c] != before[c]), ['R1.1', 'R9.1', 'R9.2'])   # R9.1 reads R1.1, R9.2 refers to R9.1
        walk = self.walk()
        self.assertIn((kind, 'R1.1', 'R1.1'), kinds(walk))
        self.assertEqual([(self.clause_of(t['id']), t['change']) for t in walk['touched'] if self.clause_of(t['id']) == 'R1.1'], [('R1.1', kind)])
        bob = next(p for p in walk['packets'] if p['person'] == 'Bob')
        self.assertIn('R1.1', [self.clause_of(t['id']) for t in bob['touched']])
        told = [n for n in self.ok(self.bob.get('/api/workspace/notices'))['notices'] if (n.get('definition') or {}).get('kind') == 'document']
        self.assertEqual(len(told), 1)
        self.confirm('R1.1', status=409)
        return walk

    def test_g_a_sentence_added_after_the_quote_in_its_paragraph(self):
        walk = self.sent_back_with_r1_1(G_SAME_PARAGRAPH, 'structural')
        self.assertEqual(kinds(walk), [('structural', 'R1.1', 'R1.1')])

    def test_g2_a_sentence_put_between_the_number_and_the_quote(self):
        walk = self.sent_back_with_r1_1(G2_PREAMBLE, 'structural')
        self.assertEqual(kinds(walk), [('structural', 'R1.1', 'R1.1')])   # not "renumbered R1.1 to nothing" plus an added R1.1

    def test_g3_an_unnumbered_paragraph_added_after_the_clause(self):
        walk = self.sent_back_with_r1_1(G3_NEXT_PARAGRAPH, 'structural')
        self.assertEqual(kinds(walk), [('structural', 'R1.1', 'R1.1')])
        self.assertEqual(walk['other_text'], [])   # the paragraph is part of R1.1, not text apart

    def test_a_clause_still_numbered_but_changed_goes_back_even_when_its_old_words_appear_under_another_number(self):
        """Leader's ruling: a move is followed only when the old number is gone; R1.1 still exists and changed, so it goes back, and the walk says the old
        text now also appears at R13.1."""
        walk = self.sent_back_with_r1_1(EDITED_AND_MOVED, 'structural')
        r1_1 = next(c for c in walk['changes'] if (c['old'] or {}).get('label') == 'R1.1')
        self.assertEqual((r1_1['kind'], r1_1['new']['label'], r1_1['also_at']), ('structural', 'R1.1', ['R13.1']))
        self.assertEqual(walk['touched'][0]['also_at'], ['R13.1'])
        self.assertEqual([(self.clause_of(t['id']), t['change']) for t in walk['touched']], [('R1.1', 'structural'), ('R12.2', 'added')])   # R12.2 is no longer last
        self.assertIn(('added', None, 'R13.1'), kinds(walk))



LIST_LINE = SPEC.replace(R1_1 + '\n', R1_1 + '\n\nExcept while leak_alarm is 1\n')   # a list line without a full stop: no heading, part of R1.1
LIST_DASH = SPEC.replace(R1_1 + '\n', R1_1 + '\n\n- except while leak_alarm is 1\n')


class ListContinuationTests(ChangeWalkCase):
    """A clause ends only at the next number the code can read, never at a guessed heading (recheck of 42d268fa)."""
    sent_back_with_r1_1 = WholeClauseTests.sent_back_with_r1_1

    def test_a_list_line_without_a_full_stop_is_part_of_the_clause(self):
        self.sent_back_with_r1_1(LIST_LINE, 'structural')

    def test_a_dash_list_line_is_part_of_the_clause(self):
        self.sent_back_with_r1_1(LIST_DASH, 'structural')



NUMBER_LIKE = ['IP67 pumps are exempt from this.', 'CO2 above 5 % blocks this.', 'R1.3 overrides this when leak_alarm is 1.', 'R2 does not apply then.']


class NextLabelTests(ChangeWalkCase):
    """Added text that starts with something read as a clause number must not end the cited clause early (third check of 30f9b6e6). A number is read only at
    the start of a paragraph, and a citation stands only while its clause is still followed by the same next clause (by number or words) as before."""

    def goes_back(self, text, kind, also=()):
        self.start()
        self.confirmed_items()
        before = self.states()
        self.new_version(text)
        after = self.states()
        self.assertEqual(sorted(c for c in CLAUSES if after[c] != before[c]), sorted(['R1.1', 'R9.1', 'R9.2', *also]))
        walk = self.walk()
        self.assertEqual([(self.clause_of(t['id']), t['change']) for t in walk['touched'] if self.clause_of(t['id']) == 'R1.1'], [('R1.1', kind)])
        told = [n for n in self.ok(self.bob.get('/api/workspace/notices'))['notices'] if (n.get('definition') or {}).get('kind') == 'document']
        self.assertEqual(len(told), 1)
        self.confirm('R1.1', status=409)

    def test_number_like_text_in_the_same_paragraph(self):
        for added in NUMBER_LIKE:
            with self.subTest(added=added):
                self.goes_back(SPEC.replace(R1_1, R1_1 + ' ' + added), 'structural')

    def test_number_like_text_as_the_next_paragraph(self):
        for added in NUMBER_LIKE:
            with self.subTest(added=added):
                twice = ['R1.3'] if added.startswith('R1.3 ') else []   # the number R1.3 is then there twice: which is meant cannot be told, so it goes back too
                self.goes_back(SPEC.replace(R1_1 + '\n', R1_1 + '\n\n' + added + '\n'), 'added', twice)

def passages_of(markdown: str) -> list[dict]:
    """Passages as a document is read (paragraphs, a Markdown "#" taken off), for the clause functions alone."""
    import re
    paragraphs = [re.sub(r'\s+', ' ', p).strip().lstrip('#').strip() for p in re.split(r'\n\s*\n', markdown) if p.strip('# \n')]
    return [{'id': f'p{n}', 'where': f'paragraph {n}', 'text': t} for n, t in enumerate(paragraphs, start=1)]


LABEL_FORMS = [('DS-1', 'DS-2'), ('REQ-001', 'REQ-002'), ('(a)', '(b)'), ('1)', '2)'), ('§4.2', '§4.3'), ('R1.1:', 'R1.2:'), ('R1.1', 'R1.2'), ('4.2.1', '4.2.2')]
QUOTE = 'the pump shall run'


class LabelFormTests(unittest.TestCase):
    """Every label form the reviewer probed: an exception added as the next paragraph changes the cited clause, so its citation does not stand; a change to
    the next clause of the same form leaves it standing. A cited clause with no readable label stands only while everything up to the next label is unchanged."""

    def held(self, old: str, new: str):
        from ontology_poc_generator import change_walk, rule_items
        before = passages_of(old)
        cited = next(p for p in before if QUOTE in p['text'])
        anchor = rule_items.anchor('document:t', rule_items.clause_of(cited['text'], QUOTE)[0])
        return change_walk.clause_held(before, passages_of(new), 'document:t', anchor, QUOTE)

    def test_an_exception_in_the_next_paragraph_changes_the_clause_in_every_label_form(self):
        for first, second in LABEL_FORMS:
            with self.subTest(label=first):
                old = f'# Pump rules\n\n{first} When start_cmd is 1 {QUOTE}.\n\n{second} When stop_cmd is 1 the pump shall stop.\n'
                self.assertIsNotNone(self.held(old, old))
                excepted = old.replace(f'{QUOTE}.\n', f'{QUOTE}.\n\nThis does not apply while leak_alarm is 1.\n')
                self.assertIsNone(self.held(old, excepted))
                self.assertIsNotNone(self.held(old, old.replace('stop_cmd is 1', 'stop_cmd is 0')))   # the next clause changed, not this one

    def test_a_clause_with_no_readable_label_stands_only_while_all_text_up_to_the_next_label_is_unchanged(self):
        old = f'# Pump rules\n\nWhen start_cmd is 1 {QUOTE}.\n\nThe pump is a dosing pump.\n\nR2.1 When stop_cmd is 1 the pump shall stop.\n'
        self.assertIsNotNone(self.held(old, old))
        self.assertIsNone(self.held(old, old.replace('The pump is a dosing pump.', 'The pump is a dosing pump, except in Maintenance.')))
        self.assertIsNotNone(self.held(old, old.replace('stop_cmd is 1', 'stop_cmd is 0')))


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
        self.assertEqual(sorted((self.clause_of(t['id']), t['change']) for t in walk['touched']), [('R11.1', 'structural'), ('R11.2', 'value'), ('R4.1', 'removed')])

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
        self.assertEqual(sorted(c for c in CLAUSES if after[c] != before[c]), ['R11.1', 'R11.2', 'R4.1', 'R9.1', 'R9.2'])   # the touched ones and what reads them
        walk = self.walk()
        self.assertEqual([(self.clause_of(r['id']), r['via'], self.clause_of(r['of']), r['depth']) for r in walk['referrers']],
                         [('R9.1', 'refers_to', 'R4.1', 1), ('R9.2', 'refers_to', 'R9.1', 2)])
        self.assertEqual([sorted(c['clauses']) for c in walk['conflicts']['removed']], [['R11.2', 'R2.2']])   # mode 3 no longer runs into R2.2
        self.assertEqual(walk['conflicts']['added'], [])
        value = [s for s in walk['siblings'] if s['item'] == self.ids['R11.2']]
        self.assertEqual([(s['path'], s['group'], s['may_flip']) for s in value], [('when.all[1]', 'all', 'negative')])   # flow_sensor_ok is 0, beside the changed mode
        self.assertEqual(walk['counts'], {'changes': 5, 'other_text': 0, 'touched': 3, 'siblings': 4, 'referrers': 2, 'conflicts_added': 0, 'conflicts_removed': 1})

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
        self.assertIn('3 rule items', told['text'])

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
