"""Row 34, second half: a long question in steps can run as a background task. The ask returns at once with a task id; the run's progress (steps done, the step
now running) is on the task and on the Tasks page; when it ends the asker gets a notice; the finished answer opens like any other. Access is read when the run
starts and again when it ends: a reader whose rows or columns changed meanwhile is not shown what was worked out under the old access (reopening withholds it, the
notice says so). Recorded replies only: no real model."""
import contextlib
import json
import sqlite3
import threading
import time

from ontology_poc_generator import ask_tasks
from ontology_poc_generator.recognition import ModelCompletion, RecognitionError
from ontology_poc_generator.workspace_store import open_workspace
from tests.test_ask_in_steps import CHAIN, MOTOR, PlanModel, StepsCase, QUESTION
from tests.test_replan_each import CHANGE, KEEP, REVIEWED


class GatedModel(PlanModel):
    """Answers the plan at once; the call after it (a look at the plan) waits until the test lets it go, so the run can be watched half way."""

    def __init__(self, *replies):
        super().__init__(*replies)
        self.reached, self.release = threading.Event(), threading.Event()

    def complete_json(self, **kw):
        if len(self.requests) == 1:
            self.reached.set()
            self.release.wait(120)
        return super().complete_json(**kw)


class BackgroundCase(StepsCase):
    def quiet(self, *models):
        """Lets go of what is held and waits for every run to land, before the service's folder is removed under it."""
        for model in models:
            if hasattr(model, 'release'):
                model.release.set()
        self.assertTrue(ask_tasks.idle(60))

    @contextlib.contextmanager
    def service(self, *args, **kwargs):
        """The service as before; leaving it lets go of what the model holds and waits for every run to land first."""
        model = kwargs.get('gateway')
        with super().service(*args, **kwargs) as got:
            try:
                yield got
            finally:
                self.quiet(model)

    def background(self, client, question=QUESTION, **more):
        return client.post('/api/workspace/ask', {'question': question, 'writes': 'steps', 'background': True, 'review': 'steps', **more})

    def task(self, client, task_id):
        return client.get(f'/api/workspace/ask/tasks/{task_id}')

    def until(self, client, task_id, states=('done', 'failed', 'withheld')):
        for _ in range(200):
            status, body = self.task(client, task_id)
            self.assertEqual(status, 200, body)
            if body['state'] in states:
                return body
            time.sleep(0.05)
        self.fail(f'the task did not reach {states}: {body}')


