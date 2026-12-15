"""Per-asset edit rights and custom roles (rights.py, card edit-rights-custom-roles).

A custom role is a named bundle that only narrows Viewer or Builder: `user.role` keeps the base role, so what a person reads (row rules, type lists, the admin
bypass) is decided as before, and a capability it withdraws is refused at the gate (access.TABLE's capability column) or on the asset (rights.may). An edit
list on a type, an agent profile, a function or a board names people and roles; its owner and the admins are always on it. Walked through the real service
with invented tables (articles and tags); "Catalog desk" and "Modeller (no confirm)" are custom roles made here."""
import ast
import json
import re
import sqlite3
import unittest
from pathlib import Path

from ontology_poc_generator import access, rights
from ontology_poc_generator.workspace_store import open_workspace
from tests.test_access import Client
from tests.test_relations_many import ARTICLE, ARTICLES, TAG, TAGS, table
from tests import test_workspace_store as planted   # the module, so its test classes are not collected a second time here
from tests.test_two_person import CODES, SigningTestCase

EN = {'headers': {'Accept-Language': 'en'}}
FUNCTION_CODE = "def process(tables):\n    return [{'id': r['id']} for r in tables['articles']]\n"
FUNCTION = {'english_name': 'article_ids', 'name': 'Article ids', 'description': 'Each article id', 'inputs': [{'name': 'articles', 'type': 'article'}],
            'code': FUNCTION_CODE, 'columns': [{'name': 'id', 'type': 'text'}]}
PROFILE = {'english_name': 'catalog_desk', 'name': 'Catalog desk agent', 'instructions': 'Answer about articles.',
           'scope': {'types': ['article'], 'relations': [], 'views': [], 'measures': []}, 'style': {'language': 'en', 'brevity': 'short', 'units': ''},
           'skills': ['ask_steps']}
BOARD_SPEC = {'components': [{'id': 'n', 'title': 'Articles', 'query': {'type': 'article'}, 'chart': {'kind': 'number'}}]}


class RightsCase(SigningTestCase):
    def world(self, base):
        """Ann (owner of what she puts forward), Bob and Carl (builders), Vera (a viewer); the article and tag types put forward by Ann and confirmed by Bob."""
        team = self.people(base, 'ann', 'bob', 'carl', 'vera', roles={'vera': 'viewer'})
        self.ok(team['ann'].post('/api/workspace/datasets/upload', {'files': [table('articles', ARTICLES), table('tags', TAGS)]}))
        for payload in (ARTICLE, TAG):
            self.ok(team['ann'].post('/api/workspace/types', payload))
            shown = team['bob'].get(f'/api/workspace/types/{payload["english_name"]}')[1]
            self.ok(team['bob'].post('/api/workspace/types/confirm', {'id': payload['english_name'], 'version': shown['version'], 'seen': shown['seen']}))
        ids = {u['username']: u['id'] for u in team['admin'].get('/api/users')[1]['users']}
        return team, ids

    def ok(self, response, status=200):
        self.assertEqual(response[0], status, response[1])
        return response[1]

    def role(self, admin, name, base='builder', without=()):
        caps = self.ok(admin.get('/api/users/roles'))['caps'][base]
        return self.ok(admin.post('/api/users/roles', {'name': name, 'base': base, 'caps': [c for c in caps if c not in without]}))['role']

    def give(self, admin, user_id, role_id, status=200):
        return self.ok(admin.post('/api/users/update', {'id': user_id, 'custom_role': role_id}), status)

    def edit_article(self, client, **more):
        shown = self.ok(client.get('/api/workspace/types/article'))
        return client.post('/api/workspace/types/update', {**ARTICLE, 'id': 'article', 'version': shown['version'], 'description': f'edited {shown["version"]}'}, **more)

    def editors(self, client, kind, asset, status=200, **body):
        """POST /api/workspace/editors with the version of the list as this person reads it now, unless the test gives one (a profile's own) or hands it over."""
        if 'version' not in body and 'owner' not in body:
            body['version'] = self.ok(client.get(f'/api/workspace/editors?kind={kind}&id={asset}'))['version']
        return self.ok(client.post('/api/workspace/editors', {'kind': kind, 'id': asset, **body}, **EN), status)

    def log(self, out, *changes):
        conn = sqlite3.connect(out / 'workspace.sqlite')
        try:
            marks = ','.join('?' * len(changes))
            return conn.execute(f'SELECT who, element_id, change, after_json FROM log WHERE change IN ({marks}) ORDER BY rowid', changes).fetchall()
        finally:
            conn.close()


class BundleTests(unittest.TestCase):
    def test_builtin_bundles_are_derived_from_the_route_table(self):
        viewer = {cap for _, pattern, role, cap in access.TABLE if role == 'viewer' and pattern not in access.BELOW_RANK for cap in access.caps_named(cap)}
        self.assertNotIn('edit_actions', rights.BUILTIN['viewer'])   # a viewer reaches the agent-request route; its handler refuses them (BELOW_RANK)
        self.assertEqual(rights.BUILTIN['viewer'], frozenset(viewer))
        self.assertEqual(rights.BUILTIN['admin'], frozenset(rights.CAPS))
        self.assertIn('confirm', rights.BUILTIN['builder'])
        self.assertNotIn('admin', rights.BUILTIN['builder'])
        self.assertLess(rights.BUILTIN['viewer'], rights.BUILTIN['builder'])

    def test_a_custom_role_cannot_hold_a_cap_outside_its_base(self):
        conn = open_workspace(':memory:')
        root = {'id': 1, 'username': 'root', 'display_name': 'Root', 'role': 'admin'}
        conn.execute("INSERT INTO user(username, display_name, role, created_at) VALUES ('root', 'Root', 'admin', 'now')")
        for payload in ({'name': 'Board viewer', 'base': 'viewer', 'caps': ['edit_boards']}, {'name': 'Super', 'base': 'admin', 'caps': []},
                        {'name': 'Flyer', 'base': 'builder', 'caps': ['fly']}, {'name': 'Admin-ish', 'base': 'builder', 'caps': ['admin']}):
            with self.subTest(payload=payload), self.assertRaises(rights.RightsRefused) as caught:
                rights.define_role(conn, root, payload)
            self.assertEqual(caught.exception.status, 400)
        made = rights.define_role(conn, root, {'name': 'Reader', 'base': 'viewer', 'caps': ['subscribe']})
        with self.assertRaises(rights.RightsRefused):
            rights.change_role(conn, root, {'id': made['id'], 'version': made['version'], 'caps': ['subscribe', 'edit_types']})
        conn.execute("UPDATE role_def SET caps_json = '[\"admin\", \"edit_types\", \"subscribe\"]' WHERE id = ?", (made['id'],))   # written past the checks
        bob = {'id': 2, 'role': 'viewer', 'custom_role': {'id': made['id'], 'name': 'Reader', 'caps': ['admin', 'edit_types', 'subscribe']}}
        self.assertEqual(rights.caps_of(bob), frozenset({'subscribe'}))   # never above the base, whatever is stored
        self.assertFalse(rights.may(conn, bob, 'edit_types').ok)
        conn.close()


