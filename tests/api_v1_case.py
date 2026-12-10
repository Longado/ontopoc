"""The world the /api/v1 tests share: the planted tables with the explorer tests' view and derived property (tests.test_explorer.UseLayerCase), and two more
people. lena is a builder a row rule limits to customer KH026's orders, and holds a read token; the token's client is `lena_token`. Not a test module."""
from __future__ import annotations

from contextlib import contextmanager
import os
from unittest import mock

from tests.test_access import GOOD, Client
from tests.test_explorer import UseLayerCase

V1 = '/api/v1'
LIMITED_TO = 'KH026'


class TokenClient(Client):
    """A script holding a token: no cookie and no Origin, the token in Authorization."""

    def __init__(self, base, token):
        super().__init__(base)
        self.token = token

    def call(self, method, path, payload=None, origin='same', headers=None):
        return super().call(method, path, payload, origin=None, headers={'Authorization': f'Bearer {self.token}', **(headers or {})})


class ApiCase(UseLayerCase):
    @contextmanager
    def service(self, *args, real_limits=False, **more):
        """The service with the /api/v1 rate so high no test that reads many pages meets it; real_limits: the defaults (10 a second, bursts of 20)."""
        env = {} if real_limits else {'ONTOPOC_API_RATE': '1000000', 'ONTOPOC_API_BURST': '1000000'}
        with mock.patch.dict(os.environ, env):
            with super().service(*args, **more) as got:
                yield got

    def person(self, team, base, name, role):
        admin = team['admin']
        status, body = admin.post('/api/users', {'username': name, 'display_name': name.title(), 'role': role, 'password': 'first password 1'})
        self.assertEqual(status, 200, body)
        client = Client(base)
        self.assertEqual(client.login(name, 'first password 1')[0], 200)
        self.assertEqual(client.post('/api/auth/password', {'current': 'first password 1', 'new': GOOD})[0], 200)
        team[name] = client
        return client

    def ids(self, team) -> dict:
        return {u['username']: u['id'] for u in team['admin'].get('/api/users')[1]['users']}

    def token(self, team, base, name, scope='read') -> TokenClient:
        status, made = team['admin'].post('/api/users/tokens', {'user_id': self.ids(team)[name], 'label': f'{name} script', 'scope': scope})
        self.assertEqual(status, 200, made)
        return TokenClient(base, made['token'])

    def api_world(self, base) -> dict:
        """ann and bob (builders), vera (a viewer), lena (a builder limited to KH026's orders) and lena's read token, on the explorer tests' world."""
        team = self.team(base)
        self.world(team)
        self.person(team, base, 'lena', 'builder')
        self.limit_lena(team, LIMITED_TO)
        team['lena_token'] = self.token(team, base, 'lena')
        return team

    def limit_lena(self, team, customer: str) -> None:
        """The order type's row rules: lena reads one customer's orders; ann, bob and vera every row (a type with rules shows no row to a person none names)."""
        ids = self.ids(team)
        rules = [{'column': '客户编号', 'value': customer, 'user_ids': [ids['lena']]}, {'column': '', 'value': '', 'user_ids': [ids['ann'], ids['bob'], ids['vera']]}]
        status, body = team['admin'].post('/api/workspace/row-rules', {'type': 'order', 'rules': rules})
        self.assertEqual(status, 200, body)

    def v1(self, client, method, path, payload=None, expect=None, **more):
        status, body = client.call(method, V1 + path, payload, **more) if method == 'POST' else client.get(V1 + path, **more)
        if expect is not None:
            self.assertEqual(status, expect, body)
        return status, body

    def load_all(self, client, object_set, page_size=40, **more) -> tuple[int, list, int | None, list[dict]]:
        """(status, every row over every page in order, total, the bodies) of loading a set; the status of the first refusal and what came before it."""
        rows, bodies, token, total = [], [], None, None
        while True:
            status, body = self.v1(client, 'POST', '/objects/load', {'object_set': object_set, 'page_size': page_size, **({'page_token': token} if token else {}), **more})
            bodies.append(body)
            if status != 200:
                return status, rows, total, bodies
            data = body['data']
            total = data['total'] if total is None else total
            self.assertEqual(data['total'], total)   # carried from the first page
            rows += data['rows']
            token = data['next_page_token']
            if token is None:
                return status, rows, total, bodies
