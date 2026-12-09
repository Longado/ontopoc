"""Groups on object types (type_groups, V4): a name a builder gives a few types, so a long list of types (35 in 5 groups, say) reads in parts. The types list,
the relation map's filter and the Q&A scope picker use them.

What is held here:
- a group grants nothing: who sees a type is the type's own list (type_access), and the listing says so;
- a type a reader may not see leaves no trace in their groups: not named, not counted, and a group of only such types is absent, as one that does not exist;
- grouping changes no answer: the types list, the Q&A scope, an OntoPoc Query and the unfiltered map are the same bytes before and after;
- the map filtered by a group shows its types and their neighbours, and the relations that touch the group;
- each move is a line of the type's log, as other definition edits are, and a rename a line of the group's;
- a group has its own id: writes and the map's filter name it by id, so a group a writer sees none of is never joined, and two of one name stay two.
No model is called."""
import base64
import json
import re
import sqlite3
from pathlib import Path
from unittest import mock

from ontology_poc_generator import ontology_server, type_groups
from tests.test_two_person import SigningTestCase

SAMPLE = Path(__file__).resolve().parents[1] / 'docs' / 'pilot' / 'sample'
GROUPS = '/api/workspace/type-groups'
SECRETS = 'secret_id,customer_id,margin\nS1,C012,0.31\nS2,C015,0.12\n'
PARTS = 'part_id,label\nP1,bolt\nP2,nut\n'   # a type no relation touches: never a neighbour


def part(name: str, text: str) -> dict:
    return {'filename': name, 'content_base64': base64.b64encode(text.encode('utf-8')).decode()}


def must(response, what):
    status, body = response
    if status != 200:
        raise AssertionError(f'{what}: {status} {body}')
    return body


def confirm_type(bob, type_id):
    page = must(bob.get(f'/api/workspace/types/{type_id}'), type_id)
    must(bob.post('/api/workspace/types/confirm', {'id': type_id, 'version': page['version'], 'seen': page['seen']}), f'confirm {type_id}')


def gid(client, name: str) -> int:
    """The id of the one group of this name the client sees."""
    found = [g['id'] for g in must(client.get(GROUPS), 'groups')['groups'] if g['name'] == name]
    assert len(found) == 1, (name, found)
    return found[0]


def plain(groups: list[dict]) -> list[dict]:
    """Groups without their ids, to compare what a reader is shown."""
    return [{k: v for k, v in g.items() if k != 'id'} for g in groups]


def group_map(gid_) -> str:
    return f'/api/workspace/graph/relations?group={gid_}'


def without_times(body):
    """A body with its wall-clock times blanked: two reads some seconds apart."""
    return json.loads(re.sub(r'\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(\.\d+)?(\+00:00|Z)?', '<time>', json.dumps(body, ensure_ascii=False)))