class CustomRoleTests(RightsCase):
    def test_modeller_without_confirm_edits_but_cannot_confirm(self):
        with self.service() as (base, out):
            team, ids = self.world(base)
            admin, ann, bob, carl = team['admin'], team['ann'], team['bob'], team['carl']
            modeller = self.role(admin, 'Modeller (no confirm)', without=('confirm',))
            self.give(admin, ids['bob'], modeller['id'])
            me = self.ok(bob.get('/api/auth/me'))['user']
            self.assertEqual((me['role'], me['custom_role']['name']), ('builder', 'Modeller (no confirm)'))   # the base role is kept
            self.ok(self.edit_article(bob))   # he edits types
            shown = self.ok(bob.get('/api/workspace/types/article'))
            status, body = bob.post('/api/workspace/types/confirm', {'id': 'article', 'version': shown['version'], 'seen': shown['seen']}, **EN)
            self.assertEqual((status, body['code']), (403, 'role'), body)
            self.assertEqual(body['error'], 'Your role, Modeller (no confirm), does not include confirming.')
            status, body = bob.post('/api/workspace/queue/confirm', {'element': 'objtype:article', 'version': shown['version'], 'seen': shown['seen']})
            self.assertEqual((status, body['code']), (403, 'role'), body)
            self.assertEqual(body['error'], '你的角色「Modeller (no confirm)」不含确认。')
            self.ok(carl.post('/api/workspace/types/confirm', {'id': 'article', 'version': shown['version'], 'seen': shown['seen']}))   # a plain builder still confirms
            self.assertEqual(self.ok(ann.get('/api/auth/me'))['user'].get('custom_role'), None)

    def test_no_role_makes_a_token_confirm(self):
        with self.service() as (base, out):
            team, ids = self.world(base)
            admin = team['admin']
            desk = self.role(admin, 'Catalog desk')
            self.give(admin, ids['bob'], desk['id'])
            bearers = {}
            for name in ('vera', 'carl', 'bob'):
                made = self.ok(admin.post('/api/users/tokens', {'user_id': ids[name], 'label': 'agent', 'scope': 'all'}))
                bearers[name] = made['token']
            bearers['root'] = self.ok(admin.post('/api/auth/tokens', {'label': 'own'}))['token']
            for name, token in bearers.items():
                for path in access.PERSON_ONLY_POSTS:
                    status, body = Client(base).post(path, {}, headers={'Authorization': f'Bearer {token}'}, origin=None)
                    self.assertEqual(status, 403, (name, path, body))
                    if name != 'vera':   # a viewer's token is refused by role first, as before
                        self.assertTrue(body.get('needs_person'), (name, path, body))

    def test_the_last_admin_cannot_take_a_custom_role_or_be_disabled(self):
        with self.service() as (base, out):
            team, ids = self.world(base)
            admin = team['admin']
            desk = self.role(admin, 'Catalog desk')
            self.give(admin, ids['root'], desk['id'], 400)   # one's own: a demotion, and the last admin
            self.ok(admin.post('/api/users', {'username': 'deputy', 'display_name': 'Deputy', 'role': 'admin', 'password': 'first password 1'}))
            deputy_id = self.ok(admin.get('/api/users'))['users'][-1]['id']
            moved = self.give(admin, deputy_id, desk['id'])['user']   # an admin given a custom role is demoted to its base
            self.assertEqual((moved['role'], moved['custom_role']['name']), ('builder', 'Catalog desk'))
            self.give(admin, ids['root'], desk['id'], 400)
            self.ok(admin.post('/api/users/disable', {'id': ids['root'], 'disabled': True}), 400)
            self.assertEqual(self.ok(admin.get('/api/auth/me'))['user']['role'], 'admin')

    def test_a_held_role_cannot_be_deleted_or_rebased(self):
        with self.service() as (base, out):
            team, ids = self.world(base)
            admin = team['admin']
            desk = self.role(admin, 'Catalog desk')
            self.give(admin, ids['bob'], desk['id'])
            status, body = admin.post('/api/users/roles/delete', {'id': desk['id'], 'version': desk['version']}, **EN)
            self.assertEqual(status, 409, body)
            self.assertIn('1 person', body['error'])
            status, body = admin.post('/api/users/roles/update', {'id': desk['id'], 'version': desk['version'], 'base': 'viewer', 'caps': []})
            self.assertEqual(status, 409, body)
            listed = self.ok(admin.get('/api/users/roles'))['roles']
            self.assertEqual([(r['name'], r['holders']) for r in listed], [('Catalog desk', 1)])
            self.give(admin, ids['bob'], None)
            self.ok(admin.post('/api/users/roles/delete', {'id': desk['id'], 'version': desk['version']}))
            self.assertEqual(self.ok(admin.get('/api/users/roles'))['roles'], [])

    def test_only_an_admin_at_the_page_defines_or_assigns_roles(self):
        with self.service() as (base, out):
            team, ids = self.world(base)
            admin, ann = team['admin'], team['ann']
            self.assertEqual(ann.get('/api/users/roles')[0], 403)
            self.assertEqual(ann.post('/api/users/roles', {'name': 'x', 'base': 'builder', 'caps': []})[0], 403)
            token = self.ok(admin.post('/api/auth/tokens', {'label': 'own'}))['token']
            status, body = Client(base).post('/api/users/roles', {'name': 'x', 'base': 'builder', 'caps': []}, headers={'Authorization': f'Bearer {token}'}, origin=None)
            self.assertEqual(status, 403, body)

    def test_a_custom_role_never_bypasses_a_row_rule(self):
        with self.service() as (base, out):
            team, ids = self.world(base)
            admin, bob = team['admin'], team['bob']
            self.ok(admin.post('/api/workspace/row-rules', {'type': 'article', 'rules': [{'column': 'id', 'value': 'A1', 'user_ids': [ids['bob']]},
                                                                                    {'column': '', 'value': '', 'user_ids': [ids['ann'], ids['carl']]}]}))
            before = bob.get('/api/workspace/types/article/objects')
            self.assertEqual(before[0], 200, before[1])
            everything = self.role(admin, 'Every builder cap')
            self.give(admin, ids['bob'], everything['id'])
            self.assertEqual(bob.get('/api/workspace/types/article/objects'), before)
            self.assertEqual(len(before[1]['rows']), 1)


