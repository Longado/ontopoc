"""Memory items, the batch review: a restricted admin is a reader like any other, an edit never shrinks the names an item was written with, and a shared thread's
turns that the proposer cannot read change nothing.

Walked through the real service with the fake model of test_memory_items; no real model is asked."""
import json
import sqlite3
from unittest import mock

from ontology_poc_generator import memory_items
from ontology_poc_generator.workspace_store import open_workspace
from tests.test_ask_in_steps import CHAIN
from tests.test_ask_threads import AMOUNT, AMOUNT_QUESTION
from tests.test_memory_items import URL, MemoryCase, MemoryModel
from tests.test_memory_round13 import TICKET_WORDS
from tests.test_memory_round5 import PLAIN
from tests.test_ask_in_steps import PlanModel
from tests.test_ask_threads import ThreadCase
from tests.test_replan import EMPTY_FIRST, SECOND


def lia_cannot_see_tickets():
    """A limit on an admin, as the product makes none today: the thing named ticket is kept from Lia alone (the check is the module's own, so the test does not depend on
    how a limit on an admin would come to be)."""
    real = memory_items._may

    def may(conn, who, thing):
        if who is not None and who.get('username') == 'lia' and thing.get('element') == 'objtype:ticket':
            return False
        return real(conn, who, thing)
    return mock.patch.object(memory_items, '_may', may)


class RestrictedAdminTests(MemoryCase):
    def made(self, base, out):
        team = self.planted_team(base)
        ann, bob, admin = team['ann'], team['bob'], team['admin']
        admin.post('/api/users', {'username': 'lia', 'display_name': 'Lia', 'role': 'admin', 'password': 'first password 1'})
        thread, answer = self.asked(ann, AMOUNT_QUESTION)
        (desk,) = self.propose(ann, thread)['items']
        self.decide(bob, desk, against=self.against(answer))
        conn = open_workspace(out / 'workspace.sqlite')
        lia = dict(zip(('id', 'username', 'display_name', 'role'), conn.execute("SELECT id, username, display_name, role FROM user WHERE username = 'lia'").fetchone()))
        root = dict(zip(('id', 'username', 'display_name', 'role'), conn.execute("SELECT id, username, display_name, role FROM user WHERE username = 'root'").fetchone()))
        return team, desk, conn, lia, root

    def test_an_item_that_needs_rewording_is_for_admins_who_see_every_name_in_it_and_no_limited_admin_is_given_it(self):
        model = MemoryModel(AMOUNT, {'items': [TICKET_WORDS]})
        with self.service(gateway=model) as (base, out):
            team, desk, conn, lia, root = self.made(base, out)
            self.assertEqual([i['id'] for i in memory_items.listing(conn, lia)['items']], [desk['id']])   # while no one is kept from the type, she is given it
            with lia_cannot_see_tickets():
                self.assertEqual(memory_items.listing(conn, lia)['items'], [])   # an admin like any other reader: she is kept from a name in it
                self.assertEqual(memory_items.prompt_block(conn, lia), '')
                with self.assertRaises(memory_items.MemoryRefused):
                    memory_items.read(conn, lia, desk['id'])
                listed = memory_items.listing(conn, root)['items']   # an admin who sees every name in it is told
                self.assertEqual([(i['id'], i.get('needs_rewording')) for i in listed], [(desk['id'], True)])
                self.assertEqual(memory_items.prompt_block(conn, root), '')   # and it is in no prompt
            conn.close()