class BackgroundTests(BackgroundCase):
    def test_the_ask_returns_at_once_with_a_task_and_the_finished_answer_opens_like_any_other(self):
        model = PlanModel(CHAIN)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            ann = team['ann']
            status, body = self.background(ann)
            self.assertEqual(status, 202, body)
            self.assertEqual(set(body), {'task'})
            done = self.until(ann, body['task'])
            self.assertEqual((done['state'], done['done']), ('done', 3))
            self.assertIsInstance(done['question_id'], int)
            status, answer = ann.get(f'/api/workspace/ask/{done["question_id"]}')
            self.assertEqual((status, answer['status'], answer['answer']['total']), (200, 'answered', 36), answer)
            self.assertEqual(len(model.requests), 1)
            self.assertEqual([h['id'] for h in ann.get('/api/workspace/ask')[1]['history']], [done['question_id']])

    def test_progress_shows_the_steps_done_and_the_step_now_running_while_it_runs(self):
        model = GatedModel(REVIEWED, KEEP)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            ann = team['ann']
            task = self.background(ann)[1]['task']
            self.assertTrue(model.reached.wait(20))   # steps 1 and 2 have run: the writer is being asked about the rest
            seen = self.task(ann, task)[1]
            self.assertEqual((seen['state'], seen['done'], seen['current']), ('running', 2, None), seen)
            listed = [t for t in ann.get('/api/workspace/tasks')[1]['tasks'] if t['kind'] == 'ask']
            self.assertEqual([(t['title'], t['state'], t['done']) for t in listed], [(QUESTION, 'running', 2)])   # on the Tasks page too
            model.release.set()
            done = self.until(ann, task)
            self.assertEqual((done['state'], done['done']), ('done', 3))

    def test_the_asker_is_told_when_it_ends_and_nobody_else(self):
        model = PlanModel(CHAIN)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            ann, bob = team['ann'], team['bob']
            task = self.background(ann)[1]['task']
            done = self.until(ann, task)
            (notice,) = ann.get('/api/workspace/notices')[1]['notices']
            self.assertEqual((notice['ask']['question_id'], notice['read']), (done['question_id'], False))
            self.assertIn(QUESTION, notice['text'])
            self.assertEqual(bob.get('/api/workspace/notices')[1]['notices'], [])
            self.assertEqual(self.task(bob, task)[0], 404)   # nor is it Bob's to watch
            self.assertEqual(self.task(team['admin'], task)[0], 200)

    def test_a_reader_who_lost_rows_while_it_ran_is_not_shown_what_was_worked_out_before(self):
        model = GatedModel(REVIEWED, KEEP)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            admin, vera = team['admin'], team['vera']
            task = self.background(vera)[1]['task']
            self.assertTrue(model.reached.wait(20))
            rule = {'type': 'customer', 'rules': [{'column': '城市', 'value': '宁波', 'user_ids': [self.user_id(admin, 'vera')]}]}
            self.assertEqual(admin.post('/api/workspace/row-rules', rule)[0], 200)   # her rows change half way
            model.release.set()
            done = self.until(vera, task)
            self.assertEqual(done['state'], 'withheld', done)
            self.assertIsNone(done['question_id'])
            shown = vera.get(f'/api/workspace/ask/{done["question_id"] or 1}')[1]
            self.assertIn('withheld', shown)   # opened by its id, the same
            (notice,) = vera.get('/api/workspace/notices')[1]['notices']
            self.assertIsNone(notice.get('ask', {}).get('question_id'))
            self.assertNotIn('36', notice['text'])

    def test_a_run_that_cannot_be_answered_ends_failed_and_says_so(self):
        class Down(PlanModel):
            def complete_json(self, **kw):
                self.requests.append({})
                raise RecognitionError('gateway down')
        with self.service(gateway=Down()) as (base, out):
            team = self.planted_team(base)
            ann = team['ann']
            task = self.background(ann)[1]['task']
            done = self.until(ann, task)
            self.assertEqual(done['state'], 'failed', done)
            self.assertTrue(done['error'])
            self.assertEqual(len(ann.get('/api/workspace/notices')[1]['notices']), 1)

    def test_only_a_question_in_steps_may_run_in_the_background(self):
        with self.service(gateway=PlanModel(CHAIN)) as (base, out):
            team = self.planted_team(base)
            status, body = team['ann'].post('/api/workspace/ask', {'question': QUESTION, 'background': True})
            self.assertEqual(status, 400, body)
            status, body = team['ann'].post('/api/workspace/ask', {'question': QUESTION, 'writes': 'steps', 'background': 'yes'})
            self.assertEqual(status, 400, body)


class TaskRecordTests(StepsCase):
    def test_a_task_still_running_in_a_service_that_restarted_reads_as_interrupted(self):
        conn = open_workspace(':memory:')
        user = {'id': 7, 'role': 'viewer', 'display_name': 'Vi', 'username': 'vi'}
        task = ask_tasks.begin(conn, user, QUESTION, {'types': {}})
        self.assertEqual(ask_tasks.status(conn, user, task)['state'], 'running')
        ask_tasks.RUNNING.discard(task)   # the process that was running it is gone
        self.assertEqual(ask_tasks.status(conn, user, task)['state'], 'interrupted')
        self.assertEqual([t['state'] for t in ask_tasks.task_rows(conn, user)], ['interrupted'])
        self.assertEqual(ask_tasks.task_rows(conn, {'id': 8, 'role': 'builder'}), [])
        ask_tasks.landed()   # nothing flies


