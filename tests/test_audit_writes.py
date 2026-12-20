"""Every write leaves a line in the workspace log naming who did it (V6). Each POST a service in this process answers is recorded on the service's side
(Recorder): its path and status, the person or token it was admitted as, the log lines its own thread appended, and whether the workspace changed under
it. The calls come from the D-2 world (tests/test_every_route_twice.build_state) with the writes it does not make and a token's writes, and from the
module tests ELSEWHERE names, which drive the writes that need a fixture of their own (a fake drafter, a lab template, a dbt manifest, an outside server
or database). Each POST that writes (POST_CLASSES' WRITES, its previews and trials set aside) and changed the workspace must add at least one line with
the actor's account id, and with a token also the token's id and the caller's address; every write pattern must be reached by such a call. NOT_LOGGED
names the routes that write and leave no line, KEEPS_NOTHING the ones that change nothing, each with its reason."""
import functools
import json
import os
import re
import sqlite3
import threading
import unittest
from http.server import BaseHTTPRequestHandler
from unittest import mock

from ontology_poc_generator import accounts, log_chain
from tests import test_every_route_twice as d2

# a POST path that matches a WRITES pattern but only reads, previews or tries (POST_CLASSES: DRAFT, RUN_TWICE); the two drafters keep what they draft
READS = re.compile(r'(?!/api/workspace/(rule-items|case-sets)/draft$).*/(preview|reach|key-check|suggest|meanings-draft|trial|shape|expression|draw|summary|columns|review|format-guess|check|debug|explain|parse|draft|state|label|clear-cache)$')
NOT_LOGGED = {   # POST pattern -> why a write there leaves no log line
    '/api/workspace/notices/read': "one's own notices marked read: nothing of the team's changes (access.NO_CAP)",
}
KEEPS_NOTHING = {   # POST pattern -> why it is a write route that changes nothing in the workspace (checked: no call there changed it)
    '/api/ontology/library/import': 'reads a reference ontology file and answers with its definition; nothing is kept',
}
ELSEWHERE = (   # module tests that drive the writes the D-2 world does not, through the real service
    'tests.test_rule_drafter.LevelsAndRedraftTests.test_identical_drafts_from_two_runs_earn_no_level',   # rule-items/draft
    'tests.test_case_drafter.CitationTests.test_a_clause_that_names_its_terms_in_words_supports_the_case',   # case-sets/draft
    'tests.test_question_queue.VersionOneTests.test_a_ruling_records_who_when_the_option_and_why_and_reads_back',   # questions-queue/rule
    'tests.test_question_queue.VersionOneTests.test_a_builder_names_another_owner',
    'tests.test_question_queue.VersionOneTests.test_version_one_raises_its_conflicts_and_the_case_checks',   # case-check/run
    'tests.test_case_template.ExportTests.test_a_number_format_does_not_hide_or_replace_a_value',   # case-templates, /update, /confirm
    'tests.test_assistant_history.AssistantHistoryTests.test_a_turn_is_the_persons_own_with_a_compact_card_and_can_be_marked_and_deleted',
    'tests.test_model_written_travels.DraftedCasesTravelTests.test_owning_the_words_takes_the_uploader_s_request_and_another_person_s_confirmation',
    'tests.test_ai_property.AiPropertyTests.test_3_a_prompt_change_sends_it_back_and_so_does_a_model_change',
    'tests.test_ai_property.ReviewFollowUpTests.test_a_recompute_asks_only_rows_with_no_value_and_failed_ones_again_once_on_request',
    'tests.test_dbt_import.DbtImportTests.test_a_new_relations_check_runs_as_often_as_the_forms_own_and_no_more',
    'tests.test_model_choice.ModelChoiceTests.test_an_admin_chooses_a_model_for_one_place_and_the_next_call_there_uses_it',   # model/choose
    'tests.test_model_cap_server.SettingsRoute.test_an_admin_sets_the_cap_the_switch_and_the_share_and_each_change_is_one_chained_line_with_before_and_after',   # model/limits
    'tests.test_agent_action_requests.LimitTests.test_at_most_n_requests_of_one_token_wait_and_n_is_a_setting',
    'tests.test_agent_action_requests.RouteTests.test_a_request_through_api_v1_is_kept_like_the_workspace_route',   # /api/v1/actions/request
    'tests.test_outside_mcp.ReadOnlyTests.test_a_tool_that_lost_its_read_only_mark_is_refused_at_call_time_for_a_person_and_a_token',
    'tests.test_writeback.LimitTests.test_three_tries_then_failed_and_a_manual_resend_sends_again_and_is_recorded',
    'tests.test_notice_templates.DeliveryTests.test_a_test_send_goes_to_the_person_themself_only',   # actions/notify/test
    'tests.test_notice_templates.DeliveryTests.test_a_resend_from_the_log_delivers_again_for_a_person_who_may_edit_the_action_and_never_for_a_token_or_a_viewer',   # actions/notify/resend
    'tests.test_sources.SourceServerTests.test_a_source_with_a_dataset_cannot_be_deleted_until_the_dataset_is_gone_and_its_schedules_go_with_it',
    'tests.test_sources.SourceServerTests.test_the_password_is_in_no_page_error_log_or_file',   # a pull that fails
    'tests.test_ontology_library.OntologyLibraryTests.test_import_preserves_namespaces_types_units_enums_and_unknown_cardinality',
    'tests.test_action_batch.BatchTests.test_an_undo_batch_reverses_every_child_under_one_approval_and_a_delete_batch_comes_back',   # actions/batch, /decide, /undo
    'tests.test_action_batch.BatchTests.test_a_child_is_decided_and_withdrawn_only_through_its_batch_and_withdraw_and_expiry_act_on_the_whole_batch',   # /withdraw
    'tests.test_agent_batch_requests.TokenBatchTests.test_a_token_requests_an_edit_batch_that_waits_as_one_request_and_its_owner_cannot_approve_it',   # a token's batch
    'tests.test_skill_library.AskWithoutSandboxTests.test_an_ask_request_waits_and_is_decided_whether_or_not_the_sandbox_is_here',   # skills/run (a request that waits), skills/decide: no sandbox needed
    'tests.test_agent_batch_requests.TokenBatchTests.test_a_tokens_replay_is_kept_as_a_line_of_its_own',   # a token's replay: its agent_request line and its log line
)