class TypeGroupTests(SigningTestCase):
    def workspace(self, base):
        """ann and bob build; vera views; lena builds. order -> customer is a confirmed relation; part stands alone; secret is for ann and bob only."""
        team = self.people(base, 'ann', 'bob', 'vera', 'lena', roles={'vera': 'viewer'})
        admin, ann, bob = team['admin'], team['ann'], team['bob']
        ids = {u['username']: u['id'] for u in must(admin.get('/api/users'), 'users')['users']}
        must(ann.post('/api/workspace/datasets/upload', {'files': [part('orders.csv', (SAMPLE / 'orders.csv').read_text(encoding='utf-8')),
                                                                 part('customers.csv', (SAMPLE / 'customers.csv').read_text(encoding='utf-8')),
                                                                 part('parts.csv', PARTS), part('secrets.csv', SECRETS)]}), 'upload')
        for english, name, dataset, key, columns in (('order', 'Order', 'orders', 'order_id', ('order_id', 'customer_id', 'order_date', 'amount', 'status_code')),
                                                     ('customer', 'Customer', 'customers', 'customer_id', ('customer_id', 'name', 'city', 'tier')),
                                                     ('part', 'Part', 'parts', 'part_id', ('part_id', 'label')),
                                                     ('secret', 'Secret', 'secrets', 'secret_id', ('secret_id', 'customer_id', 'margin'))):
            must(ann.post('/api/workspace/types', {'english_name': english, 'name': name, 'dataset': dataset, 'key': [key], 'properties': [{'column': c} for c in columns]}), english)
            confirm_type(bob, english)
        must(ann.post('/api/workspace/relations', {'english_name': 'order_customer', 'name': 'Order belongs to customer', 'from': 'order', 'to': 'customer',
                                                   'cardinality': 'many_to_one', 'from_column': 'customer_id', 'to_column': 'customer_id'}), 'relation')
        relation = must(bob.get('/api/workspace/relations/order_customer'), 'relation page')
        must(bob.post('/api/workspace/relations/confirm', {'id': 'order_customer', 'version': relation['version'], 'seen': relation['check']['signature']}), 'confirm relation')
        must(admin.post('/api/workspace/permissions', {'type': 'secret', 'visible_to': [ids['ann'], ids['bob']]}), 'permissions')
        return team

    # --- what a group is ---------------------------------------------------------------------------------------------------------------------------------

    def test_a_builder_groups_types_and_every_reader_sees_the_groups_with_counts(self):
        with self.service() as (base, _):
            team = self.workspace(base)
            ann, vera = team['ann'], team['vera']
            self.assertEqual(must(vera.get(GROUPS), 'no groups')['groups'], [])
            body = must(ann.post(GROUPS, {'name': 'Sales', 'types': ['order', 'customer']}), 'group')
            self.assertEqual(plain(body['groups']), [{'name': 'Sales', 'types': ['customer', 'order'], 'count': 2}])
            self.assertIsInstance(body['groups'][0]['id'], int)
            self.assertEqual(body['ungrouped'], ['part', 'secret'])
            seen = must(vera.get(GROUPS, headers={'Accept-Language': 'en'}), 'groups')
            self.assertEqual(seen['groups'], body['groups'])
            self.assertEqual(seen['ungrouped'], ['part'])
            self.assertIn('grants no access', seen['note'])   # a group grants nothing, and says so

    def test_a_type_is_in_one_group_and_moving_it_takes_it_out_of_the_other(self):
        with self.service() as (base, _):
            ann = self.workspace(base)['ann']
            must(ann.post(GROUPS, {'name': 'Sales', 'types': ['order', 'customer']}), 'sales')
            body = must(ann.post(GROUPS, {'name': 'People', 'types': ['customer']}), 'people')
            self.assertEqual(plain(body['groups']), [{'name': 'People', 'types': ['customer'], 'count': 1}, {'name': 'Sales', 'types': ['order'], 'count': 1}])
            sales, people = gid(ann, 'Sales'), gid(ann, 'People')
            body = must(ann.post(GROUPS, {'group': sales, 'types': []}), 'emptied')   # a group with no types is gone
            self.assertEqual([g['name'] for g in body['groups']], ['People'])
            body = must(ann.post(GROUPS, {'group': people, 'new_name': 'Parties'}), 'renamed')
            self.assertEqual(body['groups'], [{'id': people, 'name': 'Parties', 'types': ['customer'], 'count': 1}])   # the same group: its id stays
            status, _ = ann.post(GROUPS, {'group': sales, 'types': ['order']})   # an ended group is gone
            self.assertEqual(status, 404)

    def test_wrong_requests_are_refused_and_a_viewer_may_not_group(self):
        with self.service() as (base, _):
            team = self.workspace(base)
            ann, vera = team['ann'], team['vera']
            must(ann.post(GROUPS, {'name': 'Sales', 'types': ['order']}), 'sales')
            sales = gid(ann, 'Sales')
            for payload in ({'name': '', 'types': ['order']}, {'name': 'a\nb', 'types': ['order']}, {'name': 'x' * 61, 'types': ['order']},
                            {'name': 'Stock', 'types': 'order'}, {'name': 'Stock'}, {'name': 'Stock', 'types': []}, {'name': 'Stock', 'types': ['part'], 'extra': 1},
                            {'name': 'Stock', 'group': sales, 'types': ['part']}, {'group': sales}, {'group': 'one', 'types': ['part']}, {'name': 'Stock', 'new_name': 'X'}):
                status, body = ann.post(GROUPS, payload)
                self.assertEqual(status, 400, (payload, body))
            status, _ = ann.post(GROUPS, {'name': 'Stock', 'types': ['nothing']})
            self.assertEqual(status, 404)
            status, _ = ann.post(GROUPS, {'group': 999, 'types': ['part']})
            self.assertEqual(status, 404)
            status, _ = ann.post(GROUPS, {'name': 'Sales', 'types': ['part']})   # a second group of a name the writer sees: refused
            self.assertEqual(status, 409)
            status, _ = vera.post(GROUPS, {'name': 'Stock', 'types': ['order']})
            self.assertEqual(status, 403)

    def test_each_change_is_a_line_of_the_types_log(self):
        with self.service() as (base, out):
            ann = self.workspace(base)['ann']
            must(ann.post(GROUPS, {'name': 'Sales', 'types': ['order']}), 'group')
            sales = gid(ann, 'Sales')
            must(ann.post(GROUPS, {'group': sales, 'new_name': 'Orders'}), 'rename')
            must(ann.post(GROUPS, {'group': sales, 'types': []}), 'ungroup')
            lines = [e for e in must(ann.get('/api/workspace/types/order/log', headers={'Accept-Language': 'en'}), 'log')['log'] if e['change'] == 'group_changed']
            self.assertEqual([(e['who'], e['text']) for e in lines], [('Ann', 'Group: Orders → (none)'), ('Ann', 'Group: (none) → Sales')])   # a rename is the group's line
            conn = sqlite3.connect(out / 'workspace.sqlite')
            try:
                stored = conn.execute("SELECT before_json, after_json FROM log WHERE element_id = 'objtype:order' AND change = 'group_changed'").fetchall()
                renamed = conn.execute("SELECT who, element_id, before_json, after_json FROM log WHERE change = 'group_renamed'").fetchall()
            finally:
                conn.close()
            self.assertIn(({'group': None, 'group_id': None}, {'group': 'Sales', 'group_id': sales}), [(json.loads(b), json.loads(a)) for b, a in stored])   # before and after
            self.assertEqual(len(stored), 2)
            self.assertEqual([(w, e, json.loads(b), json.loads(a)) for w, e, b, a in renamed], [('Ann', f'typegroup:{sales}', {'name': 'Sales'}, {'name': 'Orders'})])
            # putting a type in the group it is already in changes nothing and writes nothing
            must(ann.post(GROUPS, {'name': 'Stock', 'types': ['customer']}), 'stock')
            must(ann.post(GROUPS, {'group': gid(ann, 'Stock'), 'types': ['customer']}), 'again')
            lines = [e for e in must(ann.get('/api/workspace/types/customer/log'), 'log')['log'] if e['change'] == 'group_changed']
            self.assertEqual(len(lines), 1)

    # --- hidden is absent --------------------------------------------------------------------------------------------------------------------------------

    def test_a_hidden_type_leaves_no_trace_in_a_readers_groups(self):
        with self.service() as (base, _):
            team = self.workspace(base)
            ann = team['ann']
            must(ann.post(GROUPS, {'name': 'Sales', 'types': ['order', 'customer']}), 'sales')
            sales = gid(ann, 'Sales')
            before = {r: must(team[r].get(GROUPS), r) for r in ('vera', 'lena')}
            must(ann.post(GROUPS, {'group': sales, 'types': ['order', 'customer', 'secret']}), 'secret in sales')
            self.assertEqual(plain(must(ann.get(GROUPS), 'ann')['groups']), [{'name': 'Sales', 'types': ['customer', 'order', 'secret'], 'count': 3}])
            for reader in ('vera', 'lena'):
                self.assertEqual(must(team[reader].get(GROUPS), reader), before[reader], reader)   # not named, not counted
            must(ann.post(GROUPS, {'name': 'Vault', 'types': ['secret']}), 'vault')   # a group of only what they may not see: absent to them
            vault = gid(ann, 'Vault')
            for reader in ('vera', 'lena'):
                self.assertEqual(must(team[reader].get(GROUPS), reader), before[reader], reader)
                hidden = must(team[reader].get(group_map(vault)), reader)
                nowhere = must(team[reader].get(group_map(999)), reader)
                self.assertEqual({**hidden, 'group': {**hidden['group'], 'id': None}}, {**nowhere, 'group': {**nowhere['group'], 'id': None}}, reader)   # drawn as no group
                self.assertIsNone(hidden['group']['name'])   # its name is not told either
                status, _ = team[reader].post(GROUPS, {'group': vault, 'types': ['part']}) if reader == 'lena' else (404, None)
                self.assertEqual(status, 404)   # nor written to: the same refusal as a group that does not exist

    def test_a_limited_builder_cannot_name_or_move_a_type_kept_from_them(self):
        with self.service() as (base, _):
            team = self.workspace(base)
            ann, lena = team['ann'], team['lena']
            must(ann.post(GROUPS, {'name': 'Sales', 'types': ['order', 'secret']}), 'sales')
            sales = gid(ann, 'Sales')
            hidden = lena.post(GROUPS, {'group': sales, 'types': ['secret']})
            absent = lena.post(GROUPS, {'group': sales, 'types': ['nothing']})
            self.assertEqual(hidden[0], 404)
            self.assertEqual(hidden[1]['error'].replace('secret', '?'), absent[1]['error'].replace('nothing', '?'))   # the same refusal as a type that does not exist
            body = must(lena.post(GROUPS, {'group': sales, 'types': []}), 'lena empties what she sees')
            self.assertEqual(body['groups'], [])
            self.assertEqual(must(ann.get(GROUPS), 'ann')['groups'], [{'id': sales, 'name': 'Sales', 'types': ['secret'], 'count': 1}])   # the type kept from her stays

    def test_a_group_of_only_hidden_types_is_never_joined_and_two_of_a_name_stay_two(self):
        """The re-review's repro: Vault = {secret}; lena, who may not see secret, makes a Vault of part. Two groups, not one that holds both."""
        with self.service() as (base, _):
            team = self.workspace(base)
            ann, lena = team['ann'], team['lena']
            must(ann.post(GROUPS, {'name': 'Vault', 'types': ['secret']}), 'ann vault')
            body = must(lena.post(GROUPS, {'name': 'Vault', 'types': ['part']}), 'lena vault')
            self.assertEqual(plain(body['groups']), [{'name': 'Vault', 'types': ['part'], 'count': 1}])
            groups = must(ann.get(GROUPS), 'ann')['groups']
            self.assertEqual(sorted((g['name'], tuple(g['types'])) for g in groups), [('Vault', ('part',)), ('Vault', ('secret',))])
            self.assertEqual(len({g['id'] for g in groups}), 2)
            # a rename onto a name taken only by groups the writer cannot see makes no merge either
            must(lena.post(GROUPS, {'name': 'Stock', 'types': ['customer']}), 'stock')
            must(lena.post(GROUPS, {'group': gid(lena, 'Stock'), 'new_name': 'Vault2'}), 'renamed')
            must(ann.post(GROUPS, {'name': 'Hidden', 'types': ['order']}), 'ann hidden')
            ids = {u['username']: u['id'] for u in must(team['admin'].get('/api/users'), 'users')['users']}
            must(team['admin'].post('/api/workspace/permissions', {'type': 'order', 'visible_to': [ids['ann'], ids['bob']]}), 'order kept from lena')
            must(lena.post(GROUPS, {'group': gid(lena, 'Vault2'), 'new_name': 'Hidden'}), 'onto a name lena sees none of')
            self.assertEqual(sorted((g['name'], tuple(g['types'])) for g in must(ann.get(GROUPS), 'ann')['groups']),
                             [('Hidden', ('customer',)), ('Hidden', ('order',)), ('Vault', ('part',)), ('Vault', ('secret',))])

    # --- grouping changes no answer ----------------------------------------------------------------------------------------------------------------------

    def test_grouping_changes_no_answer(self):
        with self.service() as (base, _):
            team = self.workspace(base)
            ann = team['ann']
            reads = (('GET', '/api/workspace/types', None), ('GET', '/api/workspace/ask', None), ('GET', '/api/workspace/graph/relations', None),
                     ('GET', '/api/workspace/agent/definitions', None), ('POST', '/api/workspace/query', {'text': 'SELECT count(o) FROM (o:order)'}),
                     ('POST', '/api/workspace/query', {'text': 'SELECT c.city, count(o) FROM (o:order)-[order_customer]->(c:customer) GROUP BY c.city'}))

            def read_all():
                return {(r, m, p): without_times(team[r].get(p) if m == 'GET' else team[r].post(p, b)) for r in ('ann', 'vera', 'lena') for m, p, b in reads}
            before = read_all()
            must(ann.post(GROUPS, {'name': 'Sales', 'types': ['order', 'customer', 'secret']}), 'sales')
            must(ann.post(GROUPS, {'name': 'Stock', 'types': ['part']}), 'stock')
            after = read_all()
            for key in before:
                self.assertEqual(after[key], before[key], key)

    # --- the map, filtered -------------------------------------------------------------------------------------------------------------------------------

    def test_the_map_filtered_by_a_group_shows_the_group_and_its_neighbours(self):
        with self.service() as (base, _):
            team = self.workspace(base)
            ann, vera = team['ann'], team['vera']
            must(ann.post(GROUPS, {'name': 'People', 'types': ['customer']}), 'people')
            people = gid(ann, 'People')
            whole = must(vera.get('/api/workspace/graph/relations'), 'whole')
            for reader in (ann, vera):
                graph = must(reader.get(group_map(people)), 'filtered')
                self.assertEqual({n['key']: n['in_group'] for n in graph['nodes']}, {'customer': True, 'order': False})   # part touches nothing; secret is not drawn
                self.assertEqual([e['key'] for e in graph['edges']], ['order_customer'])
                self.assertEqual(graph['group'], {'id': people, 'name': 'People', 'types': 1, 'neighbours': 1})
            filtered = must(vera.get(group_map(people)), 'filtered')
            same = next(n for n in whole['nodes'] if n['key'] == 'customer')
            self.assertEqual({k: v for k, v in next(n for n in filtered['nodes'] if n['key'] == 'customer').items() if k != 'in_group'}, same)   # a node is drawn as on the whole map
            self.assertNotIn('hidden_types', filtered)   # the whole map's count of types kept from the reader is not a group's: the group's map leaves it out
            for unknown in ('999', 'People', '1e3', ''):
                empty = must(vera.get('/api/workspace/graph/relations?group=' + unknown), unknown)
                self.assertEqual((empty['nodes'], empty['edges'], empty['group']['types'], empty['group']['name']), ([], [], 0, None), unknown)

    def test_a_neighbour_kept_from_the_reader_is_not_drawn(self):
        with self.service() as (base, _):
            team = self.workspace(base)
            ann, bob, lena = team['ann'], team['bob'], team['lena']
            must(ann.post('/api/workspace/relations', {'english_name': 'secret_customer', 'name': 'Secret of customer', 'from': 'secret', 'to': 'customer',
                                                       'cardinality': 'many_to_one', 'from_column': 'customer_id', 'to_column': 'customer_id'}), 'relation')
            relation = must(bob.get('/api/workspace/relations/secret_customer'), 'relation page')
            must(bob.post('/api/workspace/relations/confirm', {'id': 'secret_customer', 'version': relation['version'], 'seen': relation['check']['signature']}), 'confirm')
            must(ann.post(GROUPS, {'name': 'People', 'types': ['customer']}), 'people')
            people = gid(ann, 'People')
            self.assertEqual({n['key'] for n in must(ann.get(group_map(people)), 'ann')['nodes']}, {'customer', 'order', 'secret'})
            graph = must(lena.get(group_map(people)), 'lena')
            self.assertEqual({n['key'] for n in graph['nodes']}, {'customer', 'order'})
            self.assertEqual(graph['group'], {'id': people, 'name': 'People', 'types': 1, 'neighbours': 1})


