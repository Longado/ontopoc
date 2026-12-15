"""Stage 4.1 and 4.2: the skill library, and the Python script a skill may carry.

A space skill is a tracked definition (skill:<name>): put forward by a builder at the page, confirmed by another person, with a use list (who may attach it to a
profile or run its script) and an edit list. A profile holds it by reference (library_skills), so confirming a new version of the skill changes every profile
that uses it. A personal skill is its owner's: no one else sees, uses or edits it; it goes into the owner's own prompts only. A skill's script runs in the Python
sandbox under the skill's policy (off, ask, allowed); its output is outside text and never confirmed; it reads what the asking person may read.

Walked through the real service on the invented planted workspace (tests.test_ask_in_steps); the script tests skip where the pinned sandbox runtime is not
installed. No model is asked for a script: the only model is the fake that writes a plan."""
import os
from unittest import mock
import json
import sqlite3
import unittest

from ontology_poc_generator import pipeline_python
from tests.test_agent_profiles import PROFILE, TWO_STEPS, ProfileCase
from tests.test_ask_in_steps import PlanModel
from tests.test_published_functions import ORDERS

SANDBOX = pipeline_python.availability()
NEEDS_SANDBOX = unittest.skipUnless(SANDBOX['available'], f'the Python step sandbox is not installed here: {SANDBOX["reason"]}')
URL = '/api/workspace/skills'
TONE = '---\nname: order-desk-tone\ndescription: How the order desk words its answers.\n---\n\nName the customer first. Say amounts in CNY.\n'
TONE_V2 = TONE.replace('Name the customer first.', 'Lead with the order number.')
SKILL = {'scope': 'space', 'files': [{'path': 'SKILL.md', 'text': TONE}]}
CODE = ("def process(tables):\n"
        "    return [{'order_no': r['订单号'], 'customer': r['客户编号'], 'amount': r.get('金额')} for r in tables['orders']]\n")
SCRIPT = {'code': CODE, 'inputs': [{'name': 'orders', 'type': 'order'}],
          'columns': [{'name': 'order_no', 'type': 'text'}, {'name': 'customer', 'type': 'text'}, {'name': 'amount', 'type': 'text'}]}
SECOND = {**PROFILE, 'english_name': 'sales_desk_two', 'name': 'Second desk'}


class SkillCase(ProfileCase):
    def ok(self, response, status=200):
        self.assertEqual(response[0], status, response[1])
        return response[1]

    def make(self, client, status=200, **changes):
        return self.ok(client.post(URL, {**SKILL, **changes}), status)

    def publish(self, client, shown):
        return self.ok(client.post(f'{URL}/confirm', {'id': shown['id'], 'version': shown['version']}))

    def edit(self, client, shown, status=200, **changes):
        return self.ok(client.post(f'{URL}/update', {'id': shown['id'], 'version': shown['version'], **changes}), status)

    def shared(self, team, **changes):
        """The tone skill, put forward by Ann and published by Bob."""
        return self.publish(team['bob'], self.make(team['ann'], **changes))

    def attached(self, team, name='sales_desk', skills=('order-desk-tone',)):
        return self.confirm(team['bob'], self.propose(team['ann'], english_name=name, name=name, library_skills=list(skills)))

    def prompt_of(self, team, model, profile, who='ann'):
        status, body = self.ask_through(team[who], profile)
        self.assertEqual((status, body['status']), (200, 'answered'), body)
        return model.prompts[-1]

    def python_on(self, team):
        self.ok(team['admin'].post('/api/settings', {'python_steps': True}))

    def user_id(self, admin, name):
        return next(u['id'] for u in admin.get('/api/users')[1]['users'] if u['username'] == name)