def write_patterns() -> list[str]:
    return [p for p, why in d2.POST_CLASSES.items() if d2.WRITES in why]


def pattern_of(path: str) -> str | None:
    return next((p for p in write_patterns() if re.fullmatch(p, path)), None)


class Recorder:
    """While open: every POST a service in this process answers, as (path, status, the user it was admitted as or None, [(user_id, token_id, ip)] of the
    log lines its own thread appended to that service's workspace, whether the workspace changed under it, the test that made it). Whether it changed is
    PRAGMA data_version on a connection of the recorder's own, read before and after the request."""

    def __init__(self):
        self.calls, self.test, self._local, self._watch, self._lock = [], '', threading.local(), {}, threading.Lock()

    def _version(self, db: str) -> int | None:
        """The workspace's data_version as this recorder's connection reads it; None while there is no workspace file yet."""
        with self._lock:
            if db not in self._watch:
                if not os.path.exists(db):
                    return None
                self._watch[db] = sqlite3.connect(f'file:{db}?mode=ro', uri=True, check_same_thread=False)
            return self._watch[db].execute('PRAGMA data_version').fetchone()[0]

    def __enter__(self):
        recorder, real_append, real_handle, real_send, real_run = self, log_chain.append, BaseHTTPRequestHandler.handle_one_request, BaseHTTPRequestHandler.send_response, unittest.TestCase.run

        def append(conn, *args, **kwargs):
            rowid = real_append(conn, *args, **kwargs)
            if getattr(recorder._local, 'lines', None) is not None:
                recorder._local.lines.append((conn.execute('PRAGMA database_list').fetchone()[2], rowid))
            return rowid

        def send_response(handler, code, message=None):
            handler._recorded_status = code
            return real_send(handler, code, message)

        def handle_one_request(handler):
            sender = getattr(handler.server, 'writeback', None)
            db = getattr(sender, 'path', None)
            before = recorder._version(db) if db else None
            recorder._local.lines = []
            try:
                real_handle(handler)
            finally:
                lines, recorder._local.lines = recorder._local.lines, None
            if getattr(handler, 'command', None) != 'POST' or db is None:
                return
            changed = recorder._version(db) != before
            with recorder._lock:
                rows = [] if db not in recorder._watch else [row for at, rowid in lines if at == db for row in recorder._watch[db].execute('SELECT user_id, token_id, ip FROM log WHERE rowid = ?', (rowid,))]
            recorder.calls.append((handler.path.split('?')[0], getattr(handler, '_recorded_status', None), getattr(handler, 'user', None), rows, changed, recorder.test))

        def run(test, result=None):
            recorder.test = test.id()
            return real_run(test, result)
        self._patches = [mock.patch.object(log_chain, 'append', append), mock.patch.object(BaseHTTPRequestHandler, 'send_response', send_response),
                         mock.patch.object(BaseHTTPRequestHandler, 'handle_one_request', handle_one_request), mock.patch.object(unittest.TestCase, 'run', run)]
        for patch in self._patches:
            patch.start()
        return self

    def __exit__(self, *exc):
        for patch in reversed(self._patches):
            patch.stop()
        for conn in self._watch.values():
            conn.close()