class EditListTests(RightsCase):
    def test_types(self):
        """No list keeps today's rule; a builder off the list is refused with code list; on it by role, he edits; the owner and admins cannot be taken off."""
        with self.service() as (base, out):
            team, ids = self.world(base)
            admin, ann, bob, carl, vera = (team[n] for n in ('admin', 'ann', 'bob', 'carl', 'vera'))
            self.ok(self.edit_article(carl))   # no list: every builder
            self.assertNotIn('edit_blocked', self.ok(carl.get('/api/workspace/types/article')))
            desk = self.role(admin, 'Catalog desk')
            self.give(admin, ids['bob'], desk['id'])
            self.editors(carl, 'type', 'article', 403, roles=[f'role:{desk["id"]}'])   # only the owner and admins set the list
            shown = self.editors(ann, 'type', 'article', roles=[f'role:{desk["id"]}'])
            self.assertEqual((shown['owner']['name'], shown['roles'][0]['name'], shown['may_change']), ('Ann', 'Catalog desk', True))
            status, body = self.edit_article(carl, **EN)
            self.assertEqual((status, body['code']), (403, 'list'), body)
            self.assertEqual(body['error'], 'Only Ann (owner), Catalog desk and admins edit this type.')
            blocked = self.ok(carl.get('/api/workspace/types/article', **EN))['edit_blocked']
            self.assertEqual((blocked['code'], blocked['text']), ('list', 'Only Ann (owner), Catalog desk and admins edit this type.'))
            self.assertEqual(blocked['ask'], ['Ann', '管理员'])
            self.assertEqual(self.ok(carl.get('/api/workspace/types/article'))['edit_blocked']['text'], '只有 Ann（主人）、Catalog desk 和管理员能改这个类型。')
            status, body = carl.post('/api/workspace/types/privacy', {'id': 'article', 'column': 'title', 'hide_values': True})
            self.assertEqual((status, body.get('code')), (403, 'list'), body)
            self.ok(self.edit_article(bob))   # on the list by role
            self.ok(self.edit_article(ann))
            self.ok(self.edit_article(admin))
            shown = self.editors(ann, 'type', 'article', people=[], roles=[])   # the owner and admins stay on an emptied list
            self.assertEqual((shown['owner']['name'], shown['people'], shown['roles']), ('Ann', [], []))
            self.ok(self.edit_article(ann))
            self.ok(self.edit_article(admin))
            self.assertEqual(self.edit_article(bob)[0], 403)
            shown = self.editors(ann, 'type', 'article', people=[ids['vera']])
            self.assertEqual(shown['warnings'], ['Vera is a viewer: being on this list lets them edit nothing.'])
            self.assertNotIn('edit_blocked', vera.get('/api/workspace/types/article')[1])   # a viewer is told nothing new on the page
            self.assertEqual(self.ok(carl.get('/api/workspace/editors?kind=type&id=article'))['can_edit'], False)
            self.assertEqual(carl.get('/api/workspace/editors?kind=type&id=nothing')[0], 404)

    def test_profiles(self):
        with self.service() as (base, out):
            team, ids = self.world(base)
            admin, ann, bob, carl = team['admin'], team['ann'], team['bob'], team['carl']
            made = self.ok(ann.post('/api/workspace/profiles', PROFILE))
            made = self.ok(bob.post('/api/workspace/profiles/confirm', {'id': made['id'], 'version': made['version']}))
            made = self.ok(carl.post('/api/workspace/profiles/update', {'id': made['id'], 'version': made['version'], 'instructions': 'Short answers.'}))   # no list: every builder
            self.editors(carl, 'profile', 'catalog_desk', 403, version=made['version'], people=[ids['bob']])
            shown = self.editors(ann, 'profile', 'catalog_desk', version=made['version'], people=[ids['bob']])
            self.assertEqual([p['name'] for p in shown['people']], ['Bob'])
            profile = self.ok(ann.get('/api/workspace/profiles/catalog_desk'))
            self.assertEqual(profile['state'], 'checked')   # a change of its editors is an edit another person confirms
            status, body = carl.post('/api/workspace/profiles/update', {'id': 'catalog_desk', 'version': profile['version'], 'instructions': 'x'}, **EN)
            self.assertEqual((status, body['code']), (403, 'list'), body)
            self.assertEqual(body['error'], 'Only Ann (owner), Bob and admins edit this agent profile.')
            profile = self.ok(bob.post('/api/workspace/profiles/update', {'id': 'catalog_desk', 'version': profile['version'], 'instructions': 'By Bob.'}))
            profile = self.ok(admin.post('/api/workspace/profiles/update', {'id': 'catalog_desk', 'version': profile['version'], 'instructions': 'By root.'}))
            shown = self.editors(ann, 'profile', 'catalog_desk', version=profile['version'], people=[])
            self.assertEqual(shown['owner']['name'], 'Ann')
            profile = self.ok(ann.get('/api/workspace/profiles/catalog_desk'))
            self.ok(ann.post('/api/workspace/profiles/update', {'id': 'catalog_desk', 'version': profile['version'], 'instructions': 'By Ann.'}))

    def test_functions(self):
        with self.service() as (base, out):
            team, ids = self.world(base)
            admin, ann, bob, carl = team['admin'], team['ann'], team['bob'], team['carl']
            made = self.ok(ann.post('/api/workspace/functions', FUNCTION))
            made = self.ok(carl.post('/api/workspace/functions/update', {'id': 'article_ids', 'version': made['version'], 'description': 'By Carl'}))   # no list
            desk = self.role(admin, 'Catalog desk')
            self.give(admin, ids['bob'], desk['id'])
            self.editors(ann, 'function', 'article_ids', roles=[f'role:{desk["id"]}'])
            status, body = carl.post('/api/workspace/functions/update', {'id': 'article_ids', 'version': made['version'], 'description': 'Again'}, **EN)
            self.assertEqual((status, body['code']), (403, 'list'), body)
            self.assertEqual(body['error'], 'Only Ann (owner), Catalog desk and admins edit this function.')
            made = self.ok(bob.post('/api/workspace/functions/update', {'id': 'article_ids', 'version': made['version'], 'description': 'By Bob'}))
            self.editors(ann, 'function', 'article_ids', roles=[])
            made = self.ok(ann.post('/api/workspace/functions/update', {'id': 'article_ids', 'version': made['version'], 'description': 'By Ann'}))
            self.ok(admin.post('/api/workspace/functions/update', {'id': 'article_ids', 'version': made['version'], 'description': 'By root'}))

    def test_boards(self):
        with self.service() as (base, out):
            team, ids = self.world(base)
            admin, ann, bob, carl = team['admin'], team['ann'], team['bob'], team['carl']
            board = self.ok(ann.post('/api/workspace/dashboards', {'name': 'Catalog', 'spec': BOARD_SPEC, 'scope': 'everyone'}))
            status, body = carl.post('/api/workspace/dashboards/update', {'id': board['id'], 'version': board['version'], 'name': 'Carl', 'spec': BOARD_SPEC, 'scope': 'everyone'})
            self.assertEqual((status, body), (403, {'error': '只有看板的主人或管理员能改它'}))   # no list: the owner and admins, word for word as today
            self.editors(ann, 'board', board['id'], people=[ids['carl']])
            detail = self.ok(carl.get(f'/api/workspace/dashboards/{board["id"]}'))
            self.assertEqual(detail['spec'], self.ok(ann.get(f'/api/workspace/dashboards/{board["id"]}'))['spec'])   # an editor reads what the board is made of
            board = self.ok(carl.post('/api/workspace/dashboards/update', {'id': board['id'], 'version': detail['version'], 'name': 'Carl', 'spec': BOARD_SPEC, 'scope': 'everyone'}))
            status, body = bob.post('/api/workspace/dashboards/update', {'id': board['id'], 'version': board['version'], 'name': 'Bob', 'spec': BOARD_SPEC, 'scope': 'everyone'}, **EN)
            self.assertEqual((status, body['code']), (403, 'list'), body)
            self.assertEqual(body['error'], 'Only Ann (owner), Carl and admins edit this board.')
            self.editors(ann, 'board', board['id'], people=[])
            self.ok(ann.post('/api/workspace/dashboards/update', {'id': board['id'], 'version': board['version'], 'name': 'Ann', 'spec': BOARD_SPEC, 'scope': 'everyone'}))
            self.assertEqual(carl.post('/api/workspace/dashboards/delete', {'id': board['id']})[0], 403)
            self.ok(admin.post('/api/workspace/dashboards/delete', {'id': board['id']}))

    def test_use_by_role_opens_the_asset_but_not_more_rows(self):
        with self.service() as (base, out):
            team, ids = self.world(base)
            admin, ann, bob, carl = team['admin'], team['ann'], team['bob'], team['carl']
            desk = self.role(admin, 'Catalog desk')
            self.give(admin, ids['bob'], desk['id'])
            self.ok(admin.post('/api/workspace/row-rules', {'type': 'article', 'rules': [{'column': 'id', 'value': 'A1', 'user_ids': [ids['bob']]},
                                                                                    {'column': '', 'value': '', 'user_ids': [ids['ann'], ids['carl']]}]}))
            made = self.ok(ann.post('/api/workspace/profiles', {**PROFILE, 'access': {'people': [], 'roles': [f'role:{desk["id"]}']}}))
            self.ok(carl.post('/api/workspace/profiles/confirm', {'id': made['id'], 'version': made['version']}))
            self.ok(bob.get('/api/workspace/profiles/catalog_desk'))
            self.assertEqual(team['vera'].get('/api/workspace/profiles/catalog_desk')[0], 404)
            board = self.ok(ann.post('/api/workspace/dashboards', {'name': 'Catalog', 'spec': BOARD_SPEC, 'scope': 'named', 'visible_to': [f'role:{desk["id"]}']}))
            self.assertEqual(carl.get(f'/api/workspace/dashboards/{board["id"]}')[0], 404)
            data = self.ok(bob.post('/api/workspace/dashboards/data', {'id': board['id']}))
            self.assertEqual(data['components'][0]['result']['value'], 1)   # Bob's one row, not the five
            self.assertEqual(self.ok(ann.post('/api/workspace/dashboards/data', {'id': board['id']}))['components'][0]['result']['value'], 5)

    def test_every_rights_change_writes_its_log_line(self):
        with self.service() as (base, out):
            team, ids = self.world(base)
            admin, ann = team['admin'], team['ann']
            desk = self.role(admin, 'Catalog desk')
            desk = self.ok(admin.post('/api/users/roles/update', {'id': desk['id'], 'version': desk['version'], 'caps': ['edit_types']}))['role']
            self.give(admin, ids['bob'], desk['id'])
            self.editors(ann, 'type', 'article', roles=[f'role:{desk["id"]}'])
            self.editors(admin, 'type', 'article', owner=ids['carl'])
            self.give(admin, ids['bob'], None)
            self.editors(admin, 'type', 'article', people=[], roles=[])   # a role a list names is not deleted
            self.ok(admin.post('/api/users/roles/delete', {'id': desk['id'], 'version': desk['version']}))
            lines = self.log(out, 'role_defined', 'role_changed', 'role_deleted', 'custom_role_assigned', 'editors_changed', 'owner_changed')
            self.assertEqual([(who, element, change) for who, element, change, _ in lines], [
                ('root', f'role:{desk["id"]}', 'role_defined'), ('root', f'role:{desk["id"]}', 'role_changed'), ('root', f'user:{ids["bob"]}', 'custom_role_assigned'),
                ('Ann', 'objtype:article', 'editors_changed'), ('管理员', 'objtype:article', 'owner_changed'), ('root', f'user:{ids["bob"]}', 'custom_role_assigned'),
                ('管理员', 'objtype:article', 'editors_changed'), ('root', f'role:{desk["id"]}', 'role_deleted')])
            changed = json.loads(lines[1][3])
            self.assertEqual((changed['caps']['to'], changed['holders']), (['edit_types'], []))
            self.assertEqual(json.loads(lines[4][3]), {'from': 'Ann', 'to': 'Carl'})


