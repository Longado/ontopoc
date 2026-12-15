"""Memory items, the ninth review round: the convention gate end to end, with no mock, in the real service.

A convention is the document of an audience of builders no type list, column rule or row rule limits."""
import sqlite3

from tests.test_ask_threads import AMOUNT, AMOUNT_QUESTION
from tests.test_memory_items import URL, MemoryCase, MemoryModel
from tests.test_memory_round5 import PLAIN


class ConventionTests(MemoryCase):
    def test_a_note_is_confirmed_against_a_convention_only_for_an_audience_of_unlimited_builders(self):
        model = MemoryModel(AMOUNT, {'items': [PLAIN]})
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            admin, ann, bob, vera = team['admin'], team['ann'], team['bob'], team['vera']
            conn = sqlite3.connect(out / 'workspace.sqlite')
            conn.execute("INSERT INTO element_state(element_id, state, confirmed_by, confirmed_at, version, content_json) VALUES ('convention:lab', 'confirmed', 'Ann', 't', 1, '{}')")
            conn.commit()
            conn.close()
            against = {'element': 'convention:lab', 'version': 1}
            thread, _ = self.asked(ann, AMOUNT_QUESTION)
            (desk,) = self.propose(ann, thread)['items']
            self.assertEqual(self.decide(bob, desk, 'confirm', 409, against=against)['code'], 'against_audience')   # vera reads what the note rests on, and is no builder
            self.assertEqual(admin.post('/api/workspace/permissions', {'type': 'order', 'visible_to': [self.user_id(admin, 'ann'), self.user_id(admin, 'bob')]})[0], 200)   # now it is builders alone
            confirmed = self.decide(bob, desk, against=against)
            self.assertEqual((confirmed['state'], confirmed['against']['kind']), ('confirmed', 'convention'))
            self.assertEqual(self.ok(ann.get(f'{URL}/{desk["id"]}'))['state'], 'confirmed')
            self.assertEqual(vera.get(f'{URL}/{desk["id"]}'), vera.get(f'{URL}/9999'))
            self.assertEqual(admin.post('/api/workspace/column-access', {'type': 'customer', 'column': '城市', 'visible_to': [self.user_id(admin, 'ann')]})[0], 200)   # bob is limited by a column now
            self.assertEqual(bob.get(f'{URL}/{desk["id"]}'), bob.get(f'{URL}/9999'))   # a convention is not his to open: nor a note that stands on it
            self.assertEqual(self.ok(ann.get(URL))['counts']['confirmed'], 1)