@functools.lru_cache(maxsize=None)
def recorded() -> tuple[list, unittest.TestResult]:
    """Every POST of the D-2 world, its extra and token writes, and the ELSEWHERE tests (with their result), as Recorder keeps them."""
    with Recorder() as recorder:
        recorder.test = 'd2 world'
        harness = d2._Harness('build')
        with mock.patch.object(accounts, 'SCRYPT_N', 2 ** 10):
            with harness.service(gateway=d2.RecordingModel(), trusted_proxies=['127.0.0.1']) as (base, out):
                team = harness.people(base, 'ann', 'bob', 'vera', 'lena', roles={'vera': 'viewer'})
                ids = {u['username']: u['id'] for u in team['admin'].get('/api/users')[1]['users']}
                d2.build_state(team, 'base')
                extra_writes(team, ids)
                for name, payload in TOKEN_WRITES:
                    made = team['ann'].post('/api/auth/tokens', {'label': 'sweep', 'scope': 'all'})[1]
                    d2.raw_call(base, name, payload, {'Content-Type': 'application/json', 'Authorization': f'Bearer {made["token"]}', 'X-Forwarded-For': '198.51.100.7'})
        result = unittest.TestResult()
        unittest.defaultTestLoader.loadTestsFromNames(ELSEWHERE).run(result)
        return recorder.calls, result


TOKEN_WRITES = [('/api/workspace/type-groups', {'name': 'Swept', 'types': ['order']})]