class OneMomentTests(SigningTestCase):
    """The types list, the group counts and a group's map each read the file as one moment (one read transaction): another request that commits between
    their reads cannot give a view no state of the file ever held. The other request's write is made from inside the listing, between its first reads and
    its last, on a connection of its own; the file is in write-ahead-log mode, so the commit goes through while the listing reads."""

    workspace = TypeGroupTests.workspace

    def between(self, out, module, name, sql: list[tuple]):
        """Patch module.name so that, the first time it is called, another connection runs `sql` and commits before it reads."""
        real, done = getattr(module, name), []

        def wrapped(*args, **kwargs):
            if not done:
                done.append(True)
                other = sqlite3.connect(out / 'workspace.sqlite', isolation_level=None, timeout=5)
                try:
                    other.execute('BEGIN IMMEDIATE')
                    for statement, params in sql:
                        other.execute(statement, params)
                    other.execute('COMMIT')
                finally:
                    other.close()
            return real(*args, **kwargs)
        return mock.patch.object(module, name, wrapped), done

    def hide(self, out, team, type_id):
        """A statement that keeps `type_id` from everyone but ann and bob (type_access)."""
        ids = {u['username']: u['id'] for u in must(team['admin'].get('/api/users'), 'users')['users']}
        return ('INSERT INTO type_access(type_id, user_ids_json) VALUES (?, ?) ON CONFLICT(type_id) DO UPDATE SET user_ids_json = excluded.user_ids_json',
                (f'objtype:{type_id}', json.dumps([ids['ann'], ids['bob']])))

    def test_the_types_list_never_lists_a_type_and_counts_it_hidden_at_once(self):
        with self.service() as (base, out):
            team = self.workspace(base)
            patch, done = self.between(out, ontology_server, 'hidden_type_count', [self.hide(out, team, 'part')])   # after the list is read, before the count
            with patch:
                body = must(team['vera'].get('/api/workspace/types'), 'types')
            self.assertEqual(done, [True])
            self.assertEqual(([t['id'] for t in body['types']], body['hidden']), (['customer', 'order', 'part'], 1))   # the moment before the write
            body = must(team['vera'].get('/api/workspace/types'), 'types')
            self.assertEqual(([t['id'] for t in body['types']], body['hidden']), (['customer', 'order'], 2))   # and the one after

    def test_the_group_counts_never_show_a_type_in_a_group_it_never_was_in_for_the_reader(self):
        with self.service() as (base, out):
            team = self.workspace(base)
            must(team['ann'].post(GROUPS, {'name': 'Sales', 'types': ['order', 'customer']}), 'sales')
            before = must(team['vera'].get(GROUPS), 'before')
            # in one commit: part goes into Sales and is kept from vera. Before it, part is hers and in no group; after it, it is not hers.
            sales = gid(team['ann'], 'Sales')
            patch, done = self.between(out, type_groups, '_stored', [self.hide(out, team, 'part'), ('INSERT INTO type_group_member(type_id, group_id) VALUES (?, ?)', ('part', sales))])
            with patch:
                seen = must(team['vera'].get(GROUPS), 'groups')
            self.assertEqual(done, [True])
            self.assertEqual(seen, before)
            self.assertEqual(must(team['vera'].get(GROUPS), 'after')['groups'], before['groups'])
            self.assertEqual(must(team['vera'].get(GROUPS), 'after')['ungrouped'], [])

    def test_a_groups_map_never_draws_a_neighbour_from_before_with_a_group_from_after(self):
        with self.service() as (base, out):
            team = self.workspace(base)
            must(team['ann'].post(GROUPS, {'name': 'Stock', 'types': ['part']}), 'the table exists')
            must(team['ann'].post(GROUPS, {'name': 'People', 'types': ['part']}), 'people')
            people = gid(team['ann'], 'People')   # holds nothing vera sees but part; part is moved out below, so People is empty to her
            must(team['ann'].post(GROUPS, {'group': gid(team['ann'], 'Stock'), 'types': ['part']}), 'part back to stock')
            must(team['ann'].post(GROUPS, {'group': people, 'types': ['secret']}), 'people holds only secret')
            # in one commit: customer goes into People and order is kept from vera. Before it, People is nothing to her; after it, People is customer alone.
            patch, done = self.between(out, type_groups, 'members', [self.hide(out, team, 'order'), ('INSERT INTO type_group_member(type_id, group_id) VALUES (?, ?)', ('customer', people))])
            with patch:
                graph = must(team['vera'].get(group_map(people)), 'map')
            self.assertEqual(done, [True])
            self.assertEqual((graph['nodes'], graph['edges'], graph['group']), ([], [], {'id': people, 'name': None, 'types': 0, 'neighbours': 0}))   # the moment before
            after = must(team['vera'].get(group_map(people)), 'after')
            self.assertEqual(([n['key'] for n in after['nodes']], after['edges']), (['customer'], []))   # the moment after


