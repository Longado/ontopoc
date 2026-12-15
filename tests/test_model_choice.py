"""Row 60: more than one model on the provider already configured (EIP_MODELS: a name, a group and tags each), and an admin's choice of the active model for each
place of the product, kept in the workspace and logged. The gateway is fake and holds a made-up key; no key is added, changed, sent or shown."""
import base64
import json
import os
import sqlite3
import threading
import unittest
from unittest import mock

from ontology_poc_generator import ontology_server
from ontology_poc_generator.agent_harness import AGENTS
from ontology_poc_generator.ontology_server import make_server
from ontology_poc_generator.recognition import ModelCompletion
from tests.test_access import Client, GateTestCase, GOOD
from tests.test_ontology_ask_server import CSV, QuestionModel

KEY = 'sk-test-PLANTEDKEY-0123456789abcdef'
LIST = json.dumps([{'name': 'alt-model', 'group': 'Fast', 'tags': ['cheap', 'quick']}, {'name': 'big-model', 'group': 'Deep', 'tags': ['slow']}])


class Fake(QuestionModel):
    """A fake service on one provider: the same key, a model name that with_model changes."""
    _api_key = KEY
    provider = 'deepseek'
    reads_images = False

    def __init__(self, model='deepseek-flash'):
        self.model = model

    def with_model(self, name):
        return Fake(name)

    def complete_json(self, *, system_prompt, user_prompt, **limits):
        done = super().complete_json(system_prompt=system_prompt, user_prompt=user_prompt)
        return ModelCompletion(provider='fake', model=self.model, content=done.content, usage={'prompt_tokens': 10, 'completion_tokens': 5})


def models_of(raw, default='deepseek-flash'):
    from ontology_poc_generator import model_choice
    return model_choice.parse_models(raw, default)


class ModelListTests(unittest.TestCase):
    def test_the_default_alone_when_the_setting_is_absent(self):
        self.assertEqual(models_of(None), [{'name': 'deepseek-flash', 'group': '', 'tags': [], 'default': True}])
        self.assertEqual(models_of(''), models_of(None))

    def test_a_json_list_with_groups_and_tags_and_the_default_first(self):
        found = models_of(LIST)
        self.assertEqual([m['name'] for m in found], ['deepseek-flash', 'alt-model', 'big-model'])
        self.assertEqual(found[1], {'name': 'alt-model', 'group': 'Fast', 'tags': ['cheap', 'quick'], 'default': False})
        self.assertEqual([m['default'] for m in found], [True, False, False])

    def test_a_comma_list_is_names_only(self):
        found = models_of('alt-model, big-model ,,alt-model')
        self.assertEqual([m['name'] for m in found], ['deepseek-flash', 'alt-model', 'big-model'])
        self.assertEqual(found[1]['group'], '')

    def test_the_default_named_in_the_list_keeps_its_group_and_tags(self):
        found = models_of(json.dumps([{'name': 'deepseek-flash', 'group': 'Main', 'tags': ['default-tag']}]))
        self.assertEqual(found, [{'name': 'deepseek-flash', 'group': 'Main', 'tags': ['default-tag'], 'default': True}])

    def test_bad_json_and_bad_entries_leave_the_default_and_the_good_entries(self):
        self.assertEqual([m['name'] for m in models_of('[{"name": ')], ['deepseek-flash'])
        found = models_of(json.dumps([{'name': 5}, 'x', {'group': 'g'}, {'name': '  '}, {'name': 'ok-model', 'tags': 'notalist'}, None]))
        self.assertEqual([m['name'] for m in found], ['deepseek-flash', 'x', 'ok-model'])   # a bare string is a name; a bad tags field is none
        self.assertEqual(found[2]['tags'], [])

    def test_names_groups_and_tags_are_capped_and_no_other_field_is_kept(self):
        found = models_of(json.dumps([{'name': 'n' * 500, 'group': 'g' * 500, 'tags': ['t' * 500] * 40, 'api_key': KEY, 'key': KEY, 'url': 'http://x'}] + [{'name': f'm{i}'} for i in range(200)]))
        self.assertEqual(len(found[1]['name']), 100)
        self.assertEqual(len(found[1]['group']), 50)
        self.assertEqual(len(found[1]['tags']), 10)
        self.assertTrue(all(len(t) <= 30 for t in found[1]['tags']))
        self.assertLessEqual(len(found), 50)
        self.assertEqual(set(found[1]), {'name', 'group', 'tags', 'default'})
        self.assertNotIn(KEY, json.dumps(found))