class LibraryTests(SkillCase):
    @mock.patch.dict(os.environ, {'ONTOPOC_ASK_CALLS': '1'})   # no looks at the plan: the prompt is what it was before row 34 added its block
    def test_one_skill_used_by_two_profiles_and_editing_it_changes_both(self):
        model = PlanModel(TWO_STEPS)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            ann, bob = team['ann'], team['bob']
            made = self.make(ann)
            self.assertEqual((made['state'], made['scope'], made['id']), ('checked', 'space', 'order-desk-tone'))
            self.assertEqual(self.ok(ann.post(f'{URL}/confirm', {'id': made['id'], 'version': made['version']}), 403)['code'], 'self')
            published = self.publish(bob, made)
            self.assertEqual((published['state'], published['published']['version']), ('confirmed', 1))
            first, second = self.attached(team, 'sales_desk'), self.attached(team, 'sales_desk_two')
            self.assertEqual(first['state'], 'confirmed')
            self.assertEqual([s['name'] for s in first['library_skills']], ['order-desk-tone'])
            for name in ('sales_desk', 'sales_desk_two'):
                prompt = self.prompt_of(team, model, name)
                block = prompt[prompt.index('-----END TEAM INSTRUCTIONS-----'):]
                self.assertIn('Name the customer first.', block)
                self.assertLess(block.index('-----BEGIN IMPORTED SKILL TEXT-----'), block.index('Name the customer first.'))
                self.assertIn('outside', block.lower())
            edited = self.edit(ann, published, files=[{'path': 'SKILL.md', 'text': TONE_V2}])
            self.assertEqual(edited['state'], 'checked')
            for name in ('sales_desk', 'sales_desk_two'):   # the edit waits: callers keep what was last confirmed
                self.assertIn('Name the customer first.', self.prompt_of(team, model, name))
            self.publish(bob, edited)
            for name in ('sales_desk', 'sales_desk_two'):
                prompt = self.prompt_of(team, model, name)
                self.assertIn('Lead with the order number.', prompt)
                self.assertNotIn('Name the customer first.', prompt)
            self.assertEqual(self.ok(ann.get('/api/workspace/profiles/sales_desk'))['state'], 'confirmed')   # no profile was put forward again
            lines = [json.loads(line) for line in (out / 'model_calls.jsonl').read_text(encoding='utf-8').splitlines()]
            self.assertEqual(lines[-1]['prompt_version'], 'workspace_query_text.v3+agent_profile.v1+library_skill.v1')

    @mock.patch.dict(os.environ, {'ONTOPOC_ASK_CALLS': '1'})   # no looks at the plan: the prompt is what it was before row 34 added its block
    def test_a_profile_without_library_skills_is_exactly_what_it_was(self):
        model = PlanModel(TWO_STEPS)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            made = self.confirmed(team)
            self.assertNotIn('library_skills', made)
            prompt = self.prompt_of(team, model, made['id'])
            self.assertNotIn('SKILL', prompt)
            lines = [json.loads(line) for line in (out / 'model_calls.jsonl').read_text(encoding='utf-8').splitlines()]
            self.assertEqual(lines[-1]['prompt_version'], 'workspace_query_text.v3+agent_profile.v1')

    def test_a_skill_is_attached_only_when_published_and_the_person_may_use_it(self):
        with self.service() as (base, out):
            team = self.planted_team(base)
            ann, bob = team['ann'], team['bob']
            made = self.make(ann)
            refused = self.ok(ann.post('/api/workspace/profiles', {**PROFILE, 'library_skills': ['order-desk-tone']}), 409)   # not published yet
            self.assertIn('order-desk-tone', refused['error'])
            self.ok(ann.post('/api/workspace/profiles', {**PROFILE, 'library_skills': ['nothing-here']}), 404)
            self.publish(bob, made)
            shown = self.ok(ann.get(f'{URL}/order-desk-tone'))
            only_ann = self.edit(ann, shown, use={'people': [self.user_id(team['admin'], 'ann')], 'roles': []})
            self.publish(bob, only_ann)
            self.ok(bob.post('/api/workspace/profiles', {**PROFILE, 'library_skills': ['order-desk-tone']}), 403)   # not on its use list
            self.ok(ann.post('/api/workspace/profiles', {**PROFILE, 'library_skills': ['order-desk-tone']}))

    def test_who_may_edit_a_space_skill_follows_its_edit_list_and_no_token_writes_one(self):
        with self.service() as (base, out):
            team = self.planted_team(base)
            admin, ann, bob = team['admin'], team['ann'], team['bob']
            made = self.make(ann)
            self.ok(team['vera'].post(URL, SKILL), 403)   # a viewer writes none
            listed = self.edit(ann, made, editors={'people': [self.user_id(admin, 'ann')], 'roles': []})
            self.edit(bob, listed, 403, files=[{'path': 'SKILL.md', 'text': TONE_V2}])
            self.edit(admin, listed, files=[{'path': 'SKILL.md', 'text': TONE_V2}])
            made_token = self.ok(admin.post('/api/users/tokens', {'user_id': self.user_id(admin, 'bob'), 'label': 'agent', 'scope': 'all'}))
            token = {'headers': {'Authorization': f'Bearer {made_token["token"]}'}, 'origin': None}
            current = self.ok(ann.get(f'{URL}/order-desk-tone'))
            for path, body in ((URL, {**SKILL, 'files': [{'path': 'SKILL.md', 'text': TONE.replace('order-desk-tone', 'other-one')}]}),
                               (f'{URL}/update', {'id': 'order-desk-tone', 'version': current['version'], 'files': [{'path': 'SKILL.md', 'text': TONE_V2}]}),
                               (f'{URL}/confirm', {'id': 'order-desk-tone', 'version': current['version']}),
                               (f'{URL}/run', {'skill': 'order-desk-tone'}), (f'{URL}/decide', {'request': 1, 'decision': 'approve'})):
                self.assertEqual(bob.post(path, body, **token)[0], 403, path)

    def test_every_change_is_logged_with_who_made_it(self):
        with self.service() as (base, out):
            team = self.planted_team(base)
            made = self.make(team['ann'])
            self.edit(team['ann'], made, files=[{'path': 'SKILL.md', 'text': TONE_V2}])
            with sqlite3.connect(out / 'workspace.sqlite') as conn:
                lines = conn.execute("SELECT change, user_id FROM log WHERE element_id = 'skill:order-desk-tone' ORDER BY rowid").fetchall()
            self.assertGreaterEqual(len(lines), 2)
            self.assertEqual({u for _, u in lines}, {self.user_id(team['admin'], 'ann')})

    def test_an_imported_skill_stays_on_its_profile_and_the_library_lists_it_as_profile_local(self):
        from tests.test_skill_import import GOOD, SkillCase as ImportCase, folder
        model = PlanModel(TWO_STEPS)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            made = self.confirmed(team)
            edited = ImportCase.import_skill(self, team['bob'], made, files=folder(GOOD))
            self.confirm(team['ann'], edited)
            self.assertIn('Name the customer first.', self.prompt_of(team, model, made['id']))
            listed = self.ok(team['ann'].get(URL))
            self.assertEqual([(p['profile'], p['name']) for p in listed['profile_local']], [('sales_desk', 'order-desk-tone')])
            self.assertEqual(listed['skills'], [])


