"""Memory items: what an entry looks up it looks up for that one call only: nothing lives on between calls, between connections, between workspaces or between
threads."""
import json
import shutil
import sqlite3
import threading
import tempfile
from pathlib import Path

from ontology_poc_generator import memory_items
from ontology_poc_generator.workspace_store import open_workspace
from tests.test_ask_threads import AMOUNT, AMOUNT_QUESTION
from tests.test_memory_items import URL, MemoryCase, MemoryModel
from tests.test_memory_round13 import TICKET_WORDS


def person(conn, name):
    row = conn.execute('SELECT id, username, display_name, role FROM user WHERE username = ?', (name,)).fetchone()
    return dict(zip(('id', 'username', 'display_name', 'role'), row))


class PerCallMemoTests(MemoryCase):
    def made(self, base, out, model):
        team = self.planted_team(base)
        thread, answer = self.asked(team['ann'], AMOUNT_QUESTION)
        (desk,) = self.propose(team['ann'], thread)['items']
        self.decide(team['bob'], desk, against=self.against(answer))
        return team, desk

    def test_no_memo_is_left_after_a_call_and_none_is_shared_with_another_thread(self):
        model = MemoryModel(AMOUNT, {'items': [TICKET_WORDS]})
        with self.service(gateway=model) as (base, out):
            team, desk = self.made(base, out, model)
            conn = open_workspace(out / 'workspace.sqlite')
            vera = person(conn, 'vera')
            self.assertFalse(hasattr(memory_items, '_CACHE'))   # no module-level cache
            memory_items.listing(conn, vera)
            self.assertNotIn('things', memory_items._fresh(conn))   # what the call looked up is gone with it
            seen = []
            thread = threading.Thread(target=lambda: seen.append(dict(memory_items._fresh(conn))))
            thread.start()
            thread.join()
            self.assertEqual(seen, [{}])   # another thread is given nothing of this one's
            conn.close()

    def test_a_permission_change_made_between_two_calls_takes_effect_in_the_second_on_the_same_and_on_another_connection(self):
        model = MemoryModel(AMOUNT, {'items': [TICKET_WORDS]})
        with self.service(gateway=model) as (base, out):
            team, desk = self.made(base, out, model)
            first = open_workspace(out / 'workspace.sqlite')
            vera = person(first, 'vera')
            self.assertEqual([i['id'] for i in memory_items.listing(first, vera)['items']], [desk['id']])
            admin = team['admin']
            self.assertEqual(admin.post('/api/workspace/permissions', {'type': 'ticket', 'visible_to': [self.user_id(admin, 'ann'), self.user_id(admin, 'bob')]})[0], 200)
            self.assertEqual(memory_items.listing(first, vera)['items'], [])   # the same connection, the next call
            second = open_workspace(out / 'workspace.sqlite')
            self.assertEqual(memory_items.listing(second, person(second, 'vera'))['items'], [])   # another connection
            self.assertEqual(self.ok(admin.get(URL))['items'][0]['needs_rewording'], True)
            first.close()
            second.close()

    def test_two_workspace_files_do_not_share_what_one_decided(self):
        model = MemoryModel(AMOUNT, {'items': [TICKET_WORDS]})
        with self.service(gateway=model) as (base, out):
            team, desk = self.made(base, out, model)
            copy_dir = Path(tempfile.mkdtemp())
            self.addCleanup(shutil.rmtree, copy_dir, True)
            copy = copy_dir / 'workspace.sqlite'
            source = sqlite3.connect(out / 'workspace.sqlite')
            target = sqlite3.connect(copy)
            source.backup(target)
            source.close()
            target.close()
            a, b = open_workspace(out / 'workspace.sqlite'), open_workspace(copy)
            ann, vera = person(a, 'ann'), person(a, 'vera')
            ids = {u: i for u, i in a.execute('SELECT username, id FROM user')}
            b.execute('INSERT OR REPLACE INTO type_access(type_id, user_ids_json) VALUES (?, ?)', ('objtype:ticket', json.dumps([ids['ann'], ids['bob']])))   # only in the copy: vera may not see tickets
            b.commit()
            for _ in range(3):   # alternate, so that a memo kept by either would be read by the other
                self.assertEqual([i['id'] for i in memory_items.listing(a, vera)['items']], [desk['id']])
                self.assertEqual(memory_items.listing(b, vera)['items'], [])
            a.close()
            b.close()
            shutil.rmtree(copy.parent, ignore_errors=True)