class HoldModel(PlanModel):
    """Answers every plan with the same plan at once, and every look with keep once the test lets go: several runs can be in flight together, in any order."""

    def __init__(self):
        super().__init__(REVIEWED)
        self.release = threading.Event()

    def complete_json(self, *, system_prompt, user_prompt, timeout_seconds=None):
        looking = '"replan"' in user_prompt
        if looking:
            self.release.wait(120)
        self.requests.append(json.loads(user_prompt))
        self.prompts.append(system_prompt)
        return ModelCompletion('test', 'test-model', json.dumps(KEEP if looking else REVIEWED, ensure_ascii=False))


class BackgroundCareTests(BackgroundCase):
    def test_an_admin_sees_whose_run_it_is_and_how_far_but_not_the_question(self):
        model = GatedModel(REVIEWED, KEEP)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            ann, admin = team['ann'], team['admin']
            task = self.background(ann)[1]['task']
            self.assertTrue(model.reached.wait(20))
            seen = self.task(admin, task)[1]   # an admin watches it as its owner's: the owner, the state and the progress
            self.assertEqual((seen['state'], seen['done'], seen['who']), ('running', 2, 'Ann'))
            self.assertNotIn(QUESTION, json.dumps(seen, ensure_ascii=False))
            self.assertIsNone(seen['question_id'])
            listed = [t for t in admin.get('/api/workspace/tasks')[1]['tasks'] if t['kind'] == 'ask']
            self.assertEqual([(t['who'], t['state'], t['done']) for t in listed], [('Ann', 'running', 2)])
            self.assertNotIn(QUESTION, json.dumps(listed, ensure_ascii=False))
            mine = self.task(ann, task)[1]   # the asker sees their own question
            self.assertEqual(mine['question'], QUESTION)
            model.release.set()
            self.until(ann, task)
            self.assertNotIn(QUESTION, json.dumps(self.task(admin, task)[1], ensure_ascii=False))

    def test_an_asker_deactivated_while_it_runs_ends_withheld(self):
        model = GatedModel(REVIEWED, KEEP)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            admin, vera = team['admin'], team['vera']
            task = self.background(vera)[1]['task']
            self.assertTrue(model.reached.wait(20))
            self.assertEqual(admin.post('/api/users/disable', {'id': self.user_id(admin, 'vera'), 'disabled': True})[0], 200)
            model.release.set()
            for _ in range(200):
                row = sqlite3.connect(out / 'workspace.sqlite').execute('SELECT phase, question_id FROM ask_task WHERE id = ?', (task,)).fetchone()
                if row[0] != 'running':
                    break
                time.sleep(0.05)
            self.assertEqual(tuple(row), ('withheld', None))

    def test_a_token_revoked_while_it_runs_ends_withheld(self):
        from tests.test_access import Client
        model = GatedModel(REVIEWED, KEEP)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            ann = team['ann']
            _, made = ann.post('/api/auth/tokens', {'label': 'agent'})
            script = Client(base)
            bearer = {'headers': {'Authorization': f'Bearer {made["token"]}'}, 'origin': None}
            status, body = script.post('/api/workspace/ask', {'question': QUESTION, 'writes': 'steps', 'background': True, 'review': 'steps'}, **bearer)
            self.assertEqual(status, 202, body)
            self.assertTrue(model.reached.wait(20))
            ann.post('/api/auth/tokens/revoke', {'id': made['id']})
            model.release.set()
            task = body['task']
            for _ in range(200):
                row = sqlite3.connect(out / 'workspace.sqlite').execute('SELECT phase FROM ask_task WHERE id = ?', (task,)).fetchone()
                if row[0] != 'running':
                    break
                time.sleep(0.05)
            self.assertEqual(row[0], 'withheld')

    def test_a_person_may_have_two_runs_going_and_a_third_is_refused_and_charged_nothing(self):
        model = HoldModel()
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            ann = team['ann']
            first, second = self.background(ann)[1]['task'], self.background(ann)[1]['task']
            asks = lambda: sqlite3.connect(out / 'workspace.sqlite').execute('SELECT COUNT(*) FROM ask_budget').fetchone()[0]
            before = asks()
            status, body = self.background(ann)
            self.assertEqual(status, 429, body)
            self.assertEqual(asks(), before)   # nothing was charged for the refused one
            self.assertEqual(self.background(team['bob'])[0], 202)   # the cap is each person's own
            model.release.set()
            self.until(ann, first)
            self.until(ann, second)
            self.assertEqual(self.background(ann)[0], 202)   # a finished run gives its place back