class PersonalTests(SkillCase):
    def test_a_personal_skill_is_seen_used_and_edited_only_by_its_owner(self):
        model = PlanModel(TWO_STEPS, TWO_STEPS)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            ann, bob = team['ann'], team['bob']
            profile = self.confirmed(team)
            made = self.make(ann, scope='personal', profiles=['sales_desk'])
            self.assertEqual((made['scope'], made['id']), ('personal', '~order-desk-tone'))
            self.assertEqual([s['name'] for s in self.ok(ann.get('/api/workspace/profiles/sales_desk'))['my_skills']], ['order-desk-tone'])
            self.assertNotIn('my_skills', self.ok(bob.get('/api/workspace/profiles/sales_desk')))
            self.assertIn('Name the customer first.', self.prompt_of(team, model, profile['id'], 'ann'))
            self.assertNotIn('Name the customer first.', self.prompt_of(team, model, profile['id'], 'bob'))
            self.ok(bob.get(f'{URL}/~order-desk-tone'), 404)
            self.ok(bob.post(f'{URL}/update', {'id': '~order-desk-tone', 'version': made['version'], 'files': [{'path': 'SKILL.md', 'text': TONE_V2}]}), 404)
            self.assertEqual(self.ok(bob.get(URL))['skills'], [])
            self.assertEqual([s['id'] for s in self.ok(ann.get(URL))['skills']], ['~order-desk-tone'])
            mine = self.edit(ann, made, files=[{'path': 'SKILL.md', 'text': TONE_V2}])   # its owner's edit is in use at once: nobody else is asked
            self.assertEqual(mine['state'], 'personal')
            self.ok(ann.post(f'{URL}/confirm', {'id': '~order-desk-tone', 'version': mine['version']}), 409)

    def test_a_personal_skill_may_share_a_name_with_a_space_skill_and_with_another_persons(self):
        with self.service() as (base, out):
            team = self.planted_team(base)
            self.make(team['ann'], scope='personal')
            self.make(team['bob'], scope='personal')
            self.make(team['ann'])
            self.make(team['ann'], 409)   # the space name is taken


class AskWithoutSandboxTests(SkillCase):
    def test_an_ask_request_waits_and_is_decided_whether_or_not_the_sandbox_is_here(self):
        """The request and the decision are records and log lines of their own: they need no sandbox (only the run of an approved request does)."""
        with self.service() as (base, out):
            team = self.planted_team(base)
            ann, bob = team['ann'], team['bob']
            self.publish(bob, self.make(ann, script=SCRIPT, policy='ask'))
            waiting = self.ok(ann.post(f'{URL}/run', {'skill': 'order-desk-tone'}))
            self.assertEqual(waiting['record']['state'], 'waiting')
            number = waiting['record']['id']
            self.ok(ann.post(f'{URL}/decide', {'request': number, 'decision': 'approve'}), 403)
            self.assertEqual(self.ok(bob.post(f'{URL}/decide', {'request': number, 'decision': 'approve'}))['record']['state'], 'approved')
            with sqlite3.connect(out / 'workspace.sqlite') as conn:
                changes = [c for (c,) in conn.execute("SELECT change FROM log WHERE element_id = 'skill:order-desk-tone' ORDER BY rowid")]
            self.assertIn('skill_run_requested', changes)
            self.assertIn('skill_run_approved', changes)