PACKAGE = Path(access.__file__).parent
# SQL that writes a confirmation, an approval or a checked number in a person's name: a confirmer, a decider, a checked number, or a state set in an UPDATE's SET
# or an INSERT's columns, written out ('confirmed') or as a parameter (state = ?, which may carry 'confirmed').
CONFIRMING_SQL = re.compile(r"(\bconfirmed_by\s*=|INSERT[^;]*\b(confirmed_by|decided_by)\b|INSERT INTO checked_number|\bdecided_by\s*=)", re.S)
SET_PART = re.compile(r"\bSET\b((?:(?!\bWHERE\b).)*)", re.S)
INSERTED_COLUMNS = re.compile(r"\bINSERT\b[^(;]*\(([^)]*)\)", re.S)


def confirming(sql: str) -> bool:
    """Whether this SQL may write a confirmation: CONFIRMING_SQL, or a state set (to 'confirmed' or to a parameter) outside a WHERE."""
    if CONFIRMING_SQL.search(sql):
        return True
    if any(re.search(r"\bstate\s*=\s*(\?|'confirmed')", part) for part in SET_PART.findall(sql)):
        return True
    return any(re.search(r'\bstate\b', columns) for columns in INSERTED_COLUMNS.findall(sql))
# Each function that runs such SQL, and either the capability it checks first (rights.withheld) or why it needs none.
CONFIRM_WRITERS = {
    ('workspace_store', 'element_state_writes'): 'confirm',   # every definition: types, views, derived, relations, pipelines, actions, documents, rule items, profiles, functions, templates, the early screen
    ('object_types', 'write_confirmation'): 'confirm',
    ('cited_rules', 'confirm_note'): 'confirm',
    ('needed_questions', 'confirm'): 'confirm',
    ('checked_numbers', '_insert'): 'confirm',
    ('object_actions', '_write_state'): 'decide_actions',
    ('action_batches', '_approve'): 'decide_actions',   # a batch's approval: the decider of the batch, its children through _write_state
    ('action_batches', '_set_inside'): 'decide_actions',   # a batch rejected (or withdrawn, needing another look: no decision, nothing withheld)
    ('workspace_store', 'restore_if_back'): 'puts back a confirmation made earlier by its own confirmer, when an edit is undone: nobody confirms anew',
    ('needed_questions', 'update'): 'puts back the confirmation as it stood when an edit is undone, or clears it: nobody confirms anew',
    ('needed_questions', 'write'): "a new question is written as proposed, or as waiting for an expectation: nobody confirms it here",
    ('object_actions', 'insert_record'): 'a request is filed as pending, for a person with decide_actions to approve',
    ('skill_library', 'decide'): 'confirm',   # a waiting script run approved or rejected: the capability of confirming, as the route asks it
    ('memory_items', 'write_decision'): 'confirm',   # a memory item confirmed, rejected, replaced or kept: the capability of confirming, as the route asks it
    ('memory_items', 'write_candidates'): 'a proposal is filed as a candidate or held: no one confirms it here, and a use of it waits for a person with confirm',
    ('memory_items', 'write_edit'): 'an edit puts the item back to a candidate and clears who confirmed it: nobody confirms anew',
    ('skill_library', '_finish'): 'the state of a script run (ran, failed), written by the person who asked it: a run is not a confirmation',
    ('writeback', '_insert'): 'a send to another system queued or skipped after an approval: the state of a send, not a confirmation',
    ('writeback', 'resend'): 'a finished send queued again: the state of a send, not a confirmation',
    ('change_preview', 'as_last_confirmed'): 'on a copy of the workspace that is thrown away',
    ('change_preview', '_unmoved'): 'on a copy of the workspace that is thrown away',
}