class ModelChoiceTests(GateTestCase):
    def build(self, admin):
        status, run = admin.post('/api/ontology/build', {'filename': 'orders.csv', 'content_base64': base64.b64encode(CSV).decode(), 'purpose': '哪个客户订单最多？'})
        self.assertEqual(status, 200, run)

    def served(self, out):
        lines = [json.loads(l) for l in (out / 'model_calls.jsonl').read_text(encoding='utf-8').splitlines()]
        return {a: sorted({l['model'] for l in lines if l['agent'] == a}) for a in {l['agent'] for l in lines}}

    def log(self, out):
        conn = sqlite3.connect(out / 'workspace.sqlite')
        try:
            return conn.execute("SELECT who, element_id, change, before_json, after_json FROM log WHERE element_id LIKE 'setting:model:%'").fetchall()
        finally:
            conn.close()

    def choose(self, client, place, model, **more):
        return client.post('/api/workspace/model/choose', {'place': place, 'model': model, **more})

    def test_the_page_lists_the_models_and_every_place_starts_on_the_default(self):
        with mock.patch.dict(os.environ, {'EIP_MODELS': LIST}), self.service(gateway=Fake()) as (base, out):
            status, page = self.team(base)['admin'].get('/api/workspace/model')
            self.assertEqual(status, 200)
            self.assertEqual([(m['name'], m['group'], m['tags'], m['default']) for m in page['models']],
                             [('deepseek-flash', '', [], True), ('alt-model', 'Fast', ['cheap', 'quick'], False), ('big-model', 'Deep', ['slow'], False)])
            self.assertTrue(all(p['model'] == 'deepseek-flash' and p['choice'] is None for p in page['places']))

    def test_an_admin_chooses_a_model_for_one_place_and_the_next_call_there_uses_it(self):
        with mock.patch.dict(os.environ, {'EIP_MODELS': LIST}), self.service(gateway=Fake()) as (base, out):
            admin = self.team(base)['admin']
            status, body = self.choose(admin, 'question_writer', 'alt-model')
            self.assertEqual(status, 200, body)
            page = admin.get('/api/workspace/model')[1]
            places = {p['agent']: p for p in page['places']}
            self.assertEqual((places['question_writer']['model'], places['question_writer']['choice']), ('alt-model', 'alt-model'))
            self.assertEqual((places['table_modeller']['model'], places['table_modeller']['choice']), ('deepseek-flash', None))
            self.build(admin)
            served = self.served(out)
            self.assertEqual(served['question_writer'], ['alt-model'])
            self.assertEqual(served['table_modeller'], ['deepseek-flash'])

    def test_the_change_is_logged_with_who_the_place_and_the_model_before_and_after(self):
        with mock.patch.dict(os.environ, {'EIP_MODELS': LIST}), self.service(gateway=Fake()) as (base, out):
            admin = self.team(base)['admin']
            self.choose(admin, 'question_writer', 'alt-model')
            self.choose(admin, 'question_writer', 'big-model')
            lines = self.log(out)
            self.assertEqual([(w, e, c, json.loads(b), json.loads(a)) for w, e, c, b, a in lines],
                             [('root', 'setting:model:question_writer', 'setting_changed', {'model': None}, {'model': 'alt-model'}),
                              ('root', 'setting:model:question_writer', 'setting_changed', {'model': 'alt-model'}, {'model': 'big-model'})])
            before = len(lines)
            self.choose(admin, 'question_writer', 'big-model')   # the same again changes nothing and writes nothing
            self.assertEqual(len(self.log(out)), before)

    def test_an_empty_choice_goes_back_to_the_default(self):
        with mock.patch.dict(os.environ, {'EIP_MODELS': LIST}), self.service(gateway=Fake()) as (base, out):
            admin = self.team(base)['admin']
            self.choose(admin, 'question_writer', 'alt-model')
            self.assertEqual(self.choose(admin, 'question_writer', None)[0], 200)
            place = next(p for p in admin.get('/api/workspace/model')[1]['places'] if p['agent'] == 'question_writer')
            self.assertEqual((place['model'], place['choice']), ('deepseek-flash', None))
            self.assertEqual(json.loads(self.log(out)[-1][4]), {'model': None})
            self.build(admin)
            self.assertEqual(self.served(out)['question_writer'], ['deepseek-flash'])

    def test_a_place_or_model_that_does_not_exist_is_refused_and_writes_nothing(self):
        with mock.patch.dict(os.environ, {'EIP_MODELS': LIST}), self.service(gateway=Fake()) as (base, out):
            admin = self.team(base)['admin']
            for place, model in (('free_chat', 'alt-model'), ('question_writer', 'not-in-the-list'), (None, 'alt-model'), ('question_writer', 5), ('question_writer', ['alt-model'])):
                status, body = self.choose(admin, place, model)
                self.assertEqual(status, 400, (place, model, body))
            self.assertEqual(self.log(out), [])

    def test_the_choice_is_kept_and_a_model_that_has_left_the_list_falls_back_to_the_default(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as keep:
            keep = Path(keep)
            with mock.patch.dict(os.environ, {'EIP_MODELS': LIST}):
                self.run_server(keep, lambda admin: self.choose(admin, 'question_writer', 'alt-model'), first=True)

            def look(admin):
                page = admin.get('/api/workspace/model')[1]
                self.build(admin)
                return next(p for p in page['places'] if p['agent'] == 'question_writer')
            with mock.patch.dict(os.environ, {'EIP_MODELS': LIST}):
                self.assertEqual(self.run_server(keep, look)['model'], 'alt-model')   # a new service still has it
            with mock.patch.dict(os.environ, {'EIP_MODELS': json.dumps([{'name': 'big-model'}])}):
                gone = self.run_server(keep, look)   # alt-model has left the list
            self.assertEqual((gone['model'], gone['choice']), ('deepseek-flash', None))
            lines = [json.loads(l) for l in (keep / 'model_calls.jsonl').read_text(encoding='utf-8').splitlines()]
            self.assertEqual([l['model'] for l in lines if l['agent'] == 'question_writer'], ['alt-model', 'deepseek-flash'])

    def run_server(self, out, act, first=False):
        from ontology_poc_generator import accounts
        from ontology_poc_generator.workspace_store import open_workspace
        server = make_server(port=0, gateway=Fake(), output_dir=out)
        if first:
            conn = open_workspace(out / 'workspace.sqlite')
            accounts.create_user(conn, 'root', '管理员', 'admin', GOOD, 'host', must_change=False)
            conn.close()
        thread = threading.Thread(target=lambda: server.serve_forever(poll_interval=0.01), daemon=True)
        thread.start()
        try:
            admin = Client(f'http://127.0.0.1:{server.server_port}')
            admin.login('root')
            return act(admin)
        finally:
            server.shutdown()
            server.server_close()
            thread.join()

    def test_builder_viewer_token_guest_and_signed_out_are_refused_and_nothing_is_written(self):
        with mock.patch.dict(os.environ, {'EIP_MODELS': LIST}), self.service(gateway=Fake()) as (base, out):
            team = self.team(base)
            _, made = team['admin'].post('/api/auth/tokens', {'label': 'script'})
            bearer = {'headers': {'Authorization': f'Bearer {made["token"]}'}, 'origin': None}
            self.assertEqual(self.choose(team['builder'], 'question_writer', 'alt-model')[0], 403)
            self.assertEqual(self.choose(team['viewer'], 'question_writer', 'alt-model')[0], 403)
            self.assertEqual(team['admin'].post('/api/workspace/model/choose', {'place': 'question_writer', 'model': 'alt-model'}, **bearer)[0], 403)
            self.assertEqual(self.choose(Client(base), 'question_writer', 'alt-model')[0], 401)
            self.assertEqual(self.log(out), [])
            place = next(p for p in team['admin'].get('/api/workspace/model')[1]['places'] if p['agent'] == 'question_writer')
            self.assertIsNone(place['choice'])

    def test_a_demo_guest_is_refused(self):
        from tests.test_demo_mode import Browser, serving
        with serving(True) as (base, _):
            guest = Browser(base)
            guest.call('POST', '/api/auth/demo', {})
            self.assertEqual(guest.call('POST', '/api/workspace/model/choose', {'place': 'question_writer', 'model': 'x'})[0], 403)

    def test_a_service_with_no_model_refuses_a_choice(self):
        with self.service(gateway=None) as (base, out):
            status, body = self.choose(self.team(base)['admin'], 'question_writer', 'alt-model')
            self.assertIn(status, (409, 503), body)
            self.assertEqual(self.log(out), [])

    def test_no_key_is_added_sent_stored_logged_or_shown(self):
        seen = []

        class Watching(Fake):
            def with_model(self, name):
                seen.append(name)
                return Watching(name)

        with mock.patch.dict(os.environ, {'EIP_MODELS': LIST, 'DEEPSEEK_API_KEY': 'sk-env-PLANTEDENV-99887766'}), self.service(gateway=Watching()) as (base, out):
            admin = self.team(base)['admin']
            status, body = self.choose(admin, 'question_writer', 'alt-model', api_key='sk-posted-PLANTEDPOST', key='sk-posted-PLANTEDPOST', api_base='http://evil.test')
            self.assertEqual(status, 200)
            self.build(admin)
            page = admin.get('/api/workspace/model')[1]
            everything = json.dumps([body, page, self.log(out)], ensure_ascii=False) + (out / 'model_calls.jsonl').read_text(encoding='utf-8')
            for secret in (KEY, 'PLANTEDKEY', 'PLANTEDENV', 'PLANTEDPOST', 'evil.test', 'sk-'):
                self.assertNotIn(secret, everything)
            conn = sqlite3.connect(out / 'workspace.sqlite')
            stored = json.dumps(conn.execute('SELECT * FROM setting').fetchall())
            conn.close()
            self.assertNotIn('PLANTEDPOST', stored)
            self.assertEqual(set(seen), {'alt-model'})   # only a model name went to the gateway


if __name__ == '__main__':
    unittest.main()