def extra_writes(team, ids):
    """The writes build_state does not make, each once, as the person who may."""
    must, admin, ann, bob, vera = d2.must, team['admin'], team['ann'], team['bob'], team['vera']
    item = must(admin.get('/api/workspace/memory/1'), 'memory item')   # a memory item edited by an admin, whom no row rule limits (it goes back to a candidate), and a person's own switch (memory_items)
    must(admin.post('/api/workspace/memory/edit', {'id': 1, 'version': item['version'], 'text': 'Orders are counted once per order number and day.'}), 'memory edit')
    must(admin.post('/api/workspace/memory/switch', {'on': False}), 'memory switch')
    thread = next(t for t in must(vera.get('/api/workspace/ask/threads'), 'threads')['threads'] if t['mine'])['id']   # her own thread: another person's (ann's, for memory) may be the latest
    asked = must(admin.get(f'/api/workspace/ask/threads/{thread}'), 'thread')['turns'][0]['question_id']   # a scheduled question of an admin's: made, changed, paused, resumed, left and deleted (ask_schedules)
    made = must(admin.post('/api/workspace/ask-schedules', {'kind': 'question', 'target': asked, 'cadence': 'hourly', 'minute': 0, 'tz': 'UTC'}), 'ask schedule')
    must(admin.post('/api/workspace/ask-schedules/update', {'id': made['id'], 'version': made['version'], 'cadence': 'daily', 'time': '07:00'}), 'ask schedule update')
    must(admin.post('/api/workspace/ask-schedules/pause', {'id': made['id']}), 'ask schedule pause')
    must(admin.post('/api/workspace/ask-schedules/resume', {'id': made['id']}), 'ask schedule resume')
    must(admin.post('/api/workspace/ask-schedules/subscribe', {'id': made['id'], 'on': False}), 'ask schedule subscribe')
    must(admin.post('/api/workspace/ask-schedules/delete', {'id': made['id']}), 'ask schedule delete')
    sections = [{'heading': 'Orders', 'query': 'SELECT count(o) FROM (o:Order)'}]   # a report template: made, changed and deleted
    report = must(admin.post('/api/workspace/report-templates', {'name': 'Audit report', 'sections': sections}), 'report template')
    must(admin.post('/api/workspace/report-templates/update', {'id': report['id'], 'version': report['version'], 'name': 'Audit report 2'}), 'report template update')
    must(admin.post('/api/workspace/report-templates/delete', {'id': report['id']}), 'report template delete')
    must(vera.post('/api/workspace/ask/threads/delete', {'id': thread}), 'delete thread')
    notices = must(vera.get('/api/workspace/notices'), 'notices')['notices']
    must(vera.post('/api/workspace/notices/read', {'ids': [notices[0]['id']]}), 'notice read')
    watch = must(ann.get('/api/workspace/watches'), 'watches')['watches'][0]['id']
    must(vera.post('/api/workspace/watches/subscribe', {'id': watch, 'on': True}), 'subscribe')
    for name, op in (('Sent back orders', 'New'), ('Queued orders', 'Cancelled')):
        must(ann.post('/api/workspace/types/views', {'name': name, 'type': 'order', 'filters': [{'column': 'status_code', 'op': 'is_not', 'label': op}]}), name)
    views = {v['name']: v for v in must(admin.get('/api/workspace/types/order/views'), 'views')['views']}
    must(bob.post('/api/workspace/queue/send-back', {'element': 'objview:Sent back orders', 'version': views['Sent back orders']['version'], 'reason': 'twice'}), 'send back')
    queued = views['Queued orders']
    must(admin.post('/api/workspace/queue/confirm', {'element': 'objview:Queued orders', 'version': queued['version'], 'seen': queued['seen']}), 'queue confirm')
    board = must(ann.get('/api/workspace/dashboards'), 'boards')['dashboards'][0]['id']
    must(admin.post('/api/workspace/checked', {'board': board, 'component': 'all_count', 'note': 'weekly report'}), 'checked')
    must(admin.post('/api/workspace/needed', {'question': d2.QUESTION, 'expect': {'kind': 'number', 'value': 30}}), 'needed')
    listed = must(ann.get('/api/workspace/editors?kind=type&id=order'), 'edit list')
    must(ann.post('/api/workspace/editors', {'kind': 'type', 'id': 'order', 'people': [ids['bob']], 'version': listed['version']}), 'editors')
    must(admin.post('/api/workspace/column-access', {'type': 'customer', 'column': 'city', 'visible_to': [ids['ann']]}), 'column access')
    must(admin.post('/api/workspace/permissions', {'type': 'order_term', 'visible_to': [ids['ann'], ids['bob']]}), 'permissions')
    must(admin.post('/api/users', {'username': 'carl', 'display_name': 'Carl', 'role': 'viewer', 'password': 'first password 1'}), 'user')
    must(admin.post('/api/users/update', {'id': ids['lena'], 'role': 'viewer'}), 'role')
    must(admin.post('/api/users/disable', {'id': ids['lena'], 'disabled': True}), 'disable')
    must(admin.post('/api/users/reset-password', {'id': ids['lena'], 'password': 'a new password 7'}), 'reset')
    made = must(admin.post('/api/users/tokens', {'user_id': ids['ann'], 'label': 'desk'}), 'admin token')
    must(admin.post('/api/users/tokens/revoke', {'id': made['id']}), 'revoke')
    must(admin.post('/api/users/roles', {'name': 'Reader', 'base': 'viewer', 'caps': []}), 'custom role')
    shown = must(admin.get('/api/workspace/pipelines/customer_copy'), 'pipeline')
    must(admin.post('/api/workspace/pipelines/confirm', {'id': 'customer_copy', 'version': shown['version'], 'seen': {'inputs': shown['inputs_now']}}), 'confirm pipeline')
    must(admin.post('/api/workspace/schedules', {'name': 'Nightly copy', 'kind': 'pipeline', 'target': 'customer_copy', 'cadence': 'daily', 'time': '02:00', 'tz': 'UTC'}), 'schedule')
    for _ in range(2):   # a table file staged (its line), and the next one discarded by the page (its own line)
        status, said = d2.raw(ann, 'POST', '/api/workspace/datasets/stage', d2.NOTES, headers={'Content-Type': 'application/octet-stream', 'X-Filename': 'notes-staged.csv'})
        assert status == 200, said
    must(ann.post('/api/workspace/datasets/stage/discard', {'staged': [json.loads(said)['staged']]}), 'discard staged')


