"""Build 2 of the model-call record: the one cap for the whole organisation, the per-actor share of it, the off switch, a refusal that is never a 500, and the flood limit
on the rows a refusal leaves. The ledger's own reservation (one transaction, holds, a sweep) is tested with a fake gateway that records what it was sent; the sites and the
routes at the end. No model, no key. Every test makes its own folder and removes it."""
import ast
import json
import sqlite3
import threading
import time
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

from ontology_poc_generator import actor, agent_harness, lang
from ontology_poc_generator.agent_harness import ask_model
from ontology_poc_generator.recognition import ModelCompletion
from ontology_poc_generator.workspace_store import open_workspace
from tests.test_model_ledger import Base, Fake, MAKER, PERSON, SRC, ml

ADMIN = {'id': 9, 'display_name': 'Ada Admin', 'username': 'ada', 'role': 'admin', 'token_id': None}
OTHER = {'id': 6, 'display_name': 'Bo Other', 'username': 'bo', 'role': 'builder', 'token_id': None}


class Slow(Fake):
    """A fake gateway that takes its time, so calls overlap."""

    def complete_json(self, **kw):
        time.sleep(0.15)
        return super().complete_json(**kw)


class CapCase(Base):
    def put(self, **settings):
        with closing(sqlite3.connect(self.path, isolation_level=None)) as conn:
            for key, value in settings.items():
                if value is None:
                    conn.execute('DELETE FROM setting WHERE key = ?', (key,))
                else:
                    conn.execute('INSERT OR REPLACE INTO setting(key, value) VALUES (?, ?)', (key, str(value)))

    def spent(self, tokens, *, user_id=5, actor_kind='person', month=None, outcome='ok'):
        """A settled row of `tokens` (as an earlier call left it)."""
        stamp = ml()._stamp(ml()._now())
        with closing(sqlite3.connect(self.path, isolation_level=None)) as conn:
            conn.execute("INSERT INTO model_call(at, month, actor_kind, user_id, surface, tokens_in, tokens_out, tokens_est, outcome) VALUES (?, ?, ?, ?, 'row_judge', ?, 0, ?, ?)",
                         (stamp, month or stamp[:7], actor_kind, user_id, tokens, tokens, outcome))

    def ask(self, logged, max_tokens=1000, **more):
        return ask_model(logged, 'row_judge', 'v', 's', {}, max_tokens=max_tokens, sent=ml().NONE, **more)   # an estimate of max_tokens + 3

    def holds(self):
        return self.rows('SELECT * FROM model_hold')


