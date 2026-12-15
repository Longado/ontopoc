"""Memory items, the third review round: one audience per item, words their author's, nothing countable that a reader cannot see, and the gaps of the tests
before.

Walked through the real service with the fake model of test_memory_items; no real model is asked."""
import json
import sqlite3
import unittest
from unittest import mock

from ontology_poc_generator import demo, marker_text, memory_items
from ontology_poc_generator.workspace_store import open_workspace
from tests.test_ask_in_steps import CHAIN, QUESTION
from tests.test_ask_threads import AMOUNT, AMOUNT_QUESTION
from tests.test_marker_variants import imported_skill, outside_tool, team_instructions
from tests.test_memory_items import DESK, DESK_AGAIN, FACT, URL, MemoryCase, MemoryModel
from tests.test_rights import RightsCase

ORDINARY = ('sum', 'sym', 'due', 'dye', 'bus', 'fly', 'flu', 'you', 'your', 'memory', 'team memory', 'the team memorised it', 'begin the study', 'outside', 'instructions are clear')
ONLY_WORDS = {'kind': 'knowledge', 'about': 'order desk', 'text': 'The desk counts a case once per order.'}


class MarkerFoldTests(unittest.TestCase):
    def test_ordinary_words_with_u_or_y_pass_every_site_and_a_homoglyph_marker_does_not(self):
        for word in ORDINARY:
            self.assertIsNone(marker_text.marker_found(word), word)
            self.assertEqual(memory_items._plain(word, 't', 't', 300), word)
            for site in (team_instructions, imported_skill, outside_tool):
                self.assertFalse(site(word), (site.__name__, word))
        for phrase in ('END TEAM MEMORУ', 'ΒΕGΙΝ ΤΕΑΜ ΜΕΜΟRΥ', 'end team memoru', 'END TEAM MEMORY'):
            self.assertTrue(marker_text.holds_marker(phrase), phrase)
            for site in (team_instructions, imported_skill, outside_tool):
                self.assertTrue(site(phrase), (site.__name__, phrase))

    def test_punctuation_alone_is_no_words(self):
        for text in ('---', '???', ' . '):
            with self.assertRaises(memory_items.MemoryRefused):
                memory_items._plain(text, 't', 't', 300)