def confirming_functions(sources: dict[str, str] | None = None) -> set:
    """Every (module, function) whose body runs SQL that may write a confirmation in a person's name (confirming), in the package or in `sources` ({module: text})."""
    sources = sources if sources is not None else {f.stem: f.read_text(encoding='utf-8') for f in PACKAGE.glob('*.py')}
    found = set()
    for module, text in sources.items():
        tree = ast.parse(text)
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                direct = [n for n in ast.walk(node) if isinstance(n, ast.Constant) and isinstance(n.value, str) and re.search(r'\b(INSERT|UPDATE)\b', n.value)]
                if any(confirming(n.value) for n in direct) and not any(
                        isinstance(inner, (ast.FunctionDef, ast.AsyncFunctionDef)) and inner is not node and any(n in list(ast.walk(inner)) for n in direct) for inner in ast.walk(node)):
                    found.add((module, node.name))
    return found


def unguarded(found: set, sources: dict[str, str] | None = None) -> list:
    """What the sweep says is wrong: a writer not listed in CONFIRM_WRITERS, or one listed with a capability that does not ask rights.withheld for it."""
    wrong = sorted(found - set(CONFIRM_WRITERS))
    for (module, name), cap in CONFIRM_WRITERS.items():
        if cap not in rights.CAPS or (module, name) not in found:
            continue
        text = (sources or {}).get(module) or (PACKAGE / f'{module}.py').read_text(encoding='utf-8')
        node = next(n for n in ast.walk(ast.parse(text)) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == name)
        if f"withheld('{cap}'" not in ast.get_source_segment(text, node):
            wrong.append((module, name))
    return wrong


