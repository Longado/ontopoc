"""The record of model calls through the real service: a question asked by a person, by a token and in the background leaves rows with the right actor, and the answer it
served is tied to them; nothing the model was sent as a value is in the record. A recorded plan stands in for the model."""
import json
import sqlite3
from contextlib import closing

from tests.test_ask_background import BackgroundCase
from tests.test_ask_in_steps import CHAIN, PlanModel
from tests.test_token_no_confirm import bearer

LEDGER_TABLES = ('model_call', 'model_sent', 'model_call_answer', 'model_hold')


def rows(out, sql='SELECT * FROM model_call ORDER BY id'):
    with closing(sqlite3.connect(out / 'workspace.sqlite')) as conn:
        conn.row_factory = sqlite3.Row
        return [dict(r) for r in conn.execute(sql)]


def strings_under(value, key, found):
    if isinstance(value, dict):
        for k, v in value.items():
            if k == key and isinstance(v, list):
                found.update(x for x in v if isinstance(x, str))
            strings_under(v, key, found)
    elif isinstance(value, list):
        for v in value:
            strings_under(v, key, found)
    return found


class RecordThroughTheService(BackgroundCase):
    def test_a_person_a_token_and_a_background_ask_each_leave_their_rows_and_their_answer(self):
        model = PlanModel(CHAIN)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            ann = team['ann']
            ann_id = self.user_id(team['admin'], 'ann')
            status, body = self.ask(ann)
            self.assertEqual(status, 200, body)
            token = ann.post('/api/auth/tokens', {'label': 'nightly', 'scope': 'all'})[1]['token']
            status, by_token = self.ask(ann, **bearer(token))
            self.assertEqual(status, 200, by_token)
            status, task = self.background(ann)
            self.assertEqual(status, 202, task)
            done = self.until(ann, task['task'])
            calls = rows(out)
            self.assertEqual(len(calls), len(model.requests))
            by_kind = [(r['actor_kind'], r['user_id'], r['token_id'] is not None, r['surface'], r['job_kind'], r['outcome']) for r in calls]
            self.assertEqual(by_kind[0], ('person', ann_id, False, 'question_writer', 'answer', 'ok'))
            self.assertEqual(by_kind[1][:3], ('token', ann_id, True))
            self.assertEqual(by_kind[-1][:3], ('person', ann_id, False))   # the background ask: the person who asked, on the task's own thread
            links = {r['job_id']: r['answer_id'] for r in rows(out, 'SELECT * FROM model_call_answer')}
            self.assertEqual(sorted(links.values()), sorted([body['id'], by_token['id'], done['question_id']]))
            for call, answer_id in zip(calls, (body['id'], by_token['id'], done['question_id'])):
                self.assertEqual(links[call['job_id']], answer_id)

    def test_what_the_model_was_sent_as_values_is_not_in_the_record(self):
        model = PlanModel(CHAIN)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            self.assertEqual(self.ask(team['ann'])[0], 200)
            sent_values = strings_under(model.requests, 'values', set())
            names = strings_under(model.requests, 'path', set())
            planted = {v for v in sent_values if len(v) >= 2 and v not in names}
            self.assertTrue(planted, 'the catalog sent no value to look for')
            with closing(sqlite3.connect(out / 'workspace.sqlite')) as conn:
                text = json.dumps([conn.execute(f'SELECT * FROM {t}').fetchall() for t in LEDGER_TABLES], ensure_ascii=False)
                chained = json.dumps(conn.execute("SELECT before_json, after_json FROM log WHERE change LIKE 'model%'").fetchall(), ensure_ascii=False)
            self.assertEqual([v for v in planted if v in text or v in chained], [])
            sets = [json.loads(r['json']) for r in rows(out, 'SELECT json FROM model_sent')]
            self.assertTrue(any(g['columns'] for s in sets for g in s))
            self.assertTrue(all(g['dataset'] is not None for s in sets for g in s if g['columns']))   # the catalog's own datasets carry their ids

    def test_a_call_nobody_is_known_for_is_refused_and_the_model_is_not_asked(self):
        from ontology_poc_generator import actor, model_ledger
        from ontology_poc_generator.agent_harness import LoggedGateway, ask_model
        model = PlanModel(CHAIN)
        with self.service(gateway=model) as (base, out):
            self.planted_team(base)
            before = len(model.requests)
            logged = LoggedGateway(model, out / 'x.jsonl', ledger=model_ledger.Ledger(out / 'workspace.sqlite', sign_in=True))
            self.addCleanup(actor.set_actor, None)
            actor.set_actor(None)
            judgement = ask_model(logged, 'question_writer', 'v', 's', {}, sent=model_ledger.NONE)
            self.assertEqual((len(model.requests), judgement.failure, judgement.status), (before, 'request', 503))
            self.assertEqual(rows(out)[-1]['outcome'], 'blocked_actor')