@NEEDS_SANDBOX
class ScriptTests(SkillCase):
    def scripted(self, team, policy, **more):
        made = self.make(team['ann'], script=SCRIPT, policy=policy, **more)
        return self.publish(team['bob'], made)

    def run_skill(self, client, status=200, **body):
        return self.ok(client.post(f'{URL}/run', {'skill': 'order-desk-tone', **body}), status)

    def test_a_script_never_runs_under_off(self):
        with self.service() as (base, out):
            team = self.planted_team(base)
            self.python_on(team)
            self.scripted(team, 'off')
            refused = self.run_skill(team['ann'], 403)
            self.assertEqual(refused['code'], 'off')
            with sqlite3.connect(out / 'workspace.sqlite') as conn:
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM sqlite_master WHERE name = 'skill_run'").fetchone()[0] and conn.execute('SELECT COUNT(*) FROM skill_run').fetchone()[0], 0)

    def test_a_script_runs_under_allowed_and_its_output_is_outside_text_never_confirmed(self):
        with self.service() as (base, out):
            team = self.planted_team(base)
            self.python_on(team)
            self.scripted(team, 'allowed')
            ran = self.run_skill(team['ann'])
            self.assertEqual(ran['record']['state'], 'ran')
            output = ran['output']
            self.assertIs(output['outside_text'], True)
            self.assertIs(output['confirmed'], False)
            self.assertIn('label', output)
            self.assertEqual(len(output['rows']), len(ORDERS))
            self.assertEqual(ran['record']['model_calls'], 0)
            kept = self.ok(team['ann'].get(f'{URL}/runs/{ran["record"]["id"]}'))
            self.assertIs(kept['output']['outside_text'], True)
            self.assertIs(kept['output']['confirmed'], False)

    def test_a_script_under_ask_waits_for_another_person_to_approve_that_run(self):
        with self.service() as (base, out):
            team = self.planted_team(base)
            self.python_on(team)
            ann, bob, vera = team['ann'], team['bob'], team['vera']
            self.scripted(team, 'ask')
            waiting = self.run_skill(ann)
            self.assertEqual((waiting['record']['state'], 'output' in waiting), ('waiting', False))
            number = waiting['record']['id']
            self.run_skill(ann, 409, request=number)   # not approved yet: nothing runs
            self.ok(ann.post(f'{URL}/decide', {'request': number, 'decision': 'approve'}), 403)   # not by the one who asked
            self.ok(vera.post(f'{URL}/decide', {'request': number, 'decision': 'approve'}), 403)   # a viewer decides nothing
            queue = self.ok(bob.get('/api/workspace/queue'))
            card = next(i for i in queue['items'] if i['kind'] == 'skill_run')
            self.assertEqual((card['record'], card['can_confirm']), (number, True))
            self.assertFalse(next(i for i in self.ok(ann.get('/api/workspace/queue'))['items'] if i['kind'] == 'skill_run')['can_confirm'])
            self.assertEqual(self.ok(bob.post(f'{URL}/decide', {'request': number, 'decision': 'approve'}))['record']['state'], 'approved')
            self.run_skill(bob, 403, request=number)   # the approval is for the person who asked
            ran = self.run_skill(ann, request=number)
            self.assertEqual((ran['record']['state'], ran['record']['decided_by']), ('ran', 'Bob'))
            self.assertIs(ran['output']['outside_text'], True)
            self.run_skill(ann, 409, request=number)   # one approval is for one run
            self.assertFalse([i for i in self.ok(bob.get('/api/workspace/queue'))['items'] if i['kind'] == 'skill_run'])

    def test_a_rejected_request_and_a_request_whose_script_changed_do_not_run(self):
        with self.service() as (base, out):
            team = self.planted_team(base)
            self.python_on(team)
            ann, bob = team['ann'], team['bob']
            published = self.scripted(team, 'ask')
            first = self.run_skill(ann)['record']['id']
            self.ok(bob.post(f'{URL}/decide', {'request': first, 'decision': 'reject', 'reason': 'not now'}))
            self.run_skill(ann, 409, request=first)
            second = self.run_skill(ann)['record']['id']
            self.assertNotEqual(first, second)
            self.ok(bob.post(f'{URL}/decide', {'request': second, 'decision': 'approve'}))
            changed = self.edit(ann, published, script={**SCRIPT, 'code': CODE.replace("r['订单号']", "r['客户编号']")})
            self.publish(bob, changed)
            self.assertEqual(self.run_skill(ann, 409, request=second)['code'], 'changed')   # the approval was for other code

    def test_a_policy_change_is_an_edit_confirmed_by_another_person(self):
        with self.service() as (base, out):
            team = self.planted_team(base)
            self.python_on(team)
            published = self.scripted(team, 'off')
            self.run_skill(team['ann'], 403)
            self.edit(team['ann'], published, policy='allowed')
            self.run_skill(team['ann'], 403)   # still off: the change waits
            shown = self.ok(team['ann'].get(f'{URL}/order-desk-tone'))
            self.publish(team['bob'], shown)
            self.assertEqual(self.run_skill(team['ann'])['record']['state'], 'ran')

    def test_a_script_reads_only_what_the_asking_person_may_read(self):
        with self.service() as (base, out):
            team = self.planted_team(base)
            self.python_on(team)
            admin, ann, bob, vera = team['admin'], team['ann'], team['bob'], team['vera']
            self.scripted(team, 'allowed')
            self.ok(admin.post('/api/workspace/row-rules', {'type': 'order', 'rules': [{'column': '客户编号', 'value': 'KH026', 'user_ids': [self.user_id(admin, 'vera')]}]}))
            self.ok(admin.post('/api/workspace/column-access', {'type': 'order', 'column': '金额', 'visible_to': [self.user_id(admin, 'bob')]}))
            mine = [r for r in ORDERS if r['客户编号'] == 'KH026']
            seen = self.run_skill(vera)
            self.assertEqual(len(seen['output']['rows']), len(mine))
            self.assertEqual({r[1] for r in seen['output']['rows']}, {'KH026'})
            self.assertEqual({r[2] for r in seen['output']['rows']}, {None})   # the hidden column never reached the code
            self.assertEqual(len(self.run_skill(admin)['output']['rows']), len(ORDERS))
            self.assertEqual(self.run_skill(bob)['output']['rows'], [])

    def test_an_approved_run_reads_as_the_person_who_asked_not_the_one_who_approved(self):
        with self.service() as (base, out):
            team = self.planted_team(base)
            self.python_on(team)
            admin, bob, vera = team['admin'], team['bob'], team['vera']
            self.scripted(team, 'ask', use={'people': [], 'roles': ['viewer', 'builder']})
            self.ok(admin.post('/api/workspace/row-rules', {'type': 'order', 'rules': [{'column': '客户编号', 'value': 'KH026', 'user_ids': [self.user_id(admin, 'vera')]}]}))
            number = self.run_skill(vera)['record']['id']
            self.ok(admin.post(f'{URL}/decide', {'request': number, 'decision': 'approve'}))
            ran = self.run_skill(vera, request=number)
            self.assertEqual({r[1] for r in ran['output']['rows']}, {'KH026'})   # Vera's rows, though an admin approved it
            self.assertEqual(ran['record']['requester'], 'Vera')

    def test_the_use_list_decides_who_may_run_and_a_personal_script_is_its_owners(self):
        with self.service() as (base, out):
            team = self.planted_team(base)
            self.python_on(team)
            self.scripted(team, 'allowed', use={'people': [self.user_id(team['admin'], 'ann')], 'roles': []})
            self.run_skill(team['vera'], 404)
            self.run_skill(team['bob'], 403)   # a builder sees the skill but is not on its use list
            self.assertEqual(self.run_skill(team['ann'])['record']['state'], 'ran')
            self.make(team['bob'], scope='personal', script=SCRIPT, policy='allowed', files=[{'path': 'SKILL.md', 'text': TONE.replace('order-desk-tone', 'bobs-own')}])
            self.assertEqual(self.ok(team['bob'].post(f'{URL}/run', {'skill': '~bobs-own'}))['record']['state'], 'ran')
            self.ok(team['ann'].post(f'{URL}/run', {'skill': '~bobs-own'}), 404)

    def test_the_sandbox_switch_still_gates_a_script(self):
        with self.service() as (base, out):
            team = self.planted_team(base)
            self.scripted(team, 'allowed')   # the admin's Python switch is off
            self.assertEqual(self.run_skill(team['ann'], 409)['code'], 'sandbox')


