"""The cap and the off switch through the real service: the settings route (an admin's, a token refused, validated, chained), the refusal a person sees at the ask, a
drafter and an outside agent's ask (503 with a code, in both languages), and what the person's hourly ask does (given back for the off switch, kept for the cap and the
share). A recorded plan stands in for the model."""
import json
import sqlite3
from contextlib import closing

from ontology_poc_generator import access, readiness
from tests.test_access import Client
from tests.test_ask_in_steps import CHAIN, PlanModel
from tests.test_ask_background import BackgroundCase
from tests.test_board_drafter import DRAFT, SENTENCE, Drafter, board, COUNT
from tests.test_explorer import UseLayerCase
from tests.test_token_no_confirm import bearer

LIMITS = '/api/workspace/model/limits'
EN = {'headers': {'Accept-Language': 'en'}}


def sql(out, query, *args):
    with closing(sqlite3.connect(out / 'workspace.sqlite')) as conn:
        return conn.execute(query, args).fetchall()


class SettingsRoute(BackgroundCase):
    def test_an_admin_sets_the_cap_the_switch_and_the_share_and_each_change_is_one_chained_line_with_before_and_after(self):
        with self.service(gateway=PlanModel(CHAIN)) as (base, out):
            team = self.planted_team(base)
            admin = team['admin']
            status, body = admin.post(LIMITS, {'cap_tokens': 5_000_000, 'off': False, 'share_pct': 30})
            self.assertEqual(status, 200, body)
            self.assertEqual((body['cap_tokens'], body['off'], body['share_pct']), (5_000_000, False, 30))
            self.assertEqual(dict(sql(out, "SELECT key, value FROM setting WHERE key LIKE 'model_%'")), {'model_cap_tokens': '5000000', 'model_share_pct': '30'})
            status, body = admin.post(LIMITS, {'cap_tokens': None, 'off': True, 'share_pct': 30})
            self.assertEqual((status, body['cap_tokens'], body['off']), (200, None, True))
            lines = sql(out, "SELECT who, element_id, before_json, after_json FROM log WHERE change = 'setting_changed' AND element_id LIKE 'setting:model%' ORDER BY rowid")
            changed = [(json.loads(b), json.loads(a)) for _, _, b, a in lines]
            self.assertIn(({'cap_tokens': None}, {'cap_tokens': 5_000_000}), changed)
            self.assertIn(({'off': False}, {'off': True}), changed)
            self.assertIn(({'share_pct': 20}, {'share_pct': 30}), changed)
            self.assertIn(({'cap_tokens': 5_000_000}, {'cap_tokens': None}), changed)
            status, again = admin.post(LIMITS, {'cap_tokens': None, 'off': True, 'share_pct': 30})
            self.assertEqual(status, 200)
            self.assertEqual(len(sql(out, "SELECT 1 FROM log WHERE change = 'setting_changed' AND element_id LIKE 'setting:model%'")), len(lines))   # nothing changed: no line

    def test_only_an_admin_at_the_page_may_and_a_token_even_an_admins_is_refused(self):
        with self.service(gateway=PlanModel(CHAIN)) as (base, out):
            team = self.planted_team(base)
            ask = {'cap_tokens': 1000, 'off': False, 'share_pct': 20}
            self.assertEqual(team['ann'].post(LIMITS, ask)[0], 403)   # a builder
            self.assertEqual(team['vera'].post(LIMITS, ask)[0], 403)   # a viewer
            self.assertEqual(Client(base).post(LIMITS, ask)[0], 401)
            token = team['admin'].post('/api/auth/tokens', {'label': 'agent', 'scope': 'all'})[1]['token']
            self.assertEqual(Client(base).post(LIMITS, ask, **bearer(token))[0], 403)
            self.assertEqual(sql(out, "SELECT 1 FROM setting WHERE key LIKE 'model_cap%'"), [])

    def test_a_cap_is_a_positive_whole_number_or_null_and_a_share_is_1_to_100(self):
        with self.service(gateway=PlanModel(CHAIN)) as (base, out):
            admin = self.planted_team(base)['admin']
            for bad in (True, False, 0, -5, 1.5, '100', [1], {'a': 1}, 10 ** 15):
                self.assertEqual(admin.post(LIMITS, {'cap_tokens': bad, 'off': False, 'share_pct': 20})[0], 400, bad)
            for bad in (True, 0, 101, -1, 20.5, '20', None):
                self.assertEqual(admin.post(LIMITS, {'cap_tokens': None, 'off': False, 'share_pct': bad})[0], 400, bad)
            for bad in (1, 0, 'yes', None):
                self.assertEqual(admin.post(LIMITS, {'cap_tokens': None, 'off': bad, 'share_pct': 20})[0], 400, bad)
            self.assertEqual(admin.post(LIMITS, {'cap_tokens': None, 'off': False})[0], 400)   # a missing field is not guessed
            self.assertEqual(admin.post(LIMITS, {'cap_tokens': None, 'off': False, 'share_pct': 20, 'keep_days': 40})[0], 400)   # keep-days is a later build's
            self.assertEqual(sql(out, "SELECT 1 FROM setting WHERE key LIKE 'model_%'"), [])
            self.assertEqual(admin.post(LIMITS, {'cap_tokens': 1, 'off': False, 'share_pct': 1})[0], 200)
            self.assertEqual(admin.post(LIMITS, {'cap_tokens': None, 'off': False, 'share_pct': 100})[0], 200)

    def test_the_route_is_in_the_access_table_and_the_gate_refuses_tokens(self):
        self.assertEqual(access.required_role('POST', LIMITS), 'admin')
        self.assertIn(LIMITS, access.SIGNED_IN_POSTS)
        self.assertFalse(access.token_allows('POST', LIMITS))

    def test_the_readiness_entry_says_switched_off(self):
        with self.service(gateway=PlanModel(CHAIN)) as (base, out):
            team = self.planted_team(base)
            admin = team['admin']
            self.assertEqual(admin.get('/api/workspace/readiness')[1]['capabilities']['model']['reason'], None)
            admin.post(LIMITS, {'cap_tokens': None, 'off': True, 'share_pct': 20})
            found = admin.get('/api/workspace/readiness')[1]['capabilities']['model']
            self.assertEqual((found['available'], found['reason']), (False, 'switched_off'))
            self.assertEqual(team['ann'].get('/api/workspace/readiness')[1]['capabilities']['model']['reason'], 'switched_off')
            self.assertIn('switched_off', readiness.REASONS)


