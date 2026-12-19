"""A token may not change who sees what. An admin's all-scope token is the admin's own pass, so it must not rewrite row rules, column access, the type lists, roles,
people or accounts, the value-privacy marks or anything else that widens or narrows another person's access (security review finding 1, main a28223ed).
Tokens are refused every admin-role POST by default (access.TOKEN_ADMIN_POSTS is the only list of exceptions, and it is empty); this file fails for a new admin
route a token can reach, and for a deliberate exception that is not listed here with its reason."""
from unittest import mock

from ontology_poc_generator import access
from tests.test_access import Client, GateTestCase
from tests.test_token_no_confirm import bearer, paths

# An admin-role POST a token may call, with the reason it changes no access, account, credential, model or MCP server. There is none today: every admin POST of the
# route table does one of those. Adding a path here takes a reason, and the same path in access.TOKEN_ADMIN_POSTS.
ALLOWED_FOR_TOKENS: dict[str, str] = {}

# Workspace POSTs of a lower role that still change who sees what; a token is refused these as well (access.SIGNED_IN_POSTS).
ACCESS_BELOW_ADMIN = ('/api/workspace/types/privacy',)   # a builder marks a column's values as not sent to the model


def admin_posts() -> list[str]:
    return sorted({p for method, pattern, role, _ in access.TABLE if method == 'POST' and role == 'admin' for p in paths(pattern)})


class TokenMayNotChangeAccessTests(GateTestCase):
    def test_the_enumeration_finds_the_admin_posts(self):
        found = admin_posts()
        for path in ('/api/workspace/row-rules', '/api/workspace/column-access', '/api/workspace/permissions', '/api/users/roles', '/api/users/update', '/api/settings',
                     '/api/workspace/sources', '/api/workspace/mcp-servers', '/api/workspace/model/choose', '/api/workspace/model/limits'):
            self.assertIn(path, found)

    def test_no_admin_post_is_open_to_a_token_unless_listed_with_a_reason(self):
        for path in admin_posts() + list(ACCESS_BELOW_ADMIN):
            self.assertEqual(access.token_allows('POST', path), path in ALLOWED_FOR_TOKENS, path)
        for path, why in ALLOWED_FOR_TOKENS.items():
            self.assertTrue(why.strip())
            self.assertIn(path, access.TOKEN_ADMIN_POSTS)
        self.assertEqual(set(access.TOKEN_ADMIN_POSTS), set(ALLOWED_FOR_TOKENS))

    def test_a_new_admin_route_is_refused_to_tokens_by_default(self):
        table = access.TABLE + [('POST', r'/api/workspace/brand-new-admin-thing', 'admin', 'admin')]
        with mock.patch.object(access, '_COMPILED', [(m, access.re.compile(p), r, c) for m, p, r, c in table]):
            self.assertFalse(access.token_allows('POST', '/api/workspace/brand-new-admin-thing'))
            self.assertTrue(access.token_allows('POST', '/api/workspace/ask'))

    def test_an_admins_all_scope_token_is_refused_on_every_admin_post_and_the_rules_stay(self):
        with self.service() as (base, _):
            team = self.team(base)
            admin, agent = team['admin'], Client(base)
            token = admin.post('/api/auth/tokens', {'label': 'agent', 'scope': 'all'})[1]['token']
            read = admin.post('/api/auth/tokens', {'label': 'reader', 'scope': 'read'})[1]['token']
            builder_token = team['builder'].post('/api/auth/tokens', {'label': 'agent', 'scope': 'all'})[1]['token']
            for path in admin_posts() + list(ACCESS_BELOW_ADMIN):
                for key in (token, read):
                    status, body = agent.post(path, {'type': 'order', 'rules': [], 'id': 'order', 'column': 'x', 'hide_values': False}, **bearer(key))
                    self.assertEqual(status, 403, (path, body))
                    if key == token:
                        self.assertTrue(body.get('needs_person'), (path, body))
            for path in ACCESS_BELOW_ADMIN:   # a builder's token is refused too
                status, body = agent.post(path, {'id': 'order', 'column': 'x', 'hide_values': False}, **bearer(builder_token))
                self.assertEqual((status, body.get('needs_person')), (403, True), (path, body))
            self.assertEqual(admin.get('/api/workspace/permissions')[0], 200)

    def test_a_signed_in_admin_still_reaches_the_routes_own_checks(self):
        with self.service() as (base, _):
            admin = self.team(base)['admin']
            for path in ('/api/workspace/row-rules', '/api/workspace/column-access', '/api/workspace/permissions'):
                status, body = admin.post(path, {})
                self.assertFalse(body.get('needs_person'), (path, body))
                self.assertNotEqual(status, 403, (path, body))