class ReviewNotesTests(SigningTestCase):
    """The review of a024fdc0: text that cannot be sent, a rename touching hidden logs, look-alike names, and one definition of what a reader sees."""

    workspace = TypeGroupTests.workspace

    def test_a_name_that_cannot_be_encoded_is_refused_not_a_dropped_connection(self):
        with self.service() as (base, _):
            ann = self.workspace(base)['ann']
            must(ann.post(GROUPS, {'name': 'S', 'types': ['order']}), 's')
            for payload in ({'name': 'T', 'types': ['\ud800']}, {'name': '\ud800', 'types': ['order']}, {'group': gid(ann, 'S'), 'new_name': 'a\udfff'}):
                status, body = ann.post(GROUPS, payload)
                self.assertEqual(status, 400, (payload, body))
            status, body = ann.post('/api/workspace/query', {'text': 'SELECT count(o) FROM (o:\ud800)'})   # the shared reply: a refusal, whatever it quotes
            self.assertEqual(status // 100, 4, body)

    def test_a_rename_by_a_limited_builder_writes_nothing_in_a_hidden_types_log(self):
        with self.service() as (base, out):
            team = self.workspace(base)
            must(team['ann'].post(GROUPS, {'name': 'Sales', 'types': ['order', 'secret']}), 'sales')
            sales = gid(team['ann'], 'Sales')
            must(team['lena'].post(GROUPS, {'group': sales, 'new_name': 'Orders'}), 'lena renames')
            self.assertEqual(must(team['ann'].get(GROUPS), 'ann')['groups'], [{'id': sales, 'name': 'Orders', 'types': ['order', 'secret'], 'count': 2}])
            conn = sqlite3.connect(out / 'workspace.sqlite')
            try:
                lena = conn.execute("SELECT element_id, change FROM log WHERE who = 'Lena'").fetchall()
            finally:
                conn.close()
            self.assertEqual(lena, [(f'typegroup:{sales}', 'group_renamed')])

    def test_invisible_and_direction_characters_are_refused_and_one_name_is_one_group(self):
        with self.service() as (base, _):
            ann = self.workspace(base)['ann']
            must(ann.post(GROUPS, {'name': 'Caf\u00e9', 'types': ['order']}), 'cafe')
            for name in ('Caf\u00e9\u200b', 'Caf\u200d\u00e9', '\u202eSales', 'Sales\u2066', '\ufeffSales', 'Sa\u00adles'):
                status, body = ann.post(GROUPS, {'name': name, 'types': ['customer']})
                self.assertEqual(status, 400, (name, body))
            status, body = ann.post(GROUPS, {'name': 'Cafe\u0301', 'types': ['customer']})   # the same name, written decomposed: a second group of it, refused
            self.assertEqual(status, 409, body)
            body = must(ann.post(GROUPS, {'name': 'Big \u00a0  lab', 'types': ['part']}), 'spaces')   # runs of spaces are one space
            self.assertIn('Big lab', [g['name'] for g in body['groups']])
            status, body = ann.post(GROUPS, {'group': gid(ann, 'Big lab'), 'new_name': 'Cafe\u0301'})   # renaming onto another group the writer sees: refused
            self.assertEqual(status, 409, body)

    def test_the_list_and_the_map_count_a_viewers_waiting_type_alike(self):
        with self.service() as (base, _):
            team = self.workspace(base)
            ann, vera = team['ann'], team['vera']
            must(ann.post(GROUPS, {'name': 'Mixed', 'types': ['customer', 'part']}), 'mixed')
            must(ann.post('/api/workspace/datasets/upload', {'files': [{**part('parts.csv', PARTS + 'P1,washer\n'), 'target': 'parts', 'mode': 'overwrite'}]}), 'a repeated key: part waits for another look')
            listed = {t['id']: t for t in must(vera.get('/api/workspace/types'), 'types')['types']}
            self.assertTrue(listed['part'].get('waiting'), listed['part'])
            groups = must(vera.get(GROUPS), 'groups')['groups']
            graph = must(vera.get(group_map(gid(ann, 'Mixed'))), 'map')
            self.assertEqual(plain(groups), [{'name': 'Mixed', 'types': ['customer', 'part'], 'count': 2}])
            self.assertEqual(graph['group']['types'], 2)   # counted as the list counts it
            self.assertEqual({n['key'] for n in graph['nodes'] if n['in_group']}, {'customer'})   # drawn as the whole map draws it: a waiting type is not drawn to a viewer


class LegacyRowsTests(SigningTestCase):
    """Groups kept by name (the table before ids) are moved to groups with ids when the workspace is opened: one group per name, every member kept."""

    def test_name_keyed_rows_become_groups_with_ids(self):
        from ontology_poc_generator.workspace_store import open_workspace
        with self.service() as (base, out):
            team = TypeGroupTests.workspace(self, base)
            conn = sqlite3.connect(out / 'workspace.sqlite', isolation_level=None)
            try:
                conn.execute('CREATE TABLE type_group (type_id TEXT PRIMARY KEY, name TEXT NOT NULL)')
                conn.executemany('INSERT INTO type_group(type_id, name) VALUES (?, ?)', [('order', 'Sales'), ('customer', 'Sales'), ('part', 'Stock')])
            finally:
                conn.close()
            open_workspace(out / 'workspace.sqlite').close()
            groups = must(team['ann'].get(GROUPS), 'ann')['groups']
            self.assertEqual(plain(groups), [{'name': 'Sales', 'types': ['customer', 'order'], 'count': 2}, {'name': 'Stock', 'types': ['part'], 'count': 1}])
            self.assertEqual(len({g['id'] for g in groups}), 2)
            conn = sqlite3.connect(out / 'workspace.sqlite')
            try:
                self.assertEqual([r[1] for r in conn.execute('PRAGMA table_info(type_group)')], ['id', 'name'])
            finally:
                conn.close()