class ScriptWritingTests(SkillCase):
    def test_a_policy_other_than_off_needs_a_script_and_a_script_must_pass_table_modes_checks(self):
        with self.service() as (base, out):
            team = self.planted_team(base)
            ann = team['ann']
            self.make(ann, 400, policy='allowed')
            self.make(ann, 400, policy='sometimes', script=SCRIPT)
            self.make(ann, 400, script={**SCRIPT, 'code': 'import os\n'}, policy='off')
            self.make(ann, 404, script={**SCRIPT, 'inputs': [{'name': 'x', 'type': 'no_such_type'}]}, policy='off')
            made = self.make(ann, script=SCRIPT, policy='ask')
            self.assertEqual((made['policy'], made['script']['code']), ('ask', CODE))


class ReviewFixTests(SkillCase):
    """The review of the first build (Antigravity, 2026-12-14): each item a test that failed before its fix."""

    def test_the_types_a_script_reads_are_the_types_the_gates_see(self):
        from ontology_poc_generator.object_types import _types_read, element_row
        from ontology_poc_generator.workspace_store import open_workspace
        with self.service() as (base, out):
            team = self.planted_team(base)
            self.make(team['ann'], script=SCRIPT, policy='off')
            conn = open_workspace(out / 'workspace.sqlite')
            try:
                self.assertEqual(_types_read(element_row(conn, 'skill:order-desk-tone'), conn), ['objtype:order'])
            finally:
                conn.close()

    def test_two_runs_at_once_cannot_both_use_one_approval(self):
        import threading
        from tests.test_access import Client
        with self.service() as (base, out):
            team = self.planted_team(base)
            self.publish(team['bob'], self.make(team['ann'], script=SCRIPT, policy='ask'))   # the sandbox is off: a claimed run then fails, which is enough to tell who got the claim
            number = self.ok(team['ann'].post(f'{URL}/run', {'skill': 'order-desk-tone'}))['record']['id']
            self.ok(team['bob'].post(f'{URL}/decide', {'request': number, 'decision': 'approve'}))
            clients = []
            for _ in range(4):
                c = Client(base)
                clients.append(c)
            answers = []

            def go(client):
                answers.append(client.post(f'{URL}/run', {'skill': 'order-desk-tone', 'request': number}))
            for c in clients:   # separate sessions of Ann: log in as her with the password the harness gave
                c.cookie, c.cookie_name = team['ann'].cookie, team['ann'].cookie_name
            threads = [threading.Thread(target=go, args=(c,)) for c in clients]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
            codes = sorted(body.get('code') for _, body in answers)
            self.assertEqual(codes.count('not_approved'), 3, answers)   # exactly one took the approval

    def test_a_personal_skill_may_not_ask_and_is_never_decided_on(self):
        with self.service() as (base, out):
            team = self.planted_team(base)
            self.make(team['ann'], 400, scope='personal', script=SCRIPT, policy='ask')
            self.make(team['ann'], scope='personal', script=SCRIPT, policy='allowed')

    def test_a_personal_skill_and_its_runs_are_its_owners_even_for_an_admin(self):
        with self.service() as (base, out):
            team = self.planted_team(base)
            admin, ann, bob = team['admin'], team['ann'], team['bob']
            self.make(ann, scope='personal', script=SCRIPT, policy='allowed')
            self.ok(ann.post(f'{URL}/run', {'skill': '~order-desk-tone'}), 409)   # the sandbox is off here: the attempt is kept, failed
            mine = self.ok(ann.get(f'{URL}/runs'))['runs']
            self.assertEqual(len(mine), 1)
            number = mine[0]['id']
            for who in (admin, bob):
                self.assertEqual(self.ok(who.get(f'{URL}/runs'))['runs'], [])
                self.ok(who.get(f'{URL}/runs/{number}'), 404)
                self.ok(who.post(f'{URL}/decide', {'request': number, 'decision': 'approve'}), 404)
            self.ok(ann.get(f'{URL}/runs/{number}'))
            self.assertFalse([i for i in self.ok(admin.get('/api/workspace/queue'))['items'] if i['kind'] == 'skill_run'])

    def test_personal_ids_are_not_tracked_and_space_ids_are(self):
        from ontology_poc_generator.workspace_store import tracked
        self.assertTrue(tracked('skill:tone'))
        self.assertFalse(tracked('skill:u7:tone'))

    def test_a_bad_path_in_a_skill_is_a_400_not_a_crash(self):
        with self.service() as (base, out):
            team = self.planted_team(base)
            self.make(team['ann'], 400, files=[{'path': 'SKILL.md', 'text': TONE}, {'path': '../x.md', 'text': 'x'}])

    def test_putting_a_space_skill_forward_needs_the_right_to_edit_profiles(self):
        with self.service() as (base, out):
            team = self.planted_team(base)
            admin = team['admin']
            role = self.ok(admin.post('/api/users/roles', {'name': 'No profiles', 'base': 'builder', 'caps': [c for c in self.ok(admin.get('/api/users/roles'))['caps']['builder'] if c != 'edit_profiles']}))['role']
            self.ok(admin.post('/api/users/update', {'id': self.user_id(admin, 'ann'), 'custom_role': role['id']}))
            self.make(team['ann'], 403)