class NoConfirmAnywhereTests(RightsCase):
    def test_every_writer_of_a_confirmation_checks_the_role(self):
        """The sweep: every function that writes a confirmed state, a confirmer, a decider or a checked number is listed, and each one that a person's act reaches
        asks rights.withheld for its capability before it writes. A new writer fails here until it is listed."""
        found = confirming_functions()
        self.assertEqual(sorted(set(CONFIRM_WRITERS) - found), [], 'a listed writer the sweep no longer finds: drop it from the list')
        self.assertEqual(unguarded(found), [], 'a function writes a confirmation: check rights.withheld in it, or list why not')

    def test_the_sweep_finds_a_planted_writer_that_sets_the_state_as_a_parameter(self):
        planted_source = ('''def sneaky(conn, element_id):\n    conn.execute('UPDATE element_state SET state = ?, version = version + 1 WHERE element_id = ? AND state = ?', ('''
                          '''"confirmed", element_id, "proposed"))\n'''
                          '''def reader(conn):\n    conn.execute('UPDATE element_state SET reason = ? WHERE element_id = ? AND state = ?', (None, 1, "x"))\n'''
                          '''def inserter(conn, row):\n    conn.execute('INSERT INTO action_record(action_id, state, note) VALUES (?, ?, ?)', row)\n''')
        found = confirming_functions({'planted': planted_source})
        self.assertEqual(found, {('planted', 'sneaky'), ('planted', 'inserter')})   # a state in a WHERE alone is a read of it, not a write
        self.assertEqual(unguarded(found), [('planted', 'inserter'), ('planted', 'sneaky')])

    def test_a_confirmer_whose_role_lost_confirm_cannot_change_what_they_confirmed(self):
        with self.service(gateway=planted.PlantedDraftModel()) as (base, out):
            team, ids = self.world(base)
            admin, bob = team['admin'], team['bob']
            run = self.build(bob)
            self.ok(bob.post('/api/ontology/code-meanings', {'saved_as': run['saved_as'], 'id': 'code_meaning:订单.状态码', 'values': CODES}))   # a plain builder confirms
            self.give(admin, ids['bob'], self.role(admin, 'Modeller (no confirm)', without=('confirm',))['id'])
            changed = [{**CODES[0], 'label': '处理中'}, *CODES[1:]]
            status, body = bob.post('/api/ontology/code-meanings', {'saved_as': run['saved_as'], 'id': 'code_meaning:订单.状态码', 'values': changed}, **EN)
            self.assertEqual((status, body.get('code')), (403, 'role'), body)
            conn = sqlite3.connect(out / 'workspace.sqlite')
            stored = conn.execute("SELECT content_json, version FROM element_state WHERE element_id LIKE 'property:%:订单.状态码'").fetchall()
            conn.close()
            self.assertEqual(len(stored), 1, stored)
            self.assertNotIn('处理中', stored[0][0])
            self.assertEqual(stored[0][1], 1)

    def test_a_role_without_confirm_confirms_nothing_on_the_early_screen(self):
        with self.service(gateway=planted.PlantedDraftModel()) as (base, out):
            team, ids = self.world(base)
            admin, bob = team['admin'], team['bob']
            self.give(admin, ids['bob'], self.role(admin, 'Modeller (no confirm)', without=('confirm',))['id'])
            run = self.build(bob)
            mine = "SELECT element_id FROM element_state WHERE state = 'confirmed' AND (confirmed_by = 'Bob' OR element_id LIKE '%有效订单%')"
            conn = sqlite3.connect(out / 'workspace.sqlite')
            before = conn.execute(mine).fetchall()
            conn.close()
            status, body = bob.post('/api/ontology/code-meanings', {'saved_as': run['saved_as'], 'id': 'code_meaning:订单.状态码', 'values': CODES}, **EN)
            self.assertEqual((status, body.get('code')), (403, 'role'), body)
            self.assertEqual(body['error'], 'Your role, Modeller (no confirm), does not include confirming.')
            self.ok(team['carl'].post('/api/ontology/code-meanings', {'saved_as': run['saved_as'], 'id': 'code_meaning:订单.状态码', 'values': CODES}))   # a builder still does, so the view below has its meanings
            status, body = bob.post('/api/ontology/views', {'saved_as': run['saved_as'], 'name': '有效订单', 'kind': 'filter', 'base': '订单', 'column': '状态码', 'op': 'is_not',
                                                           'label': '已取消'})
            self.assertEqual(status, 200, body)   # putting a view forward is not confirming it
            waiting = {v['name']: v for v in body['proposed_views']}['有效订单']
            self.give(admin, ids['carl'], self.role(admin, 'Reviewer (no confirm)', without=('confirm',))['id'])
            status, body = team['carl'].post('/api/ontology/views', {'saved_as': run['saved_as'], 'confirm': '有效订单', 'version': waiting['version']}, **EN)
            self.assertEqual((status, body.get('code')), (403, 'role'), body)
            self.assertEqual(body['error'], 'Your role, Reviewer (no confirm), does not include confirming.')
            conn = sqlite3.connect(out / 'workspace.sqlite')
            confirmed = conn.execute(mine).fetchall()
            conn.close()
            self.assertEqual(confirmed, before)   # the types Bob confirmed while the world was made, nothing since

    def test_a_role_without_edit_actions_files_no_agent_request_and_the_ai_routes_follow_the_list(self):
        self.assertEqual(access.route_cap('POST', '/api/workspace/agent-requests'), 'edit_actions')
        with self.service() as (base, out):
            team, ids = self.world(base)
            admin, ann, carl = team['admin'], team['ann'], team['carl']
            no_actions = self.role(admin, 'No actions', without=('edit_actions',))
            self.give(admin, ids['bob'], no_actions['id'])
            token = self.ok(admin.post('/api/users/tokens', {'user_id': ids['bob'], 'label': 'agent', 'scope': 'all'}))['token']
            status, body = Client(base).post('/api/workspace/agent-requests', {}, headers={'Authorization': f'Bearer {token}'}, origin=None)
            self.assertEqual((status, body.get('code')), (403, 'role'), body)
            desk = self.role(admin, 'Catalog desk')
            self.editors(ann, 'type', 'article', roles=[f'role:{desk["id"]}'])
            for route in ('/derived/ai', '/derived/ai/update', '/derived/ai/label', '/derived/ai/recompute', '/derived/ai/draw', '/derived/ai/review'):
                status, body = carl.post(f'/api/workspace/types{route}', {'type': 'article', 'english_name': 'x'})
                self.assertEqual((status, body.get('code')), (403, 'list'), (route, body))

    def test_an_owner_whose_role_lost_the_edit_capability_cannot_change_the_list(self):
        with self.service() as (base, out):
            team, ids = self.world(base)
            admin, ann = team['admin'], team['ann']
            self.give(admin, ids['ann'], self.role(admin, 'No types', without=('edit_types',))['id'])
            status, body = ann.post('/api/workspace/editors', {'kind': 'type', 'id': 'article', 'people': [ids['carl']]})
            self.assertEqual(status, 403, body)
            self.assertEqual(self.ok(ann.get('/api/workspace/editors?kind=type&id=article'))['may_change'], False)


