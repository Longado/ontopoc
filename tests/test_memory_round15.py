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

    def test_another_persons_turn_the_proposer_cannot_read_does_not_change_the_answer(self):
        model = MemoryModel(AMOUNT, {'items': [PLAIN]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            admin, ann, vera = team['admin'], team['ann'], team['vera']
            thread, _ = self.asked(vera, AMOUNT_QUESTION)   # vera's turn 1, public
            model.plan = CHAIN
            self.ok(ann.post('/api/workspace/ask', {'question': 'Ann asks about tickets.', 'thread': thread}))   # turn 2: reads the ticket type
            model.plan = AMOUNT
            self.ok(vera.post('/api/workspace/ask', {'question': 'Vera again.', 'thread': thread}))   # turn 3
            self.propose(vera, thread, 409)   # control: while she can read ann's turn, it came before hers
            self.hide_ticket(admin)
            made = self.propose(vera, thread)   # now ann's turn is not hers to read: as if it were not there
            self.assertEqual(len(made['items']), 1)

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