class StageFourReviewTests(SkillCase):
    """The review of the stage-4 batch (Antigravity, part 4): the right to confirm, and a script shown only to who may see everything it reads."""

    def limited_builder(self, team, name, without):
        admin = team['admin']
        caps = self.ok(admin.get('/api/users/roles'))['caps']['builder']
        role = self.ok(admin.post('/api/users/roles', {'name': name, 'base': 'builder', 'caps': [c for c in caps if c != without]}))['role']
        self.ok(admin.post('/api/users/update', {'id': self.user_id(admin, 'bob'), 'custom_role': role['id']}))

    def test_a_builder_whose_role_withholds_confirm_neither_confirms_a_skill_nor_decides_a_run(self):
        with self.service() as (base, out):
            team = self.planted_team(base)
            ann, bob, vera = team['ann'], team['bob'], team['vera']
            made = self.make(ann, script=SCRIPT, policy='ask')
            self.publish(team['admin'], made)
            number = self.ok(vera.post(f'{URL}/run', {'skill': 'order-desk-tone'}))['record']['id']
            self.limited_builder(team, 'No confirming', 'confirm')
            self.ok(bob.post(f'{URL}/decide', {'request': number, 'decision': 'approve'}), 403)
            second = self.make(ann, **{'files': [{'path': 'SKILL.md', 'text': TONE.replace('order-desk-tone', 'other-one')}]})
            self.ok(bob.post(f'{URL}/confirm', {'id': second['id'], 'version': second['version']}), 403)
            card = next(i for i in self.ok(bob.get('/api/workspace/queue'))['items'] if i['kind'] == 'skill_run')
            self.assertFalse(card['can_confirm'])

    def test_a_script_is_shown_and_run_only_for_who_may_see_everything_it_reads(self):
        with self.service() as (base, out):
            team = self.planted_team(base)
            admin, ann, bob, vera = team['admin'], team['ann'], team['bob'], team['vera']
            self.publish(bob, self.make(ann, script=SCRIPT, policy='ask', use={'people': [], 'roles': ['viewer', 'builder']}))
            self.ok(admin.post('/api/workspace/permissions', {'type': 'order', 'visible_to': [self.user_id(admin, 'ann'), self.user_id(admin, 'bob')]}))   # vera may not see the type
            refused = self.ok(vera.post(f'{URL}/run', {'skill': 'order-desk-tone'}), 409)   # the same refusal as a skill that has no script
            self.assertEqual(refused['code'], 'no_script')
            self.assertNotIn('order', json.dumps(refused))
            self.assertEqual(self.ok(vera.get(f'{URL}/runs'))['runs'], [])
            number = self.ok(ann.post(f'{URL}/run', {'skill': 'order-desk-tone'}))['record']['id']
            self.ok(vera.get(f'{URL}/runs/{number}'), 404)
            self.assertEqual([r for r in self.ok(vera.get(f'{URL}/runs'))['runs']], [])
            self.ok(vera.post(f'{URL}/decide', {'request': number, 'decision': 'approve'}), 403)
            self.ok(admin.post('/api/workspace/permissions', {'type': 'order', 'visible_to': [self.user_id(admin, 'ann')]}))   # now bob may not see it either
            shown = self.ok(bob.get(f'{URL}/order-desk-tone'))
            self.assertNotIn('script', shown)
            self.assertFalse([i for i in self.ok(bob.get('/api/workspace/queue'))['items'] if i['kind'] == 'skill_run'])   # a request for what he may not see is not his to read or decide
            self.ok(bob.post(f'{URL}/decide', {'request': number, 'decision': 'approve'}), 404)
            self.assertEqual(self.ok(bob.get(f'{URL}/runs'))['runs'], [])   # as if the type were not there: no run, not its reason either
            self.ok(bob.get(f'{URL}/runs/{number}'), 404)
            mine = self.ok(ann.get(f'{URL}/runs/{number}'))   # the one who asked still reads their own
            self.assertEqual(mine['id'], number)
            self.ok(admin.post('/api/workspace/permissions', {'type': 'order', 'visible_to': [self.user_id(admin, 'bob')]}))   # ann loses sight of it later
            later = self.ok(ann.get(f'{URL}/runs/{number}'))
            self.assertNotIn('script', later)
            self.assertEqual(later['inputs'], [])
            self.assertNotIn('output', later)

    def test_a_merged_profile_keeps_the_library_skill_and_cuts_the_imported_one_to_the_question(self):
        from tests.test_convention_sections import BIG
        from tests.test_skill_import import SkillCase as ImportCase, folder
        model = PlanModel(TWO_STEPS)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            self.shared(team)
            made = self.attached(team, 'sales_desk')
            edited = ImportCase.import_skill(self, team['bob'], made, files=folder({'desk-rules/SKILL.md': BIG}))
            self.confirm(team['ann'], edited)
            status, body = self.ask_through(team['vera'], 'sales_desk')
            self.assertEqual((status, body['status']), (200, 'answered'), body)
            prompt = model.prompts[-1]
            self.assertIn('Name the customer first.', prompt)   # the library skill's block
            self.assertIn('Skill: order-desk-tone', prompt)
            self.assertIn('Motor products are sold in pairs', prompt)   # the relevant section of the imported one
            self.assertNotIn('Shipping fees are never refunded', prompt)
            self.assertEqual(body['profile']['cited'][0]['skill'], 'desk-rules')