class EditKeepsNamesTests(MemoryCase):
    def test_an_edit_by_someone_who_cannot_see_a_recorded_name_does_not_clear_it(self):
        model = MemoryModel(AMOUNT, {'items': [TICKET_WORDS]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            ann, bob, admin = team['ann'], team['bob'], team['admin']
            admin.post('/api/users', {'username': 'lia', 'display_name': 'Lia', 'role': 'admin', 'password': 'first password 1'})
            thread, answer = self.asked(ann, AMOUNT_QUESTION)
            (desk,) = self.propose(ann, thread)['items']
            self.decide(bob, desk, against=self.against(answer))
            conn = open_workspace(out / 'workspace.sqlite')
            lia = dict(zip(('id', 'username', 'display_name', 'role'), conn.execute("SELECT id, username, display_name, role FROM user WHERE username = 'lia'").fetchone()))
            known = lambda: json.loads(conn.execute('SELECT named_known_json FROM memory_item WHERE id = ?', (desk['id'],)).fetchone()[0])
            self.assertIn('ticket', known())
            with lia_cannot_see_tickets(), mock.patch.object(memory_items, '_shown_to', return_value=True):   # as if she could reach it: the edit itself must not wash the names out
                token = memory_items._token_of(conn, lia, memory_items._item(conn, desk['id']))
                memory_items.edit(conn, lia, {'id': desk['id'], 'version': token, 'kind': 'experience'})
            self.assertIn('ticket', known())   # kept: it is still in the words
            conn.close()

    def test_rewording_drops_the_names_that_are_no_longer_in_the_words(self):
        model = MemoryModel(AMOUNT, {'items': [TICKET_WORDS]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            admin, ann, bob, vera = team['admin'], team['ann'], team['bob'], team['vera']
            thread, answer = self.asked(ann, AMOUNT_QUESTION)
            (desk,) = self.propose(ann, thread)['items']
            confirmed = self.decide(bob, desk, against=self.against(answer))
            self.assertEqual(admin.post('/api/workspace/permissions', {'type': 'ticket', 'visible_to': [self.user_id(admin, 'ann'), self.user_id(admin, 'bob')]})[0], 200)
            edited = self.ok(admin.post(f'{URL}/edit', {'id': desk['id'], 'version': self.token(admin, confirmed), 'text': 'Reconcile the order amount every month.'}))
            self.decide(bob, edited, against=self.against(answer))
            self.assertEqual([i['id'] for i in self.ok(vera.get(URL))['items']], [desk['id']])   # reworded: back for every reader


class SharedThreadReadableTests(MemoryCase):
    def hide_ticket(self, admin):
        self.assertEqual(admin.post('/api/workspace/permissions', {'type': 'ticket', 'visible_to': [self.user_id(admin, 'ann'), self.user_id(admin, 'bob')]})[0], 200)

    def test_a_turn_that_carried_another_persons_turn_stays_refused_after_that_turn_is_hidden(self):
        model = MemoryModel(AMOUNT, {'items': [PLAIN]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            admin, ann, vera = team['admin'], team['ann'], team['vera']
            thread, _ = self.asked(vera, AMOUNT_QUESTION)   # vera's turn 1, public
            model.plan = CHAIN
            self.ok(ann.post('/api/workspace/ask', {'question': 'Ann asks about tickets.', 'thread': thread}))   # turn 2: reads the ticket type, which vera may read now
            model.plan = AMOUNT
            self.ok(vera.post('/api/workspace/ask', {'question': 'Vera again.', 'thread': thread}))   # turn 3: asked while ann's turn was hers to read: it carried it
            self.propose(vera, thread, 409)
            self.hide_ticket(admin)
            self.assertEqual(self.propose(vera, thread, 409)['code'], 'access_changed')   # decided on what was carried when she asked: hiding it afterwards lets nothing through
            self.assertEqual(len(model.proposals()), 0)

    def test_another_persons_turn_hidden_when_the_proposer_asked_was_not_carried_and_changes_nothing(self):
        model = MemoryModel(AMOUNT, {'items': [PLAIN]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            admin, ann, vera = team['admin'], team['ann'], team['vera']
            thread, _ = self.asked(vera, AMOUNT_QUESTION)
            self.hide_ticket(admin)   # before ann asks and before vera asks again
            model.plan = CHAIN
            self.ok(ann.post('/api/workspace/ask', {'question': 'Ann asks about tickets.', 'thread': thread}))
            model.plan = AMOUNT
            self.ok(vera.post('/api/workspace/ask', {'question': 'Vera again.', 'thread': thread}))   # ann's turn was not hers to read: not carried
            made = self.propose(vera, thread)
            self.assertEqual(len(made['items']), 1)
            conn = sqlite3.connect(out / 'workspace.sqlite')   # a turn made before the record of what it carried was kept: any other person's turn before it counts
            for (question_id, answer_json) in conn.execute("SELECT id, answer_json FROM qa_question WHERE user_id = (SELECT id FROM user WHERE username = 'vera')").fetchall():
                record = json.loads(answer_json)
                record.pop('carried_turns', None)
                conn.execute('UPDATE qa_question SET answer_json = ? WHERE id = ?', (json.dumps(record, ensure_ascii=False), question_id))
            conn.commit()
            conn.close()
            self.assertEqual(self.propose(vera, thread, 409)['code'], 'access_changed')


    def test_the_proposers_own_turn_that_is_no_longer_hers_to_read_does_not_change_the_answer(self):
        model = MemoryModel(AMOUNT, {'items': [PLAIN]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            admin, ann, vera = team['admin'], team['ann'], team['vera']
            thread, _ = self.asked(vera, AMOUNT_QUESTION)   # vera's turn 1
            self.ok(ann.post('/api/workspace/ask', {'question': 'Ann asks about orders.', 'thread': thread}))   # turn 2, public
            model.plan = CHAIN
            self.ok(vera.post('/api/workspace/ask', {'question': 'Vera asks about tickets.', 'thread': thread}))   # vera's turn 3 reads the ticket type
            self.hide_ticket(admin)   # turn 3 is no longer hers to read
            made = self.propose(vera, thread, 409) if False else None
            model.plan = AMOUNT
            made = self.propose(vera, thread)   # as if turn 3 were never asked: turn 1 only, which nothing came before
            self.assertEqual(len(made['items']), 1)


class CarriedTurnsKeptNotShownTests(MemoryCase):
    def test_which_turns_a_turn_carried_is_kept_in_the_file_and_is_in_no_reply(self):
        model = MemoryModel(AMOUNT, {'items': [PLAIN]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            admin, ann, vera = team['admin'], team['ann'], team['vera']
            thread, _ = self.asked(vera, AMOUNT_QUESTION)
            self.ok(ann.post('/api/workspace/ask', {'question': 'Ann asks too.', 'thread': thread}))
            third = self.ok(vera.post('/api/workspace/ask', {'question': 'Vera again.', 'thread': thread}))
            self.assertNotIn('carried_turns', json.dumps(third))
            for who in (vera, ann, admin):
                self.assertNotIn('carried_turns', json.dumps(self.ok(who.get(f'/api/workspace/ask/threads/{thread}'))), who)
            conn = sqlite3.connect(out / 'workspace.sqlite')
            kept = json.loads(conn.execute('SELECT answer_json FROM qa_question WHERE id = ?', (third['id'],)).fetchone()[0])
            conn.close()
            self.assertEqual(len(kept['carried_turns']), 1)   # ann's turn: in the file


class TransitiveCarryTests(MemoryCase):
    def test_a_turn_that_carried_only_the_proposers_own_turns_inherits_what_they_carried(self):
        model = MemoryModel(AMOUNT, {'items': [PLAIN]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            admin, ann, bob = team['admin'], team['ann'], team['bob']
            thread, _ = self.asked(bob, AMOUNT_QUESTION)   # turn 1: bob's, public
            model.plan = CHAIN
            for n in (2, 3, 4):   # ann's turns 2 to 4 read the ticket type, and carry bob's turn 1 (the window is three turns)
                self.ok(ann.post('/api/workspace/ask', {'question': f'Ann asks about tickets, {n}.', 'thread': thread}))
            model.plan = AMOUNT
            self.ok(ann.post('/api/workspace/ask', {'question': 'Ann asks about orders.', 'thread': thread}))   # turn 5: carries turns 2 to 4 only
            conn = sqlite3.connect(out / 'workspace.sqlite')
            carried = [json.loads(a).get('carried_turns') for (a,) in conn.execute("SELECT answer_json FROM qa_question WHERE user_id = (SELECT id FROM user WHERE username = 'ann') ORDER BY id")]
            conn.close()
            self.assertEqual(len(carried[-1]), 1)   # turn 5 holds bob's turn, through the ones it carried
            self.assertEqual(admin.post('/api/workspace/permissions', {'type': 'ticket', 'visible_to': [self.user_id(admin, 'bob'), self.user_id(admin, 'root')]})[0], 200)   # turns 2 to 4 are no longer ann's to read
            self.assertEqual(self.propose(ann, thread, 409)['code'], 'access_changed')
            self.assertEqual(len(model.proposals()), 0)

    def test_a_turn_that_carried_older_turns_with_no_record_and_another_persons_before_them_counts_as_carrying_one(self):
        model = MemoryModel(AMOUNT, {'items': [PLAIN]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            ann, bob = team['ann'], team['bob']
            thread, _ = self.asked(bob, AMOUNT_QUESTION)   # bob's turn 1
            for n in (2, 3, 4):
                self.ok(ann.post('/api/workspace/ask', {'question': f'Ann asks {n}.', 'thread': thread}))
            conn = sqlite3.connect(out / 'workspace.sqlite')   # turns kept before the record of what they carried was made
            for (question_id, answer_json) in conn.execute("SELECT id, answer_json FROM qa_question").fetchall():
                record = json.loads(answer_json)
                record.pop('carried_turns', None)
                conn.execute('UPDATE qa_question SET answer_json = ? WHERE id = ?', (json.dumps(record, ensure_ascii=False), question_id))
            conn.commit()
            conn.close()
            self.ok(ann.post('/api/workspace/ask', {'question': 'Ann asks 5.', 'thread': thread}))   # turn 5 carries ann's turns 2 to 4 only, none of them with a record
            conn = sqlite3.connect(out / 'workspace.sqlite')
            carried = json.loads(conn.execute("SELECT answer_json FROM qa_question WHERE question = 'Ann asks 5.'").fetchone()[0])['carried_turns']
            conn.close()
            self.assertTrue(carried)   # counted as carrying another person's turn: another person's turn is before them


class OwnTurnsCarriedTests(MemoryCase):
    def five_turns(self, team, model):
        """Ann's thread: turn 1 on orders, turns 2 to 4 on tickets, turn 5 on orders, which carries turns 2 to 4 (the window is three turns). No one else is in it."""
        ann = team['ann']
        thread, _ = self.asked(ann, AMOUNT_QUESTION)
        model.plan = CHAIN
        for n in (2, 3, 4):
            self.ok(ann.post('/api/workspace/ask', {'question': f'Ann asks about tickets, {n}.', 'thread': thread}))
        model.plan = AMOUNT
        last = self.ok(ann.post('/api/workspace/ask', {'question': 'Ann asks about orders again.', 'thread': thread}))
        return thread, last

    def test_a_turn_that_carried_the_proposers_own_turns_is_refused_when_one_of_them_is_no_longer_hers_to_read(self):
        model = MemoryModel(AMOUNT, {'items': [PLAIN]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            admin, ann = team['admin'], team['ann']
            thread, last = self.five_turns(team, model)
            conn = sqlite3.connect(out / 'workspace.sqlite')
            kept = json.loads(conn.execute('SELECT answer_json FROM qa_question WHERE id = ?', (last['id'],)).fetchone()[0])
            conn.close()
            self.assertEqual(len(kept['carried_own']), 4)   # turns 2 to 4, and turn 1 through turn 4; kept with it, shown in no reply
            self.assertNotIn('carried_own', json.dumps(last))
            self.assertEqual(admin.post('/api/workspace/permissions', {'type': 'ticket', 'visible_to': [self.user_id(admin, 'bob'), self.user_id(admin, 'root')]})[0], 200)   # turns 2 to 4 are no longer ann's to read
            self.assertEqual(self.propose(ann, thread, 409)['code'], 'access_changed')
            self.assertEqual(len(model.proposals()), 0)

    def test_the_audience_of_an_item_from_such_a_turn_counts_what_the_turns_it_carried_read(self):
        model = MemoryModel(AMOUNT, {'items': [PLAIN]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            admin, ann, bob, vera = team['admin'], team['ann'], team['bob'], team['vera']
            self.assertEqual(admin.post('/api/workspace/permissions', {'type': 'ticket', 'visible_to': [self.user_id(admin, 'ann'), self.user_id(admin, 'bob'), self.user_id(admin, 'root')]})[0], 200)   # vera sees orders, not tickets
            thread, last = self.five_turns(team, model)
            conn = sqlite3.connect(out / 'workspace.sqlite')
            kept = json.loads(conn.execute('SELECT answer_json FROM qa_question WHERE id = ?', (last['id'],)).fetchone()[0])
            conn.close()
            self.assertNotIn('ticket', json.dumps({k: kept.get(k) for k in ('types', 'named', 'definitions', 'rules', 'trace')}).lower())   # turn 5's own record holds no ticket name
            (long,) = self.propose(ann, thread)['items']
            long = self.decide(bob, long, against={'dataset': sorted(last['datasets'])[0], 'version': last['datasets'][sorted(last['datasets'])[0]]})
            self.assertEqual(self.ok(vera.get(URL))['items'], [])   # its turn drew on tickets through the turns it carried: not for her
            self.assertEqual(vera.get(f'{URL}/{long["id"]}'), vera.get(f'{URL}/9999'))
            model.memory[:] = [{'items': [{**PLAIN, 'about': 'clean desk', 'text': 'A note from a thread that only read orders.'}]}]
            clean, answer = self.asked(ann, AMOUNT_QUESTION)
            (plain,) = self.propose(ann, clean)['items']
            plain = self.decide(bob, plain, against=self.against(answer))
            self.assertEqual([i['id'] for i in self.ok(vera.get(URL))['items']], [plain['id']])   # the control: the same reader is given a note that read orders only


class LegacyOwnFallbackTests(MemoryCase):
    def test_a_turn_with_no_record_counts_every_earlier_own_turn_of_the_thread_as_carried(self):
        model = MemoryModel(CHAIN, {'items': [PLAIN]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            ann = team['ann']
            thread, first = self.asked(ann, AMOUNT_QUESTION)   # turn 1 reads tickets
            model.plan = AMOUNT
            for n in range(2, 8):
                self.ok(ann.post('/api/workspace/ask', {'question': f'Ann asks {n}.', 'thread': thread}))
            conn = sqlite3.connect(out / 'workspace.sqlite')   # every turn kept before the record of what it carried was made
            for (question_id, answer_json) in conn.execute('SELECT id, answer_json FROM qa_question').fetchall():
                record = json.loads(answer_json)
                record.pop('carried_own', None)
                conn.execute('UPDATE qa_question SET answer_json = ? WHERE id = ?', (json.dumps(record, ensure_ascii=False), question_id))
            conn.commit()
            self.ok(ann.post('/api/workspace/ask', {'question': 'Ann asks 8.', 'thread': thread}))   # turn 8 carries turns 5 to 7, which carry back to turn 1 with no limit
            first_id = conn.execute('SELECT id FROM qa_question WHERE question = ?', (AMOUNT_QUESTION,)).fetchone()[0]
            carried = json.loads(conn.execute("SELECT answer_json FROM qa_question WHERE question = 'Ann asks 8.'").fetchone()[0])['carried_own']
            conn.close()
            self.assertIn(first_id, carried)


class NamedKnownNeverNullTests(MemoryCase):
    def test_the_column_is_never_null_and_an_edit_leaves_a_list(self):
        model = MemoryModel(AMOUNT, {'items': [PLAIN]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            ann = team['ann']
            thread, _ = self.asked(ann, AMOUNT_QUESTION)
            (item,) = self.propose(ann, thread)['items']
            conn = sqlite3.connect(out / 'workspace.sqlite')
            column = [c for c in conn.execute('PRAGMA table_info(memory_item)') if c[1] == 'named_known_json'][0]
            self.assertEqual((column[3], column[4]), (1, "'[]'"))   # not null, defaults to an empty list
            self.ok(ann.post(f'{URL}/edit', {'id': item['id'], 'version': self.token(ann, item), 'text': 'Reconcile the order amount each month.'}))
            self.assertIsInstance(json.loads(conn.execute('SELECT named_known_json FROM memory_item WHERE id = ?', (item['id'],)).fetchone()[0]), list)
            conn.close()

    def test_an_edit_that_would_leave_the_item_hidden_from_its_editor_is_refused_and_says_nothing_of_rewording(self):
        model = MemoryModel(AMOUNT, {'items': [PLAIN]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            ann = team['ann']
            thread, _ = self.asked(ann, AMOUNT_QUESTION)
            (item,) = self.propose(ann, thread)['items']
            with mock.patch.object(memory_items, '_needs_rewording', lambda conn, i: 'each month' in i['text']):   # as if the words now named what some reader may not see
                status, body = ann.post(f'{URL}/edit', {'id': item['id'], 'version': self.token(ann, item), 'text': 'Reconcile the order amount each month.'})
            self.assertEqual(status, 409)
            self.assertNotIn('needs_rewording', json.dumps(body))
            self.assertEqual(self.ok(ann.get(f'{URL}/{item["id"]}'))['text'], item['text'])   # nothing was written


class PeopleCarryAttributesTests(MemoryCase):
    def test_a_reader_whose_rows_come_from_an_attribute_rule_is_counted_in_the_audience(self):
        model = MemoryModel(AMOUNT, {'items': [TICKET_WORDS]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            admin, vera, bob = team['admin'], team['vera'], team['bob']
            self.assertEqual(admin.post('/api/users', {'username': 'walt', 'display_name': 'Walt', 'role': 'viewer', 'password': 'first password 1'})[0], 200)
            for name in ('vera', 'bob', 'walt'):
                self.assertEqual(admin.post('/api/users/update', {'id': self.user_id(admin, name), 'attrs': {'cust': 'KH001'}})[0], 200)
            self.assertEqual(admin.post('/api/workspace/row-rules', {'type': 'order', 'rules': [{'column': '客户编号', 'user_attr': 'cust'}]})[0], 200)   # each reader gets the orders of the customer their own attribute names
            visible = [self.user_id(admin, n) for n in ('ann', 'bob', 'vera', 'root')]
            self.assertEqual(admin.post('/api/workspace/permissions', {'type': 'ticket', 'visible_to': visible})[0], 200)   # walt may not read tickets
            thread, _ = self.asked(vera, AMOUNT_QUESTION)
            made = self.propose(vera, thread)
            self.assertEqual(made['items'], [])   # walt reads the same orders as vera and may not see the ticket named in the words: the same as with a rule that names people
            self.assertEqual([d['why'] for d in made['dropped']], ['words'])


class AuditSharesOneMemoTests(MemoryCase):
    def test_the_audit_builds_the_named_things_once_for_all_the_memory_elements(self):
        from ontology_poc_generator import audit_log
        items = [{'kind': 'knowledge', 'about': f'desk {n}', 'text': f'Reconcile the order amount in way {n}.'} for n in range(3)]
        model = MemoryModel(AMOUNT, *({'items': [i]} for i in items))
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            ann, bob = team['ann'], team['bob']
            for _ in items:
                thread, _answer = self.asked(ann, AMOUNT_QUESTION)
                self.propose(ann, thread)
            conn = open_workspace(out / 'workspace.sqlite')
            bob_user = dict(zip(('id', 'username', 'display_name', 'role'), conn.execute("SELECT id, username, display_name, role FROM user WHERE username = 'bob'").fetchone()))
            built = []
            conn.set_trace_callback(lambda sql: built.append(sql) if sql.startswith('SELECT element_id, content_json FROM element_state WHERE element_id LIKE') else None)   # each build of the named things reads them
            opens, decided = audit_log._elements(conn, bob_user, {})
            conn.set_trace_callback(None)
            conn.close()
            self.assertGreaterEqual(len([e for e in decided if e.startswith('memory:')]), 3)
            self.assertEqual(len(built), 1)


class ReplannedTurnSourceTests(ThreadCase):
    def test_the_source_of_a_replanned_turn_holds_the_text_of_the_steps_it_was_built_from_and_none_of_the_replaced_ones(self):
        from ontology_poc_generator import accounts
        model = PlanModel(EMPTY_FIRST, SECOND)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            status, body = self.start(team['ann'], '买过电机类产品的客户有多少？')
            self.assertEqual((status, body['status']), (200, 'answered'), body)
            conn = open_workspace(out / 'workspace.sqlite')
            ann = accounts.get_user(conn, self.user_id(team['admin'], 'ann'))
            kept = json.loads(conn.execute('SELECT answer_json FROM qa_question WHERE id = ?', (body['id'],)).fetchone()[0])
            replaced = [s['written'] for s in kept['trace'] if not s.get('replanned') and s.get('written')]
            self.assertTrue(replaced)   # the step that found nothing was written on something
            _, source = memory_items._source(conn, ann, body['thread']['id'])
            conn.close()
            held = [s['written'] for s in source['record']['trace'] if s.get('written')]
            self.assertTrue(held)
            self.assertFalse(set(held) & set(replaced), (held, replaced))