class Cap(CapCase):
    def setUp(self):
        super().setUp()
        actor.set_actor(PERSON)

    def test_a_cap_that_is_not_set_means_none(self):
        self.spent(10 ** 9)
        inner, logged = self.gateway('{"a": 1}')
        got = self.ask(logged, max_tokens=10 ** 6)
        self.assertEqual((got.failure, len(inner.calls)), (None, 1))

    def test_a_call_that_would_pass_the_cap_is_refused_before_the_model_is_asked_with_the_use_in_the_words(self):
        self.put(model_cap_tokens=10_000, model_share_pct=100)
        self.spent(9_000)
        inner, logged = self.gateway()
        actor.set_actor(ADMIN)   # the figures are an admin's to see (the next test)
        lang.use('en')
        got = self.ask(logged)   # 9,000 + 1,003 > 10,000
        self.assertEqual((inner.calls, got.failure, got.status, got.code, got.reply), ([], 'blocked', 503, 'model_cap', None))
        self.assertIn('9000 of 10000 tokens', got.message)
        self.assertIn('1st (UTC)', got.message)
        lang.use('zh')
        zh = self.ask(logged)
        self.assertIn('本月模型用量已达上限', zh.message)
        self.assertIn('UTC', zh.message)
        self.assertNotEqual(zh.message, got.message)
        self.assertEqual({r['outcome'] for r in self.rows("SELECT outcome FROM model_call WHERE outcome LIKE 'blocked%'")}, {'blocked_cap'})

    def test_a_call_that_fits_is_made_and_the_month_use_is_what_settled_plus_what_is_held(self):
        self.put(model_cap_tokens=10_000, model_share_pct=100)
        inner, logged = self.gateway('{"a": 1}', usage={'prompt_tokens': 100, 'completion_tokens': 50})
        self.assertIsNone(self.ask(logged, max_tokens=4000).failure)
        self.assertEqual(self.holds(), [])   # settled: the hold is gone, the row says what came back
        self.assertEqual([(r['tokens_in'], r['tokens_out']) for r in self.rows()], [(100, 50)])
        self.assertIsNone(self.ask(logged, max_tokens=4000).failure)   # 150 used + 4,003 is under 10,000
        self.put(model_cap_tokens=4_100)
        self.assertEqual(self.ask(logged, max_tokens=4000).failure, 'blocked')   # 300 used + 4,003 is over 4,100

    def test_a_failed_request_with_no_usage_counts_nothing_and_a_reply_with_no_usage_counts_its_estimate(self):
        self.put(model_cap_tokens=100_000, model_share_pct=100)
        inner, logged = self.gateway(agent_harness.RecognitionError('HTTP Error 500'), '{"a": 1}')
        self.assertEqual(self.ask(logged, max_tokens=20_000).failure, 'request')
        self.assertIsNone(self.ask(logged, max_tokens=90_000).failure)   # the failed one used nothing: 90,003 fits
        self.assertIsNone(self.ask(logged, max_tokens=5_000).failure)   # settles at its estimate, 5,003
        self.put(model_cap_tokens=95_000)
        self.assertEqual(self.ask(logged, max_tokens=1_000).failure, 'blocked')   # 90,003 + 5,003 are used

    def test_a_month_that_is_over_does_not_count(self):
        self.put(model_cap_tokens=10_000, model_share_pct=100)
        self.spent(10 ** 7, month='2020-01')
        inner, logged = self.gateway('{"a": 1}')
        self.assertIsNone(self.ask(logged).failure)

    def test_eight_threads_against_one_cap_pass_only_what_fits(self):
        self.put(model_cap_tokens=100_000, model_share_pct=100)
        inner, logged = self.gateway()
        inner = logged._gateway = Slow()
        results, gate = [], threading.Barrier(8)

        def worker(n):
            actor.set_actor({**PERSON, 'id': 20 + n})
            gate.wait()
            results.append(self.ask(logged, max_tokens=30_000))
        threads = [threading.Thread(target=worker, args=(n,)) for n in range(8)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual((len(inner.calls), sum(1 for r in results if r.failure == 'blocked')), (3, 5))   # 3 x 30,003 fit under 100,000; a fourth does not, while the three are held
        self.assertEqual(self.holds(), [])
        self.assertEqual(sorted(r['outcome'] for r in self.rows()).count('ok'), 3)

    def test_a_settle_that_fails_leaves_the_hold_and_it_still_counts(self):
        self.put(model_cap_tokens=100_000, model_share_pct=100)
        inner, logged = self.gateway('{"a": 1}')
        with mock.patch.object(logged.ledger, 'settle', side_effect=sqlite3.OperationalError('disk full')):
            for _ in range(3):
                self.assertIsNone(self.ask(logged, max_tokens=30_000).failure)
        self.assertEqual(len(self.holds()), 3)
        self.assertEqual(self.ask(logged, max_tokens=30_000).failure, 'blocked')

    def test_a_hold_older_than_fifteen_minutes_is_swept_by_the_next_call(self):
        self.put(model_cap_tokens=100_000, model_share_pct=100)
        with closing(sqlite3.connect(self.path, isolation_level=None)) as conn:
            conn.execute("INSERT INTO model_hold(month, tokens, at) VALUES (strftime('%Y-%m', 'now'), 99000, strftime('%Y-%m-%dT%H:%M:%SZ', 'now', '-16 minutes'))")
            conn.execute("INSERT INTO model_hold(month, tokens, at) VALUES (strftime('%Y-%m', 'now'), 1000, strftime('%Y-%m-%dT%H:%M:%SZ', 'now', '-5 minutes'))")
        inner, logged = self.gateway('{"a": 1}')
        self.assertIsNone(self.ask(logged, max_tokens=50_000).failure)   # the old hold of 99,000 is gone, the young one of 1,000 stays
        self.assertEqual([h['tokens'] for h in self.holds()], [1000])

    def test_a_ledger_that_cannot_be_written_still_refuses_and_says_blocked(self):
        inner, logged = self.gateway(path=self.folder / 'no-such-folder' / 'workspace.sqlite')
        got = self.ask(logged)
        self.assertEqual((inner.calls, got.failure, got.status), ([], 'blocked', 503))


class Share(CapCase):
    def setUp(self):
        super().setUp()
        self.put(model_cap_tokens=100_000)   # the share is not set: 20% by default

    def test_no_actor_may_use_more_than_a_fifth_of_the_cap_by_default(self):
        actor.set_actor(PERSON)
        inner, logged = self.gateway('{"a": 1}')
        self.assertIsNone(self.ask(logged, max_tokens=15_000).failure)
        lang.use('en')
        got = self.ask(logged, max_tokens=15_000)   # 15,003 + 15,003 is over 20,000
        self.assertEqual((got.failure, got.status, got.code), ('blocked', 503, 'model_cap'))
        lang.use('zh')
        zh = self.ask(logged, max_tokens=15_000)
        self.assertNotIn('limit set for the whole organisation', got.message)   # its own sentence, not the cap's
        self.assertNotIn('本月模型用量已达上限', zh.message)
        self.assertIn('份额', zh.message)
        self.assertIn('share', got.message)
        actor.set_actor(OTHER)
        self.assertIsNone(self.ask(logged, max_tokens=15_000).failure)   # someone else still has theirs

    def test_the_share_is_a_setting_from_1_to_100_and_100_means_no_share(self):
        actor.set_actor(PERSON)
        inner, logged = self.gateway('{"a": 1}')
        self.put(model_share_pct=50)
        self.assertIsNone(self.ask(logged, max_tokens=30_000).failure)
        self.assertIsNone(self.ask(logged, max_tokens=15_000).failure)   # 45,006 of 50,000
        self.assertEqual(self.ask(logged, max_tokens=15_000).failure, 'blocked')
        self.put(model_share_pct=100)
        self.assertIsNone(self.ask(logged, max_tokens=15_000).failure)

    def test_a_schedule_counts_as_its_maker(self):
        inner, logged = self.gateway('{"a": 1}')
        actor.set_actor(MAKER)
        self.assertIsNone(self.ask(logged, max_tokens=15_000).failure)   # the maker's own ask

        def tick():
            with ml().acting('schedule', 'schedule', '12', user=MAKER):
                results.append(self.ask(logged, max_tokens=15_000))
        results = []
        thread = threading.Thread(target=tick)
        thread.start()
        thread.join()
        self.assertEqual((results[0].failure, results[0].code), ('blocked', 'model_cap'))   # the schedule is the maker's, and the maker has used a fifth

    def test_a_token_counts_as_the_person_behind_it(self):
        inner, logged = self.gateway('{"a": 1}')
        actor.set_actor(PERSON)
        self.assertIsNone(self.ask(logged, max_tokens=15_000).failure)
        actor.set_actor({**PERSON, 'token_id': 9, 'token_label': 'nightly'})
        self.assertEqual(self.ask(logged, max_tokens=15_000).failure, 'blocked')

    def test_a_service_with_no_sign_in_has_one_actor_and_no_share(self):
        inner, logged = self.gateway('{"a": 1}', sign_in=False)
        self.assertIsNone(self.ask(logged, max_tokens=60_000).failure)

    def test_a_schedule_thread_with_sign_in_on_is_not_refused_as_nobody(self):
        """Fail closed must not stop a schedule: its thread has no request behind it, and acting() names its maker."""
        from ontology_poc_generator import workspace_schedules
        inner, logged = self.gateway('{"a": 1}')
        seen = []

        def pipeline(conn, s, reason, lock, engine, llm, user):
            seen.append(self.ask(logged, max_tokens=1000))
            return []
        def tick():   # a thread of its own: no request, no person, until the schedule's runner names the maker
            with closing(open_workspace(self.path)) as conn:
                workspace_schedules.run_schedule(conn, {'id': 31, 'kind': 'pipeline', 'target': 'p', 'name': 'n', 'created_by': 'Maker Mo'}, 'schedule', None)
        with mock.patch.object(workspace_schedules, 'maker_of', return_value=(MAKER, None)), mock.patch.object(workspace_schedules, '_run_pipeline', pipeline):
            thread = threading.Thread(target=tick)
            thread.start()
            thread.join()
        self.assertEqual([s.failure for s in seen], [None])
        row = self.rows()[0]
        self.assertEqual((row['actor_kind'], row['user_id'], row['outcome']), ('schedule', 7, 'ok'))


class Figures(CapCase):
    """A refusal's text can be stored where others read it (a pipeline's output cell, a kept refusal, a schedule's error), so it carries no figure for
    anyone, an admin included; an admin reads the month's figures on the Model page (round 3, Lead)."""

    def test_a_cap_refusal_is_one_sentence_for_everyone_and_carries_no_figure(self):
        self.put(model_cap_tokens=10_000, model_share_pct=100)
        self.spent(9_000, user_id=77)
        inner, logged = self.gateway()
        said = {}
        for who, label in ((ADMIN, 'admin'), (PERSON, 'builder'), ({**PERSON, 'role': 'viewer'}, 'viewer'), ({**PERSON, 'token_id': 4}, 'token'), ({**ADMIN, 'token_id': 3}, 'admin token')):
            actor.set_actor(who)
            for code in ('en', 'zh'):
                lang.use(code)
                said[label, code] = self.ask(logged).message
        for code in ('en', 'zh'):
            for label in ('admin', 'viewer', 'token', 'admin token'):
                self.assertEqual(said[label, code], said['builder', code], label)
            self.assertNotRegex(said['admin', code], r'\d{2}|%')   # (the 1st of the month is a date, not a figure; the equal sentences catch a one-digit figure)
        self.assertIn('limit set for the whole organisation', said['builder', 'en'])
        self.assertIn('本月模型用量已达上限', said['builder', 'zh'])

    def test_the_share_refusal_names_no_percent_for_anyone(self):
        self.put(model_cap_tokens=100_000)
        inner, logged = self.gateway('{"a": 1}')
        for who in (ADMIN, PERSON):
            actor.set_actor(who)
            self.assertIsNone(self.ask(logged, max_tokens=15_000).failure)
        lang.use('en')
        actor.set_actor(ADMIN)
        to_admin = self.ask(logged, max_tokens=15_000).message
        actor.set_actor(PERSON)
        self.assertEqual(to_admin, self.ask(logged, max_tokens=15_000).message)
        self.assertNotRegex(to_admin, r'\d{2}|%')

    def test_the_model_page_gives_the_months_figures(self):
        from ontology_poc_generator import model_page
        self.put(model_cap_tokens=10_000, model_share_pct=30)
        self.spent(9_000, user_id=77)
        inner, logged = self.gateway()
        month = model_page.snapshot(logged)['month']
        self.assertEqual({k: month[k] for k in ('used', 'cap', 'share_pct', 'off', 'valid')}, {'used': 9_000, 'cap': 10_000, 'share_pct': 30, 'off': False, 'valid': True})
        self.assertEqual(month['month'], ml()._stamp(ml()._now())[:7])
        self.put(model_cap_tokens='abc', model_off='1')
        month = model_page.snapshot(logged)['month']
        self.assertEqual((month['cap'], month['off'], month['valid']), (None, True, False))
        self.put(model_cap_tokens=None, model_share_pct=None, model_off=None)
        month = model_page.snapshot(logged)['month']
        self.assertEqual((month['cap'], month['share_pct'], month['valid']), (None, ml().DEFAULT_SHARE, True))
        self.assertIsNone(model_page.snapshot(None)['month'])   # a service with no model has no month


class BadSetting(CapCase):
    BAD_CAPS = ('abc', '-5', '0', 'true', 'True', '1.5', '', '1e3', '9' * 20)
    BAD_SHARES = ('0', '101', '-1', 'x', 'true', '', '20.5')

    def test_a_stored_cap_that_is_not_a_positive_whole_number_blocks_and_never_means_no_cap(self):
        actor.set_actor(PERSON)
        inner, logged = self.gateway('{"a": 1}')
        for bad in self.BAD_CAPS:
            self.put(model_cap_tokens=bad)
            for code in ('en', 'zh'):
                lang.use(code)
                got = self.ask(logged)
                self.assertEqual((got.failure, got.status, got.code), ('blocked', 503, 'model_cap'), bad)
                self.assertNotRegex(got.message, r'\d')
        self.assertEqual(inner.calls, [])
        lang.use('en')
        self.assertIn('Model page', self.ask(logged).message)
        lang.use('zh')
        self.assertIn('“模型”页', self.ask(logged).message)
        self.put(model_cap_tokens=None)
        self.assertIsNone(self.ask(logged).failure)   # unset is still no cap

    def test_a_stored_share_outside_1_to_100_blocks_when_a_cap_is_set(self):
        actor.set_actor(PERSON)
        self.put(model_cap_tokens=1_000_000)
        inner, logged = self.gateway('{"a": 1}')
        for bad in self.BAD_SHARES:
            self.put(model_share_pct=bad)
            got = self.ask(logged)
            self.assertEqual((got.failure, got.code), ('blocked', 'model_cap'), bad)
        self.assertEqual(inner.calls, [])
        self.put(model_share_pct=None)
        self.assertIsNone(self.ask(logged).failure)   # unset share is the default 20


class RaisingGateway(CapCase):
    def test_a_gateway_that_raises_settles_the_call_at_zero_and_still_raises(self):
        self.put(model_cap_tokens=100_000, model_share_pct=100)
        actor.set_actor(PERSON)
        inner, logged = self.gateway(TimeoutError('timed out'))
        with self.assertRaises(TimeoutError):
            self.ask(logged, max_tokens=60_000)
        self.assertEqual(self.holds(), [])   # the hold is gone, not kept for 15 minutes
        rows = self.rows()
        self.assertEqual([(r['outcome'], r['error_code'], r['tokens_in'] or 0, r['tokens_out'] or 0) for r in rows], [('request', 'timeout', 0, 0)])
        inner.replies[:] = ['{"a": 1}']
        self.assertIsNone(self.ask(logged, max_tokens=90_000).failure)   # the cap and the share are not charged for it

    def test_any_other_exception_is_settled_the_same_way(self):
        self.put(model_cap_tokens=100_000, model_share_pct=100)
        actor.set_actor(PERSON)
        inner, logged = self.gateway(ValueError('boom with ' + 'a prompt word'))
        with self.assertRaises(ValueError):
            self.ask(logged)
        self.assertEqual(self.holds(), [])
        self.assertEqual([(r['outcome'], r['error_code']) for r in self.rows()], [('request', 'request_failed')])
        self.assertNotIn('prompt word', self.dump())


class UnreadableReply(CapCase):
    def test_a_reply_the_door_cannot_read_is_recorded_and_its_hold_released(self):
        self.put(model_cap_tokens=100_000, model_share_pct=100)
        actor.set_actor(PERSON)
        inner, logged = self.gateway()
        inner.complete_json = lambda **kw: object()   # a gateway's reply with no content: the model was called, so the call is a row
        with self.assertRaises(AttributeError):
            self.ask(logged, max_tokens=60_000)
        self.assertEqual(self.holds(), [])
        self.assertEqual([r['outcome'] for r in self.rows()], ['request'])


class Off(CapCase):
    def setUp(self):
        super().setUp()
        actor.set_actor(PERSON)

    def test_off_stops_the_call_in_both_languages_and_is_read_from_the_file_each_time(self):
        inner, logged = self.gateway('{"a": 1}')
        self.assertIsNone(self.ask(logged).failure)
        self.put(model_off=1)   # another process wrote it: the same ledger sees it
        lang.use('en')
        got = self.ask(logged)
        self.assertEqual((got.failure, got.status, got.code, len(inner.calls)), ('blocked', 503, 'model_off', 1))
        self.assertIn('turned model use off', got.message)
        lang.use('zh')
        self.assertIn('管理员已关闭模型功能', self.ask(logged).message)
        self.put(model_off=None)
        self.assertIsNone(self.ask(logged).failure)

    def test_off_beats_the_cap_and_the_share(self):
        self.put(model_off=1, model_cap_tokens=1)
        inner, logged = self.gateway()
        self.assertEqual(self.ask(logged).code, 'model_off')
        self.assertEqual([r['outcome'] for r in self.rows()], ['blocked_off'])

    def test_a_block_is_not_a_call_of_the_thread_and_never_raises(self):
        self.put(model_off=1)
        inner, logged = self.gateway()
        before = agent_harness.calls_here()
        for agent in agent_harness.AGENTS:   # all 15 places, none reaches the gateway
            got = ask_model(logged, agent, 'v', 's', {}, sent=ml().NONE)
            self.assertEqual((got.failure, got.code), ('blocked', 'model_off'), agent)
        self.assertEqual((inner.calls, agent_harness.calls_here()), ([], before))

    def test_a_pipeline_already_running_stops_at_its_next_batch(self):
        from ontology_poc_generator import pipeline_llm
        inner, logged = self.gateway('{"answer": "x"}')
        eff = {'kind': 'text'}
        first = pipeline_llm.judge(logged, eff, {'inputs': {'c': 'v'}})
        self.assertFalse(first['request_failed'])
        self.put(model_off=1)
        second = pipeline_llm.judge(logged, eff, {'inputs': {'c': 'v'}})
        self.assertTrue(second['request_failed'])
        self.assertIn('关闭', second['message'])
        self.assertEqual(len(inner.calls), 1)

    def test_a_background_thread_stops_too(self):
        self.put(model_off=1)
        inner, logged = self.gateway()
        out = []
        thread = threading.Thread(target=lang.carry(lambda: out.append(self.ask(logged))))
        thread.start()
        thread.join()
        self.assertEqual((out[0].failure, inner.calls), ('blocked', []))


class Flood(CapCase):
    def test_one_blocked_row_an_actor_a_minute_and_the_rest_are_counted(self):
        self.put(model_off=1)
        inner, logged = self.gateway()
        actor.set_actor(PERSON)
        for _ in range(6):
            self.assertEqual(self.ask(logged).failure, 'blocked')
        actor.set_actor(OTHER)
        self.assertEqual(self.ask(logged).failure, 'blocked')
        self.assertEqual([(r['user_id'], r['outcome']) for r in self.rows()], [(5, 'blocked_off'), (6, 'blocked_off')])
        self.assertEqual(logged.ledger.suppressed, 5)

    def test_the_next_minute_writes_a_row_again(self):
        self.put(model_off=1)
        inner, logged = self.gateway()
        actor.set_actor(PERSON)
        self.ask(logged)
        self.ask(logged)
        later = ml()._now() + ml().timedelta(minutes=2)
        with mock.patch.object(ml(), '_now', return_value=later):
            self.ask(logged)
        self.assertEqual((len(self.rows()), logged.ledger.suppressed), (2, 1))


class Sites(unittest.TestCase):
    """Every one of the 23 ask_model call sites handles a block in its own words: its enclosing function names the blocked failure (or, for the two re-plan calls, any failure
    stops the re-plan and the plan stands as it was)."""
    REPLAN = {'ask_steps.py': {'review', 'replan'}}

    def test_every_site_handles_blocked(self):
        missing = []
        for path in sorted(SRC.glob('*.py')):
            tree = ast.parse(path.read_text())
            parents = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
            for node in ast.walk(tree):
                if isinstance(node, ast.Call) and ((isinstance(node.func, ast.Name) and node.func.id == 'ask_model') or (isinstance(node.func, ast.Attribute) and node.func.attr == 'ask_model')):
                    outer = node
                    while outer in parents and not isinstance(outer, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        outer = parents[outer]
                    text = ast.get_source_segment(path.read_text(), outer) or ''
                    inner_defs = [n for n in ast.walk(outer) if isinstance(n, ast.FunctionDef) and n is not outer and n.lineno <= node.lineno <= (n.end_lineno or 0)]
                    scope = inner_defs[-1] if inner_defs else outer
                    scope_text = ast.get_source_segment(path.read_text(), scope) or text
                    if "'blocked'" not in text and "'blocked'" not in scope_text and 'failure is not None' not in scope_text:
                        missing.append(f'{path.name}:{node.lineno}')
        self.assertEqual(missing, [])


if __name__ == '__main__':
    unittest.main()