class ReviewTwoTests(SkillCase):
    def test_may_use_is_read_from_the_confirmed_content_not_the_draft(self):
        with self.service() as (base, out):
            team = self.planted_team(base)
            ann, bob = team['ann'], team['bob']
            published = self.publish(bob, self.make(ann))
            self.edit(ann, published, use={'people': [self.user_id(team['admin'], 'ann')], 'roles': []})   # a draft that leaves Bob out: not yet in force
            self.assertIs(self.ok(bob.get(f'{URL}/order-desk-tone'))['may_use'], True)

    def test_a_token_is_refused_on_update_and_run_of_a_published_allowed_skill_by_its_owner(self):
        with self.service() as (base, out):
            team = self.planted_team(base)
            admin, ann, bob = team['admin'], team['ann'], team['bob']
            published = self.publish(bob, self.make(ann, script=SCRIPT, policy='allowed'))   # nothing but the token rule can refuse Ann here
            made = self.ok(admin.post('/api/users/tokens', {'user_id': self.user_id(admin, 'ann'), 'label': 'agent', 'scope': 'all'}))
            token = {'headers': {'Authorization': f'Bearer {made["token"]}'}, 'origin': None}
            self.assertEqual(self.ok(ann.post(f'{URL}/update', {'id': 'order-desk-tone', 'version': published['version'], 'files': [{'path': 'SKILL.md', 'text': TONE_V2}]}))['id'], 'order-desk-tone')   # as a person she may
            current = self.ok(ann.get(f'{URL}/order-desk-tone'))
            for path, body in ((f'{URL}/update', {'id': 'order-desk-tone', 'version': current['version'], 'files': [{'path': 'SKILL.md', 'text': TONE_V2}]}),
                               (f'{URL}/run', {'skill': 'order-desk-tone'})):
                status, answer = ann.post(path, body, **token)
                self.assertEqual((status, answer.get('needs_person')), (403, True), path)


class RoundThreeTests(SkillCase):
    def test_the_prompt_version_names_a_library_block_only_when_the_asker_gets_one(self):
        model = PlanModel(TWO_STEPS)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            ann, bob = team['ann'], team['bob']
            self.publish(bob, self.make(ann, use={'people': [self.user_id(team['admin'], 'ann')], 'roles': []}))
            self.attached(team, 'sales_desk')
            self.edit(ann, self.ok(ann.get(f'{URL}/order-desk-tone')), files=[{'path': 'SKILL.md', 'text': TONE_V2}])   # an edit waits: still the confirmed text
            # a skill that is gone from the library leaves the profile holding a name that gives no block
            with sqlite3.connect(out / 'workspace.sqlite') as conn:
                conn.execute("DELETE FROM confirmation WHERE element_id = 'skill:order-desk-tone'")
            self.ok(team['vera'].post('/api/workspace/ask', {'question': '?', 'profile': 'sales_desk'}))
            lines = [json.loads(line) for line in (out / 'model_calls.jsonl').read_text(encoding='utf-8').splitlines()]
            self.assertNotIn('library_skill', lines[-1]['prompt_version'])
            self.assertNotIn('Name the customer first.', model.prompts[-1])

    def test_a_profile_view_leaves_out_library_skills_the_reader_may_not_see(self):
        with self.service() as (base, out):
            team = self.planted_team(base)
            self.shared(team)
            self.attached(team, 'sales_desk')
            self.assertEqual([s['name'] for s in self.ok(team['ann'].get('/api/workspace/profiles/sales_desk'))['library_skills']], ['order-desk-tone'])
            with sqlite3.connect(out / 'workspace.sqlite') as conn:
                conn.execute("DELETE FROM confirmation WHERE element_id = 'skill:order-desk-tone'")
            self.assertNotIn('library_skills', self.ok(team['vera'].get('/api/workspace/profiles/sales_desk')))   # a reader who is given nothing of it is told nothing

    def test_a_skill_cannot_be_named_runs(self):
        with self.service() as (base, out):
            team = self.planted_team(base)
            self.make(team['ann'], 400, files=[{'path': 'SKILL.md', 'text': TONE.replace('order-desk-tone', 'runs')}])
            self.make(team['ann'], 400, scope='personal', files=[{'path': 'SKILL.md', 'text': TONE.replace('order-desk-tone', 'runs')}])

    def test_the_queue_sends_no_item_kind_the_page_does_not_handle(self):
        with self.service() as (base, out):
            team = self.planted_team(base)
            self.publish(team['bob'], self.make(team['ann'], script=SCRIPT, policy='ask'))
            self.ok(team['ann'].post(f'{URL}/run', {'skill': 'order-desk-tone'}))
            kinds = {i['kind'] for i in self.ok(team['bob'].get('/api/workspace/queue'))['items']}
            self.assertIn('skill_run', kinds)
            self.assertNotIn('skill', kinds)