class AdminTokenTests(BackgroundCase):
    def test_an_admins_token_sees_only_its_own_owners_tasks_and_gets_404_for_anyone_elses(self):
        from tests.test_access import Client
        model = PlanModel(CHAIN)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            ann, admin = team['ann'], team['admin']
            anns = self.background(ann)[1]['task']
            self.until(ann, anns)
            _, made = admin.post('/api/auth/tokens', {'label': 'agent'})
            script = Client(base)
            bearer = {'headers': {'Authorization': f'Bearer {made["token"]}'}, 'origin': None}
            self.assertEqual(script.get(f'/api/workspace/ask/tasks/{anns}', **bearer)[0], 404)   # the same 404 a stranger gets
            self.assertEqual([t for t in script.get('/api/workspace/tasks', **bearer)[1]['tasks'] if t['kind'] == 'ask'], [])
            status, body = script.post('/api/workspace/ask', {'question': QUESTION, 'writes': 'steps', 'background': True}, **bearer)
            self.assertEqual(status, 202, body)
            mine = self.until(script, body['task']) if False else None
            self.assertEqual(script.get(f'/api/workspace/ask/tasks/{body["task"]}', **bearer)[0], 200)   # its own owner's, as the owner's
            listed = [t['id'] for t in script.get('/api/workspace/tasks', **bearer)[1]['tasks'] if t['kind'] == 'ask']
            self.assertEqual(listed, [f'ask:{body["task"]}'])
            self.assertEqual(self.task(admin, anns)[0], 200)   # signed in as the person, an admin still sees the owner, the state and the progress


class RaceTests(BackgroundCase):
    def test_runs_started_together_never_pass_the_cap_of_two(self):
        import tempfile
        from pathlib import Path
        from ontology_poc_generator.workspace_questions import QaRefused
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'workspace.sqlite'
            open_workspace(path).close()
            user = {'id': 7, 'role': 'builder', 'display_name': 'Bo', 'username': 'bo'}
            barrier, results = threading.Barrier(8), []

            def start():
                conn = open_workspace(path)
                try:
                    barrier.wait()
                    results.append(ask_tasks.begin(conn, user, QUESTION, {'types': {}}))
                except QaRefused as exc:
                    results.append(exc.status)
                finally:
                    conn.close()
            threads = [threading.Thread(target=start) for _ in range(8)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
            self.assertEqual(sorted(r for r in results if r == 429), [429] * 6)
            self.assertEqual(len([r for r in results if r != 429]), 2)
            conn = open_workspace(path)
            for task in [r for r in results if r != 429]:
                ask_tasks.cancel(conn, task)
            conn.close()

    def test_three_asks_that_arrive_together_give_two_runs_and_a_429_that_charged_nothing(self):
        model = HoldModel()
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            ann = team['ann']
            barrier, answers = threading.Barrier(3), []

            def ask():
                barrier.wait()
                answers.append(self.background(ann))
            threads = [threading.Thread(target=ask) for _ in range(3)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
            self.assertEqual(sorted(status for status, _ in answers), [202, 202, 429], answers)
            self.assertEqual(sqlite3.connect(out / 'workspace.sqlite').execute('SELECT COUNT(*) FROM ask_budget').fetchone()[0], 2)   # the refused one was charged nothing
            model.release.set()
            for status, body in answers:
                if status == 202:
                    self.until(ann, body['task'])