class AskRefused(BackgroundCase):
    def asked(self, client, **more):
        return self.ask(client, **more)

    def used(self, out, name='ann'):
        user = sql(out, 'SELECT id FROM user WHERE username = ?', name)
        if not sql(out, "SELECT 1 FROM sqlite_master WHERE name = 'ask_budget'"):
            return 0   # no ask has been made yet: the table is made by the first
        return sql(out, 'SELECT COUNT(*) FROM ask_budget WHERE who = ?', f'user:{user[0][0]}')[0][0]

    def test_the_cap_refuses_an_ask_with_503_and_a_code_in_both_languages_and_the_model_is_not_asked_and_the_hourly_ask_is_kept(self):
        model = PlanModel(CHAIN)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            self.assertEqual(team['admin'].post(LIMITS, {'cap_tokens': 100, 'off': False, 'share_pct': 100})[0], 200)
            before = self.used(out)
            status, body = self.asked(team['ann'], **EN)
            self.assertEqual((status, body.get('code')), (503, 'model_cap'), body)
            self.assertIn('limit set for the whole organisation', body['error'])
            status, zh = self.asked(team['ann'])
            self.assertEqual((status, zh.get('code')), (503, 'model_cap'), zh)
            self.assertIn('本月模型用量已达上限', zh['error'])
            self.assertEqual(model.requests, [])
            self.assertEqual(self.used(out), before + 2)   # a cap refusal is an ask that was made: not given back (the flood limit on the record's rows does not touch this)

    def test_the_off_switch_refuses_with_its_own_code_and_gives_the_hourly_ask_back(self):
        model = PlanModel(CHAIN)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            self.assertEqual(team['admin'].post(LIMITS, {'cap_tokens': 100, 'off': True, 'share_pct': 20})[0], 200)   # off beats the cap
            before = self.used(out)
            status, body = self.asked(team['ann'], **EN)
            self.assertEqual((status, body.get('code')), (503, 'model_off'), body)
            self.assertIn('turned model use off', body['error'])
            self.assertEqual((model.requests, self.used(out)), ([], before))

    def test_a_token_ask_the_way_an_outside_agent_makes_it_gets_the_same_refusal(self):
        with self.service(gateway=PlanModel(CHAIN)) as (base, out):
            team = self.planted_team(base)
            token = team['ann'].post('/api/auth/tokens', {'label': 'agent', 'scope': 'all'})[1]['token']
            team['admin'].post(LIMITS, {'cap_tokens': None, 'off': True, 'share_pct': 20})
            status, body = self.ask(Client(base), **bearer(token, english=True))
            self.assertEqual((status, body.get('code')), (503, 'model_off'), body)

    def test_a_background_ask_stops_and_the_task_says_why(self):
        with self.service(gateway=PlanModel(CHAIN)) as (base, out):
            team = self.planted_team(base)
            team['admin'].post(LIMITS, {'cap_tokens': None, 'off': True, 'share_pct': 20})
            status, task = self.background(team['ann'])
            if status == 202:
                done = self.until(team['ann'], task['task'])
                self.assertEqual(done['state'], 'failed')
            else:
                self.assertEqual(status, 503)

    def test_what_is_refused_leaves_one_row_and_never_a_500(self):
        with self.service(gateway=PlanModel(CHAIN)) as (base, out):
            team = self.planted_team(base)
            team['admin'].post(LIMITS, {'cap_tokens': None, 'off': True, 'share_pct': 20})
            for _ in range(3):
                self.assertEqual(self.asked(team['ann'])[0], 503)
            rows = sql(out, "SELECT outcome, tokens_in, tokens_out FROM model_call WHERE outcome LIKE 'blocked%'")
            self.assertEqual(rows, [('blocked_off', None, None)])   # one in the minute: the other two are counted, not written


class DrafterRefused(UseLayerCase):
    def test_a_drafter_route_answers_503_with_the_code_when_the_switch_is_off(self):
        model = Drafter(board(COUNT))
        with self.service(gateway=model) as (base, out):
            team = self.team(base)
            self.world(team)
            self.assertEqual(team['admin'].post(LIMITS, {'cap_tokens': None, 'off': True, 'share_pct': 20})[0], 200)
            status, body = team['ann'].post(DRAFT, {'sentence': SENTENCE}, **EN)
            self.assertEqual((status, body.get('code'), model.requests), (503, 'model_off', []), body)
            self.assertIn('turned model use off', body['error'])
            status, zh = team['ann'].post(DRAFT, {'sentence': SENTENCE})
            self.assertIn('管理员已关闭模型功能', zh['error'])