class RoundFourTests(SkillCase):
    def test_a_skill_the_asker_may_not_use_does_not_reach_their_prompt_through_a_shared_profile(self):
        model = PlanModel(TWO_STEPS, TWO_STEPS)
        with self.service(gateway=model) as (base, out):
            team = self.planted_team(base)
            ann, bob, vera = team['ann'], team['bob'], team['vera']
            self.publish(bob, self.make(ann, use={'people': [self.user_id(team['admin'], 'ann')], 'roles': []}))
            self.attached(team, 'sales_desk')
            self.assertIn('Name the customer first.', self.prompt_of(team, model, 'sales_desk', 'ann'))
            prompt = self.prompt_of(team, model, 'sales_desk', 'vera')   # Vera is on no use list
            self.assertNotIn('Name the customer first.', prompt)
            self.assertNotIn('order-desk-tone', prompt)
            lines = [json.loads(line) for line in (out / 'model_calls.jsonl').read_text(encoding='utf-8').splitlines()]
            self.assertNotIn('library_skill', lines[-1]['prompt_version'])

    def test_a_skill_whose_script_reads_what_the_reader_may_not_see_reads_as_one_without_a_script(self):
        with self.service() as (base, out):
            team = self.planted_team(base)
            admin, ann, bob = team['admin'], team['ann'], team['bob']
            self.publish(bob, self.make(ann, script=SCRIPT, policy='allowed'))
            self.ok(admin.post('/api/workspace/permissions', {'type': 'order', 'visible_to': [self.user_id(admin, 'ann')]}))
            for who in (bob, team['vera']):
                shown = self.ok(who.get(f'{URL}/order-desk-tone'))
                self.assertIs(shown['has_script'], False)
                self.assertEqual(shown['policy'], 'off')
                self.assertNotIn('script', shown)
                self.assertIs(shown['published']['has_script'], False)
                self.assertEqual(shown['published']['policy'], 'off')
            self.assertIs(self.ok(ann.get(f'{URL}/order-desk-tone'))['has_script'], True)


class RoundFiveTests(SkillCase):
    """A script that reads what an editor may not see is, to that editor, no script: the same answers as a skill that has none."""

    def hidden_world(self, base):
        team = self.planted_team(base)
        admin, ann, bob = team['admin'], team['ann'], team['bob']
        self.publish(bob, self.make(ann, script=SCRIPT, policy='allowed'))
        self.ok(admin.post('/api/workspace/permissions', {'type': 'order', 'visible_to': [self.user_id(admin, 'ann')]}))   # Bob may not see the type the script reads
        return team

    def bare_world(self, base):
        team = self.planted_team(base)
        self.publish(team['bob'], self.make(team['ann']))   # the twin: the same skill with no script
        return team

    def test_an_editor_who_may_not_see_the_script_gets_the_answers_a_skill_without_one_gives(self):
        answers = []
        for build in (self.hidden_world, self.bare_world):
            with self.service() as (base, out):
                team = build(base)
                bob = team['bob']
                shown = self.ok(bob.get(f'{URL}/order-desk-tone'))
                tries = []
                for change in ({'policy': 'allowed'}, {'policy': 'ask'}, {'script': None}, {'policy': 'off'}):
                    status, body = bob.post(f'{URL}/update', {'id': 'order-desk-tone', 'version': shown['version'], **change})
                    tries.append((status, body.get('code'), body.get('error') if status != 200 else None))
                    if status == 200:
                        shown = self.ok(bob.get(f'{URL}/order-desk-tone'))
                status, body = bob.post(f'{URL}/run', {'skill': 'order-desk-tone'})
                tries.append((status, body.get('code'), body.get('error')))
                answers.append(tries)
                if build == self.hidden_world:   # nothing Bob did touched the script or its policy
                    ann = team['ann']
                    mine = self.ok(ann.get(f'{URL}/order-desk-tone'))
                    self.assertEqual((mine['state'], mine['policy'], 'script' in mine), ('confirmed', 'allowed', True), mine)
                    self.assertEqual(mine['script']['code'], CODE)
        self.assertEqual(answers[0], answers[1])
        self.assertEqual([t[0] for t in answers[0]], [400, 400, 200, 200, 409])
        self.assertEqual(answers[0][0][1], 'no_script')


class RoundSixTests(SkillCase):
    """A viewer reads the confirmed version only: its state, version and proposer too, never those of a draft waiting after it."""

    def test_a_viewer_sees_nothing_of_a_draft_edit(self):
        seen = []
        for draft in (True, False):
            with self.service() as (base, out):
                team = self.planted_team(base)
                ann, bob, vera = team['ann'], team['bob'], team['vera']
                first = self.publish(bob, self.make(ann))
                if draft:
                    self.edit(ann, first, files=[{'path': 'SKILL.md', 'text': TONE_V2}])
                shown = self.ok(vera.get(f'{URL}/order-desk-tone'))
                every = self.ok(vera.get(URL))
                listed = [s for s in (every['skills'] if isinstance(every, dict) else every) if s['id'] == 'order-desk-tone']
                seen.append(({k: shown[k] for k in ('state', 'version', 'proposed_by', 'description')}, [(s['state'], s['version'], s['proposed_by']) for s in listed]))
        self.assertEqual(seen[0], seen[1])
        self.assertEqual(seen[0][0]['state'], 'confirmed')


class RoundSevenTests(SkillCase):
    """A token reads what is confirmed only: no skill of a profile draft. (An admin is never given a token, so the admin branch of _seen_record has no token test.)"""

    def token_of(self, admin, name):
        made = self.ok(admin.post('/api/users/tokens', {'user_id': self.user_id(admin, name), 'label': 'agent', 'scope': 'all'}))
        return {'headers': {'Authorization': f'Bearer {made["token"]}'}, 'origin': None}

    def test_a_builder_token_lists_no_skill_of_a_profile_draft(self):
        from tests.test_skill_import import GOOD, SkillCase as ImportCase, folder
        with self.service() as (base, out):
            team = self.planted_team(base)
            made = self.confirmed(team)
            ImportCase.import_skill(self, team['bob'], made, files=folder(GOOD))   # waits: not confirmed
            self.assertEqual(len(self.ok(team['ann'].get(URL))['profile_local']), 1)   # a builder at the page sees the draft
            self.assertEqual(self.ok(team['ann'].get(URL, **self.token_of(team['admin'], 'ann')))['profile_local'], [])