class EveryWriteLogsTests(unittest.TestCase):
    def test_the_tests_driving_the_other_writes_pass(self):
        _, result = recorded()
        self.assertEqual([(test.id(), why[-800:]) for test, why in result.failures + result.errors], [])
        self.assertEqual(result.testsRun, len(ELSEWHERE))

    def test_every_write_route_adds_a_line_with_its_actor(self):
        calls, _ = recorded()
        unlogged, reached = {}, set()
        for path, status, user, lines, changed, test in calls:
            pattern = pattern_of(path)
            if pattern is None or READS.fullmatch(path) or status != 200 or not changed:
                continue
            own = [line for line in lines if user is not None and line[0] == user['id']]
            if user is not None and user.get('token_id') is not None:
                own = [line for line in own if line[1] == user['token_id'] and line[2]]
            if own:
                reached.add(pattern)
            else:
                unlogged.setdefault(pattern, []).append((path, test))
        self.assertEqual({p: c for p, c in unlogged.items() if p not in NOT_LOGGED}, {})
        self.assertEqual(sorted(set(write_patterns()) - reached - set(NOT_LOGGED) - set(KEEPS_NOTHING)), [])
        self.assertLessEqual(len(NOT_LOGGED) + len(KEEPS_NOTHING), 3)

    def test_a_route_said_to_keep_nothing_changes_nothing(self):
        calls, _ = recorded()
        for pattern in KEEPS_NOTHING:
            made = [(status, changed) for path, status, _, _, changed, _ in calls if re.fullmatch(pattern, path)]
            self.assertIn(200, [status for status, _ in made], pattern)
            self.assertEqual([c for _, c in made if c], [], pattern)

    def test_a_tokens_write_keeps_its_id_and_address(self):
        calls, _ = recorded()
        mine = [(user, lines) for path, status, user, lines, _, test in calls if test == 'd2 world' and path == '/api/workspace/type-groups' and status == 200 and user.get('token_id')]
        self.assertTrue(mine)
        self.assertTrue(all(any(line[0] == user['id'] and line[1] == user['token_id'] and line[2] == '198.51.100.7' for line in lines) for user, lines in mine))


if __name__ == '__main__':
    unittest.main()