class ListUpkeepTests(RightsCase):
    """What keeps an edit list working as people and roles come and go, and two people changing it at once."""

    def test_a_role_a_list_names_is_not_deleted_and_a_list_naming_a_gone_role_still_saves(self):
        with self.service() as (base, out):
            team, ids = self.world(base)
            admin, ann = team['admin'], team['ann']
            desk = self.role(admin, 'Catalog desk')
            key = f'role:{desk["id"]}'
            self.editors(ann, 'type', 'article', roles=[key])
            board = self.ok(ann.post('/api/workspace/dashboards', {'name': 'Catalog', 'spec': BOARD_SPEC, 'scope': 'named', 'visible_to': [key]}))
            made = self.ok(ann.post('/api/workspace/profiles', {**PROFILE, 'access': {'people': [], 'roles': [key]}}))
            status, body = admin.post('/api/users/roles/delete', {'id': desk['id'], 'version': desk['version']}, **EN)
            self.assertEqual(status, 409, body)
            self.assertEqual(body['error'], 'Lists still name this role: who can edit the type article; who can see the board Catalog; who can use the agent profile '
                                            'catalog_desk. Take it off them first.')
            self.editors(ann, 'type', 'article', people=[], roles=[])
            status, body = admin.post('/api/users/roles/delete', {'id': desk['id'], 'version': desk['version']}, **EN)
            self.assertNotIn('type article', body['error'])
            conn = sqlite3.connect(out / 'workspace.sqlite')   # a role deleted before this check existed: lists that still name it
            with conn:
                conn.execute("UPDATE asset_editors SET roles_json = ? WHERE kind = 'type' AND asset_id = 'article'", (json.dumps([key]),))
                conn.execute('DELETE FROM role_def WHERE id = ?', (desk['id'],))
            conn.close()
            shown = self.ok(ann.get('/api/workspace/editors?kind=type&id=article', **EN))
            self.assertEqual(shown['roles'], [{'id': key, 'name': 'Deleted role', 'gone': True}])
            shown = self.editors(ann, 'type', 'article', people=[ids['carl']], roles=[key])   # kept as it was, a new name beside it
            self.assertEqual([p['name'] for p in shown['people']], ['Carl'])
            self.editors(ann, 'type', 'article', 400, people=[], roles=[key, 'role:999'])   # a role newly named must exist
            self.ok(ann.post('/api/workspace/dashboards/update', {'id': board['id'], 'version': board['version'], 'name': 'Catalog 2', 'spec': BOARD_SPEC, 'scope': 'named',
                                                                  'visible_to': [key]}))
            self.ok(ann.post('/api/workspace/profiles/update', {'id': made['id'], 'version': made['version'], 'instructions': 'Still saves.'}))

    def test_a_disabled_person_on_a_list_blocks_no_save(self):
        with self.service() as (base, out):
            team, ids = self.world(base)
            admin, ann = team['admin'], team['ann']
            made = self.ok(ann.post('/api/workspace/profiles', PROFILE))
            made = self.ok(team['bob'].post('/api/workspace/profiles/confirm', {'id': made['id'], 'version': made['version']}))
            self.editors(ann, 'profile', 'catalog_desk', version=made['version'], people=[ids['carl']])
            self.editors(ann, 'type', 'article', people=[ids['carl']])
            self.ok(admin.post('/api/users/disable', {'id': ids['carl'], 'disabled': True}))
            shown = self.ok(ann.get('/api/workspace/editors?kind=type&id=article', **EN))
            self.assertEqual(shown['people'], [{'id': ids['carl'], 'name': 'Carl', 'disabled': True}])
            shown = self.editors(ann, 'type', 'article', people=[ids['carl'], ids['bob']])   # Carl was there: kept; Bob is new and active
            self.assertEqual([p['name'] for p in shown['people']], ['Bob', 'Carl'])
            self.editors(ann, 'type', 'article', 400, people=[ids['bob'], ids['carl'], 999])   # someone newly named must be there and active
            profile = self.ok(ann.get('/api/workspace/profiles/catalog_desk'))
            self.ok(admin.post('/api/workspace/profiles/update', {'id': 'catalog_desk', 'version': profile['version'], 'instructions': 'By root.'}))
            self.ok(admin.post('/api/users/disable', {'id': ids['vera'], 'disabled': True}))
            self.editors(ann, 'type', 'article', 400, people=[ids['bob'], ids['carl'], ids['vera']])

    def test_a_list_changed_since_it_was_read_is_not_overwritten(self):
        with self.service() as (base, out):
            team, ids = self.world(base)
            admin, ann = team['admin'], team['ann']
            read = self.ok(ann.get('/api/workspace/editors?kind=type&id=article'))
            self.assertEqual(read['version'], 0)   # no list yet
            self.editors(admin, 'type', 'article', version=read['version'], people=[ids['bob']])
            status, body = ann.post('/api/workspace/editors', {'kind': 'type', 'id': 'article', 'version': read['version'], 'people': [ids['carl']]}, **EN)
            self.assertEqual(status, 409, body)
            self.assertEqual(body['error'], 'Who can edit it was changed after you looked. Refresh and change it again.')
            self.assertEqual(ann.post('/api/workspace/editors', {'kind': 'type', 'id': 'article', 'people': [ids['carl']]})[0], 400)   # no version: refused
            shown = self.editors(ann, 'type', 'article', people=[ids['carl']])
            self.assertEqual(([p['name'] for p in shown['people']], shown['version']), (['Carl'], 2))


