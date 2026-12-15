"""Row 34, second half: a long question in steps can run as a background task. The ask returns at once with a task id; the run's progress (steps done, the step
now running) is on the task and on the Tasks page; when it ends the asker gets a notice; the finished answer opens like any other. Access is read when the run
starts and again when it ends: a reader whose rows or columns changed meanwhile is not shown what was worked out under the old access (reopening withholds it, the
notice says so). Recorded replies only: no real model."""
import json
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
            self.release.wait(20)
        return super().complete_json(**kw)


class BackgroundCase(StepsCase):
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