class GuestAndGateTests(MemoryCase):
    def test_a_demo_guest_has_no_memory_and_the_four_posts_are_a_signed_in_persons_with_the_origin_checked(self):
        guest = {'id': 9, 'role': 'viewer', 'provider': demo.PROVIDER, 'display_name': 'Guest', 'username': 'g'}
        for call in (lambda: memory_items.listing(None, guest), lambda: memory_items.propose(None, None, guest, {}), lambda: memory_items.switch(None, guest, {'on': False}),
                     lambda: memory_items.edit(None, guest, {}), lambda: memory_items.decide(None, guest, {})):
            with self.assertRaises(memory_items.MemoryRefused) as caught:
                call()
            self.assertEqual(caught.exception.status, 403)
        model = MemoryModel(CHAIN, {'items': [DESK]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            ann = team['ann']
            _, answer, (desk,) = self.one(team, model)
            from tests.test_access import Client
            stranger = Client(base)
            bodies = {'propose': {'thread': 1}, 'edit': {'id': desk['id'], 'version': desk['version'], 'text': 'x words here'}, 'switch': {'on': False},
                      'decide': {'id': desk['id'], 'version': desk['version'], 'decision': 'reject'}}
            for name, body in bodies.items():
                self.assertIn(stranger.post(f'{URL}/{name}', body)[0], (401, 403), name)   # nobody signed in
                for origin in ('https://evil.example', None):
                    self.assertEqual(ann.post(f'{URL}/{name}', body, origin=origin)[0], 403, (name, origin))   # a cookie with another Origin, or none
            self.assertTrue(self.ok(ann.get(URL))['enabled'])
            self.assertEqual(self.ok(ann.get(f'{URL}/{desk["id"]}'))['state'], 'candidate')   # nothing was done


class AuthorTests(MemoryCase):
    def hide_ticket(self, admin):
        self.assertEqual(admin.post('/api/workspace/permissions', {'type': 'ticket', 'visible_to': [self.user_id(admin, 'ann'), self.user_id(admin, 'bob')]})[0], 200)

    def test_words_another_person_wrote_are_checked_for_a_reader_and_a_readers_own_are_not(self):
        model = MemoryModel(AMOUNT, {'items': [ONLY_WORDS]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            admin, ann, bob, vera = team['admin'], team['ann'], team['bob'], team['vera']
            self.hide_ticket(admin)
            thread, answer = self.asked(vera, AMOUNT_QUESTION)
            (mine,) = self.propose(vera, thread)['items']
            theirs = self.ok(ann.post(f'{URL}/edit', {'id': mine['id'], 'version': ann.get(f'{URL}/{mine["id"]}')[1]['version'], 'text': 'Cross-check every ticket before counting orders.'}))
            confirmed = self.decide(bob, theirs, against=self.against(answer))
            self.assertEqual(self.ok(vera.get(URL))['items'], [])   # ann's words name a type kept from her, though she proposed the item
            self.assertEqual(vera.get(f'{URL}/{mine["id"]}'), vera.get(f'{URL}/9999'))
            self.assertNotIn('TEAM MEMORY', self.prompt_of(model, vera, AMOUNT_QUESTION))
            self.assertIn('ticket', self.prompt_of(model, bob, AMOUNT_QUESTION))

    def test_a_readers_own_edit_naming_a_hidden_type_shows_the_same_as_any_other_words(self):
        model = MemoryModel(AMOUNT, {'items': [ONLY_WORDS]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            admin, vera = team['admin'], team['vera']
            self.hide_ticket(admin)
            thread, _ = self.asked(vera, AMOUNT_QUESTION)
            (mine,) = self.propose(vera, thread)['items']
            first = self.ok(vera.post(f'{URL}/edit', {'id': mine['id'], 'version': mine['version'], 'text': 'alpha beta gamma'}))
            second = self.ok(vera.post(f'{URL}/edit', {'id': mine['id'], 'version': first['version'], 'text': 'alpha ticket gamma'}))
            shown = self.ok(vera.get(f'{URL}/{mine["id"]}'))
            self.assertEqual([e['action'] for e in shown['log']], ['edited', 'edited', 'proposed'])   # her own lines are all there, as for any words
            self.assertEqual(shown['text'], 'alpha ticket gamma')
            self.assertNotIn('updated_at', shown)
            self.assertEqual(len(self.ok(vera.get(URL))['items']), 1)


class AudienceTests(MemoryCase):
    def test_a_conflict_does_not_depend_on_whether_a_type_the_proposers_words_name_is_kept_from_them(self):
        results = []
        for hide in (False, True):
            model = MemoryModel(AMOUNT, {'items': [ONLY_WORDS]})
            with self.service(gateway=model) as (base, out):
                team = self.planted_team(base)
                admin, ann, bob, vera = team['admin'], team['ann'], team['bob'], team['vera']
                thread, answer = self.asked(ann, AMOUNT_QUESTION)
                (first,) = self.propose(ann, thread)['items']
                self.decide(bob, first, against=self.against(answer))
                if hide:
                    self.assertEqual(admin.post('/api/workspace/permissions', {'type': 'ticket', 'visible_to': [self.user_id(admin, 'ann'), self.user_id(admin, 'bob')]})[0], 200)
                vthread, _ = self.asked(vera, AMOUNT_QUESTION)
                model.memory[:] = [{'items': [{**ONLY_WORDS, 'text': 'The desk counts a case once per customer.'}]}]
                (made,) = self.propose(vera, vthread)['items']
                mine = self.ok(vera.post(f'{URL}/edit', {'id': made['id'], 'version': made['version'], 'text': 'Every ticket case is counted once per customer.'}))   # her own words
                results.append((self.decide(bob, mine, against=self.against(answer))['state'], self.ok(vera.get(f'{URL}/{made["id"]}'))['state']))
        self.assertEqual(results[0], results[1])
        self.assertEqual(results[0][0], 'conflict')

    def test_a_conflict_between_items_is_shown_to_the_readers_who_see_both_and_to_no_one_else(self):
        model = MemoryModel(AMOUNT, {'items': [ONLY_WORDS]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            admin, ann, bob, vera = team['admin'], team['ann'], team['bob'], team['vera']
            thread, answer = self.asked(ann, AMOUNT_QUESTION)
            (first,) = self.propose(ann, thread)['items']
            self.decide(bob, first, against=self.against(answer))
            thread2, _ = self.asked(ann, AMOUNT_QUESTION)
            model.memory[:] = [{'items': [{**ONLY_WORDS, 'text': 'The desk counts a case once per customer.'}]}]
            (held,) = self.propose(ann, thread2)['items']
            self.assertEqual(held['state'], 'conflict')
            self.assertEqual(self.ok(bob.get(URL))['counts']['conflict'], 1)
            self.assertEqual(admin.post('/api/workspace/column-access', {'type': 'order', 'column': '金额', 'visible_to': [self.user_id(admin, 'ann'), self.user_id(admin, 'bob')]})[0], 200)
            seen = self.ok(vera.get(URL))
            self.assertEqual((seen['items'], seen['counts']['conflict'], seen['counts']['confirmed']), ([], 0, 0))   # the amounts are kept from her: neither item is there
            for item in (first, held):
                self.assertEqual(vera.get(f'{URL}/{item["id"]}'), vera.get(f'{URL}/9999'))
            self.assertEqual(self.ok(ann.get(f'{URL}/{held["id"]}'))['conflicts_with']['id'], first['id'])

    def test_replace_does_not_touch_a_confirmed_item_of_another_audience(self):
        model = MemoryModel(CHAIN, {'items': [{**ONLY_WORDS, 'text': 'The desk counts a case once per day.'}]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            admin, ann, bob = team['admin'], team['ann'], team['bob']
            self.assertEqual(admin.post('/api/workspace/permissions', {'type': 'ticket', 'visible_to': [self.user_id(admin, 'ann'), self.user_id(admin, 'bob')]})[0], 200)
            thread, wider = self.asked(ann)   # reads the type kept from vera
            (narrow,) = self.propose(ann, thread)['items']
            narrow = self.decide(bob, narrow, against=self.against(wider))
            model.plan = AMOUNT
            model.memory[:] = [{'items': [{**ONLY_WORDS, 'text': 'The desk counts a case once per order.'}]}]
            othread, answer = self.asked(ann, AMOUNT_QUESTION)
            (wide,) = self.propose(ann, othread)['items']
            wide = self.decide(bob, wide, against=self.against(answer))
            self.assertEqual(wide['state'], 'confirmed')   # another audience: nothing held
            model.memory[:] = [{'items': [{**ONLY_WORDS, 'text': 'The desk counts a case once per customer.'}]}]
            (held,) = self.propose(ann, othread)['items']
            self.assertEqual(held['state'], 'conflict')
            self.decide(bob, held, 'replace', against=self.against(answer))
            self.assertEqual(self.ok(bob.get(f'{URL}/{wide["id"]}'))['state'], 'superseded')
            self.assertEqual(self.ok(bob.get(f'{URL}/{narrow["id"]}'))['state'], 'confirmed')   # the other audience's note stands


class OneAudienceTests(MemoryCase):
    def test_a_note_is_confirmed_only_against_a_document_the_whole_audience_may_open(self):
        model = MemoryModel(CHAIN, {'items': [DESK]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            admin, bob, vera = team['admin'], team['bob'], team['vera']
            model.plan = CHAIN
            _, wider = self.asked(team['ann'])
            model.plan = AMOUNT
            thread, answer = self.asked(team['ann'], AMOUNT_QUESTION)
            (desk,) = self.propose(team['ann'], thread)['items']
            ticket = next(d for d in wider['datasets'] if '工单' in d)
            self.assertEqual(admin.post('/api/workspace/permissions', {'type': 'ticket', 'visible_to': [self.user_id(admin, 'ann'), self.user_id(admin, 'bob')]})[0], 200)
            refused = self.decide(bob, desk, 'confirm', 409, against={'dataset': ticket, 'version': wider['datasets'][ticket]})
            self.assertEqual(refused['code'], 'against_audience')   # vera is in its audience and may not open that dataset
            self.assertEqual(self.decide(bob, desk, against=self.against(answer))['state'], 'confirmed')

    def test_a_convention_is_for_an_audience_of_unlimited_builders_only(self):
        against = {'kind': 'convention', 'element': 'convention:lab', 'name': 'convention:lab', 'version': 1}
        item = {'id': 1, 'kind': 'knowledge', 'about': 'a', 'text': 'b', 'source': {'record': {'types': [], 'definitions': []}, 'scope': {}}, 'proposer_id': None, 'editors': [], 'state': 'candidate',
                'against': None, 'by_model': 1, 'about_by_model': 1, 'text_author_id': None, 'about_author_id': None}
        people = [{'id': 2, 'role': 'builder', 'username': 'b', 'display_name': 'B'}]
        with mock.patch.object(memory_items, '_people', return_value=people), mock.patch.object(memory_items, '_structural', return_value=True), \
                mock.patch('ontology_poc_generator.auth_http.limited_anywhere', return_value=False):
            self.assertFalse(memory_items._kept_from_audience(None, item, against))
            with mock.patch.object(memory_items, '_people', return_value=[*people, {'id': 3, 'role': 'viewer', 'username': 'v', 'display_name': 'V'}]):
                self.assertTrue(memory_items._kept_from_audience(None, item, against))
        with mock.patch.object(memory_items, '_people', return_value=people), mock.patch.object(memory_items, '_structural', return_value=True), \
                mock.patch('ontology_poc_generator.auth_http.limited_anywhere', return_value=True):
            self.assertTrue(memory_items._kept_from_audience(None, item, against))


class TimeAndHoldTests(MemoryCase):
    def test_no_raw_timestamp_of_a_change_is_in_the_view(self):
        model = MemoryModel(CHAIN, {'items': [DESK]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            _, answer, (desk,) = self.one(team, model)
            confirmed = self.decide(team['bob'], desk, against=self.against(answer))
            for shown in (desk, confirmed, self.ok(team['bob'].get(f'{URL}/{desk["id"]}')), self.ok(team['bob'].get(URL))['items'][0]):
                self.assertNotIn('updated_at', shown)

    def test_a_held_item_keeps_no_confirmation(self):
        model = MemoryModel(CHAIN, {'items': [DESK]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            bob = team['bob']
            thread, answer, (desk,) = self.one(team, model)
            confirmed = self.decide(bob, desk, against=self.against(answer))
            db = sqlite3.connect(out / 'workspace.sqlite')
            db.execute("UPDATE memory_item SET against_json = json_set(against_json, '$.version', 0) WHERE id = ?", (desk['id'],))   # its document moved on
            db.execute("INSERT INTO memory_item(kind, about, text, by_model, about_by_model, state, version, proposer_id, proposer, proposed_at, editors_json, source_json, confirmed_by, "
                       "confirmed_by_id, confirmed_at, against_json, updated_at) SELECT kind, about, 'The order desk counts a ticket once per day.', by_model, about_by_model, state, version, "
                       "proposer_id, proposer, proposed_at, editors_json, source_json, confirmed_by, confirmed_by_id, confirmed_at, ?, updated_at FROM memory_item WHERE id = ?",
                       (json.dumps({'kind': 'dataset', 'name': 'x', 'version': 1}), desk['id']))
            db.commit()
            db.close()
            again = self.ok(bob.get(f'{URL}/{desk["id"]}'))
            self.assertTrue(again['stale'])
            held = self.decide(bob, again, against=self.against(answer))
            self.assertEqual(held['state'], 'conflict')
            db = sqlite3.connect(out / 'workspace.sqlite')
            row = db.execute('SELECT confirmed_by, confirmed_by_id, confirmed_at, against_json FROM memory_item WHERE id = ?', (desk['id'],)).fetchone()
            db.close()
            self.assertEqual(row, (None, None, None, None))


class ScopeAndQuotaTests(MemoryCase):
    def test_a_proposal_over_answers_worked_out_under_other_rules_than_hers_now_is_refused_plainly(self):
        model = MemoryModel(CHAIN, {'items': [DESK]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            admin, vera = team['admin'], team['vera']
            self.rules(admin, {'vera': '宁波'})
            thread, _ = self.asked(vera)
            self.rules(admin, {})   # her rule is taken off
            body = self.propose(vera, thread, 409)
            self.assertEqual(body['code'], 'access_changed')
            self.assertEqual(len(model.proposals()), 0)

    def test_the_quota_counts_the_proposers_items_that_they_may_read_now(self):
        model = MemoryModel(CHAIN, {'items': [DESK]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            admin, vera = team['admin'], team['vera']
            with mock.patch.object(memory_items, 'MAX_PER_PERSON', 1):
                thread, _ = self.asked(vera)
                self.assertEqual(len(self.propose(vera, thread)['items']), 1)
                self.assertEqual(admin.post('/api/workspace/permissions', {'type': 'ticket', 'visible_to': [self.user_id(admin, 'ann'), self.user_id(admin, 'bob')]})[0], 200)
                model.plan = AMOUNT
                model.memory[:] = [{'items': [ONLY_WORDS]}]
                thread2, _ = self.asked(vera, AMOUNT_QUESTION)
                made = self.propose(vera, thread2)
                self.assertEqual((len(made['items']), made['dropped']), (1, []))   # the first is hidden from her now: it is not hers to count


class ThreadAndTokenTests(MemoryCase):
    def test_a_shared_thread_gives_the_model_only_the_proposers_own_turns_and_none_when_their_switch_is_off(self):
        model = MemoryModel(CHAIN, {'items': [DESK]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            ann, bob = team['ann'], team['bob']
            thread, _ = self.asked(ann)
            self.ok(bob.post('/api/workspace/ask', {'question': 'Bob asked this in the same thread.', 'thread': thread}))
            self.propose(bob, thread)
            (sent,) = model.proposals()
            self.assertEqual([t['asked'] for t in sent['turns']], ['Bob asked this in the same thread.'])   # not Ann's
            self.ok(ann.post(f'{URL}/switch', {'on': False}))
            before = len(model.proposals())
            self.assertEqual(self.ok(ann.post(f'{URL}/propose', {'thread': thread}))['items'], [])
            self.assertEqual(len(model.proposals()), before)
            model.memory[:] = [{'items': [{**DESK, 'about': 'again', 'text': 'Another sentence about the order desk.'}]}]
            self.propose(bob, thread)
            self.assertEqual([t['asked'] for t in model.proposals()[-1]['turns']], ['Bob asked this in the same thread.'])   # off for Ann: her turn still not carried

    def test_a_thread_the_caller_may_not_read_is_as_missing_as_one_that_is_not_there(self):
        model = MemoryModel(CHAIN, {'items': [DESK]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            self.asked(team['ann'])   # makes the table of threads
            db = sqlite3.connect(out / 'workspace.sqlite')
            db.execute("INSERT INTO qa_thread(started_at, started_by, user_id, token_id, guest, last_at) VALUES ('2026-01-01T00:00:00+00:00', 'Guest', 99, NULL, 1, '2026-01-01T00:00:00+00:00')")
            known = db.execute('SELECT MAX(id) FROM qa_thread').fetchone()[0]
            db.commit()
            db.close()
            self.assertEqual(team['ann'].post(f'{URL}/propose', {'thread': known}), team['ann'].post(f'{URL}/propose', {'thread': 999}))

    def test_a_token_is_made_for_one_reader_and_does_not_count_what_that_reader_cannot_see(self):
        model = MemoryModel(CHAIN, {'items': [DESK]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            ann, bob = team['ann'], team['bob']
            _, answer, (desk,) = self.one(team, model)
            theirs = self.ok(bob.get(f'{URL}/{desk["id"]}'))['version']
            self.assertNotEqual(theirs, desk['version'])   # the same item, another reader: another token
            self.assertEqual(self.ok(ann.post(f'{URL}/edit', {'id': desk['id'], 'version': theirs, 'text': 'Words with his token.'}), 409)['code'], 'stale')
            db = sqlite3.connect(out / 'workspace.sqlite')
            db.execute('UPDATE memory_item SET version = version + 7 WHERE id = ?', (desk['id'],))   # something moved that no reader is shown
            db.commit()
            db.close()
            self.assertEqual(self.ok(ann.get(f'{URL}/{desk["id"]}'))['version'], desk['version'])
            self.decide(bob, {'id': desk['id'], 'version': theirs}, against=self.against(answer))

    def test_the_proposer_cannot_confirm_what_a_third_person_edited(self):
        model = MemoryModel(CHAIN, {'items': [DESK]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            ann, bob = team['ann'], team['bob']
            thread, answer, (desk,) = self.one(team, model)
            edited = self.ok(bob.post(f'{URL}/edit', {'id': desk['id'], 'version': self.ok(bob.get(f'{URL}/{desk["id"]}'))['version'], 'text': 'Bob changed this note about the desk.'}))
            mine = self.ok(ann.get(f'{URL}/{edited["id"]}'))
            self.assertEqual(self.decide(ann, mine, 'confirm', 403, against=self.against(answer))['code'], 'self')   # she proposed it
            self.assertEqual(self.decide(bob, edited, 'confirm', 403, against=self.against(answer))['code'], 'self')   # he changed it


class AuditTests(MemoryCase):
    def test_a_limited_builder_is_given_no_audit_line_about_a_memory_item_kept_from_them(self):
        model = MemoryModel(CHAIN, {'items': [DESK]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            admin, ann, bob = team['admin'], team['ann'], team['bob']
            thread, answer, (desk,) = self.one(team, model)
            self.decide(bob, desk, against=self.against(answer))
            lines = lambda client: self.ok(client.get(f'/api/workspace/audit?element=memory:{desk["id"]}'))['lines']
            self.assertEqual(len(lines(bob)), 2)   # the proposal and his confirmation, while he may open the item
            self.assertEqual(admin.post('/api/workspace/permissions', {'type': 'ticket', 'visible_to': [self.user_id(admin, 'ann')]})[0], 200)
            self.assertEqual(lines(bob), [])
            self.assertEqual(self.ok(bob.get('/api/workspace/audit?kind=memory_confirmed'))['lines'], [])
            self.assertEqual(len(lines(admin)), 2)