class BatchRouteTests(RightsCase):
    """The routes of the branches merged with this one: type groups (type_groups) and shared definitions (shared_definitions)."""

    def test_groups_need_edit_types_and_a_shared_definition_needs_confirm_at_the_route_and_at_its_writer(self):
        self.assertEqual(access.route_cap('POST', '/api/workspace/type-groups'), 'edit_types')
        self.assertEqual(access.route_cap('POST', '/api/workspace/shared'), 'edit_types')
        self.assertEqual(access.route_cap('POST', '/api/workspace/shared/confirm'), 'confirm')
        weight = {'kind': 'value_type', 'english_name': 'Weight', 'name': 'Weight', 'base': 'decimal', 'unit': 'kg'}
        with self.service() as (base, out):
            team, ids = self.world(base)
            admin, ann, bob, carl = team['admin'], team['ann'], team['bob'], team['carl']
            self.give(admin, ids['carl'], self.role(admin, 'No types', without=('edit_types',))['id'])
            status, body = carl.post('/api/workspace/type-groups', {}, **EN)
            self.assertEqual((status, body.get('code')), (403, 'role'), body)
            self.assertEqual(carl.post('/api/workspace/shared', weight)[1].get('code'), 'role')
            made = self.ok(ann.post('/api/workspace/shared', weight))
            self.give(admin, ids['bob'], self.role(admin, 'Modeller (no confirm)', without=('confirm',))['id'])
            status, body = bob.post('/api/workspace/shared/confirm', {'id': made['id'], 'version': made['version']}, **EN)
            self.assertEqual((status, body.get('code')), (403, 'role'), body)
            from ontology_poc_generator import accounts, shared_definitions   # past the gate: the writer refuses too (write_confirmation, rights.withheld)
            from ontology_poc_generator.actor import set_actor
            conn = open_workspace(out / 'workspace.sqlite')
            try:
                user = accounts.get_user(conn, ids['bob'])
                set_actor(user)
                with self.assertRaises(rights.RightsRefused):
                    shared_definitions.confirm(conn, user, {'id': made['id'], 'version': made['version']}, user['display_name'])
            finally:
                set_actor(None)
                conn.close()
            self.assertEqual(self.ok(ann.get(f'/api/workspace/shared/{made["id"]}'))['state'], 'checked')


    def test_a_role_without_manage_sources_stages_and_discards_nothing_as_it_uploads_nothing(self):
        for path in ('/api/workspace/datasets/stage', '/api/workspace/datasets/stage/discard', '/api/workspace/datasets/upload'):
            self.assertEqual(access.route_cap('POST', path), 'manage_sources', path)
        from urllib.parse import quote
        from tests import test_streaming_upload as streaming   # the module, so its test classes are not collected a second time here

        def stage(client):
            headers = {'Cookie': f'{client.cookie_name}={client.cookie}', 'Content-Type': 'application/octet-stream', 'X-Filename': quote('notes.csv'), 'Accept-Language': 'en'}
            return streaming.post_raw(client.base, '/api/workspace/datasets/stage', b'id,text\n1,a\n', headers)
        with self.service() as (base, out):
            team, ids = self.world(base)
            admin, ann, carl = team['admin'], team['ann'], team['carl']
            staged = self.ok(stage(ann))['staged']   # a builder stages, as before
            self.give(admin, ids['carl'], self.role(admin, 'No sources', without=('manage_sources',))['id'])
            status, body = stage(carl)
            self.assertEqual((status, body.get('code')), (403, 'role'), body)
            status, body = carl.post('/api/workspace/datasets/stage/discard', {'staged': [staged]}, **EN)
            self.assertEqual((status, body.get('code')), (403, 'role'), body)
            self.assertEqual(self.ok(ann.post('/api/workspace/datasets/stage/discard', {'staged': [staged]}))['discarded'], 1)   # still there: carl removed nothing


if __name__ == '__main__':
    unittest.main()
