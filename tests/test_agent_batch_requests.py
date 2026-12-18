"""What a token may run over an object set (card actions-on-sets 2.6): a token of scope all may request a batch of an edit action, of at most MAX_TOKEN_BATCH
objects, inside its profile's scope; the batch is one of the token's waiting requests, kept in the log of agent requests like every other call. Refused, each
with its own code: a read token (token_scope), a delete batch (batch_kind), more objects than a token's cap (too_many), an undo of a batch (batch_undo). Never:
approving it, by the token or by its owner (D17)."""
import inspect
import os
import unittest
from unittest import mock

from ontology_poc_generator import action_batches
from tests.test_action_batch import BATCH, NORTH, BatchCase, one
from tests.test_agent_action_requests import bearer
from tests.test_row_rule_leaks_undo import DROP, EN, SET_AMOUNT


def load_tests(loader, standard, pattern):
    return unittest.TestSuite(cls(name) for cls in (TokenBatchTests, OlderLogTests, DatasetRightsTests) for name in vars(cls) if name.startswith('test_'))


class TokenBatchTests(BatchCase):
    def tokens(self, team):
        return {scope: team['ann'].post('/api/auth/tokens', {'label': f'ann {scope}', 'scope': scope})[1]['token'] for scope in ('all', 'read')}

    def agent_batch(self, team, token, object_set=NORTH, action=SET_AMOUNT, path=BATCH, **more):
        payload = {'action': action['name'], 'object_set': object_set, 'params': {'amount': '500'} if action is SET_AMOUNT else {}, 'reason': 'agent', 'mode': 'all', **more}
        return team['agent'].post(path, payload, **bearer(token))

    def lines(self, out):
        return self.rows(out, 'SELECT outcome, code, batch_id FROM agent_request ORDER BY id')

    def test_a_token_requests_an_edit_batch_that_waits_as_one_request_and_its_owner_cannot_approve_it(self):
        with self.service() as (base, out):
            team = self.ready(base)
            team['agent'] = team['ann'].__class__(base)
            tokens = self.tokens(team)
            status, made = self.agent_batch(team, tokens['all'])
            self.assertEqual((status, made['state'], made['count'], made.get('agent')), (200, 'pending', 3, True), made)
            self.assertEqual(self.lines(out), [('waiting', None, made['id'])])
            status, body = team['ann'].post(BATCH + '/decide', {'id': made['id'], 'decision': 'approve'}, **EN)
            self.assertEqual(status, 403, body)
            self.assertEqual(team['agent'].post(BATCH + '/decide', {'id': made['id'], 'decision': 'approve'}, **bearer(tokens['all']))[0], 403)
            # the batch is one of the token's waiting requests: with a limit of one, a single request waits no more
            self.assertEqual(team['admin'].post('/api/settings', {'agent_requests_waiting': 1})[0], 200)
            status, body = team['agent'].post('/api/workspace/agent-requests', {'action': SET_AMOUNT['name'], 'key': {'order_id': 'O3'}, 'params': {'amount': '1'}}, **bearer(tokens['all']))
            self.assertEqual((status, body.get('code')), (429, 'rate_limit'), body)
            status, body = self.agent_batch(team, tokens['all'], one('O5'))
            self.assertEqual((status, body.get('code')), (429, 'rate_limit'), body)
            status, decided = team['admin'].post(BATCH + '/decide', {'id': made['id'], 'decision': 'approve'}, **EN)
            self.assertEqual((status, decided['state']), (200, 'approved'), decided)

    def test_a_read_token_a_delete_batch_an_undo_and_more_than_a_tokens_cap_are_each_refused_with_their_code(self):
        with self.service() as (base, out), mock.patch.object(action_batches, 'MAX_TOKEN_BATCH', 2):
            team = self.ready(base)
            team['agent'] = team['ann'].__class__(base)
            tokens = self.tokens(team)
            said = {'read': self.agent_batch(team, tokens['read']), 'delete': self.agent_batch(team, tokens['all'], action=DROP),
                    'too many': self.agent_batch(team, tokens['all']), 'undo': team['agent'].post(BATCH + '/undo', {'id': 1}, **bearer(tokens['all']))}
            codes = {what: (status, body.get('code')) for what, (status, body) in said.items()}
            self.assertEqual(codes, {'read': (403, 'token_scope'), 'delete': (403, 'batch_kind'), 'too many': (413, 'too_many'), 'undo': (403, 'batch_undo')})
            self.assertEqual([(o, c) for o, c, _ in self.lines(out)], [('refused', 'token_scope'), ('refused', 'batch_kind'), ('refused', 'too_many'), ('refused', 'batch_undo')])
            self.assertEqual(self.rows(out, 'SELECT COUNT(*) FROM action_batch')[0][0], 0)

    def test_a_tokens_replay_is_kept_as_a_line_of_its_own(self):
        with self.service() as (base, out):
            team = self.ready(base)
            team['agent'] = team['ann'].__class__(base)
            tokens = self.tokens(team)
            status, made = self.agent_batch(team, tokens['all'], idempotency_key='again')
            self.assertEqual(status, 200, made)
            status, again = self.agent_batch(team, tokens['all'], idempotency_key='again')
            self.assertEqual((status, again['id'], again.get('replayed')), (200, made['id'], True), again)
            self.assertEqual(self.lines(out), [('waiting', None, made['id']), ('replayed', None, made['id'])])
            self.assertEqual(self.rows(out, "SELECT COUNT(*) FROM log WHERE change = 'action_batch_replayed' AND token_id IS NOT NULL")[0][0], 1)

    def test_refused_token_batches_count_against_the_tokens_rate(self):
        with mock.patch.dict(os.environ, {'ONTOPOC_API_RATE': '0.001', 'ONTOPOC_API_BURST': '2'}), self.service() as (base, out):
            team = self.ready(base)
            team['agent'] = team['ann'].__class__(base)
            tokens = self.tokens(team)
            said = [self.agent_batch(team, tokens['all'], action=DROP) for _ in range(3)]
            self.assertEqual([(status, body.get('code')) for status, body in said], [(403, 'batch_kind'), (403, 'batch_kind'), (429, 'rate_limit')])
            self.assertEqual([(o, c) for o, c, _ in self.lines(out)], [('refused', 'batch_kind'), ('refused', 'batch_kind'), ('refused', 'rate_limit')])


    def test_a_scoped_batch_with_invalid_filters_is_refused_and_logged(self):
        from tests.test_agent_action_requests import PROFILE
        with self.service() as (base, out):
            team = self.ready(base)
            team['agent'] = team['ann'].__class__(base)
            made = team['ann'].post('/api/workspace/profiles', PROFILE)[1]
            self.assertEqual(team['bob'].post('/api/workspace/profiles/confirm', {'id': made['id'], 'version': made['version']})[0], 200)
            status, body = self.agent_batch(team, self.tokens(team)['all'], {'type': 'order', 'filters': 7}, profile='desk')
            self.assertEqual(status, 400, body)
            self.assertEqual(self.lines(out), [('refused', body['code'], None)])

    def test_a_refused_batch_with_a_malformed_set_never_breaks_the_log_page_for_a_builder(self):
        """The log keeps the set a refused call sent before it is checked: an int, a bool, or a dict with fields of the wrong kind. A reader who is not an admin
        still gets the page (200), every line, and no object_set on the lines whose set cannot be read."""
        shapes = [5, True, 'not json', {'type': 'order', 'filters': 'x'}, {'type': 'order', 'filters': [3]}, {'type': 'order', 'filters': [], 'view': 7},
                  {'type': 'order', 'filters': [], 'pivot': 'x'}, {'type': 'order', 'filters': [], 'pivot': {'relation': 7, 'source': {'type': 'order'}}},
                  *[{'type': 'order', 'filters': [{'field': f, 'op': 'eq', 'value': 'x'}]} for f in ([], {})],
                  {'type': 'order', 'filters': [], 'view': ['a']}, {'type': 'order', 'filters': [], 'pivot': {'relation': 'r', 'source': 4}}]
        with self.service() as (base, out):
            team = self.ready(base)
            team['agent'] = team['ann'].__class__(base)
            tokens = self.tokens(team)
            for shape in shapes:
                status, body = self.agent_batch(team, tokens['all'], shape)
                self.assertGreaterEqual(status, 400, (shape, body))
            self.assertEqual(self.rows(out, 'SELECT COUNT(*) FROM agent_request')[0][0], len(shapes))
            for who in ('ann', 'bob'):
                status, body = team[who].get('/api/workspace/agent-requests', **EN)
                self.assertEqual(status, 200, (who, body))
                lines = body['requests']
                self.assertEqual(len(lines), len(shapes), (who, body))
                for line in lines:
                    self.assertNotIn('object_set', line.get('inputs') or {}, (who, line))


class OlderLogTests(unittest.TestCase):
    def test_a_log_table_made_before_replays_is_rebuilt_with_every_line_id_and_trigger_kept(self):
        import sqlite3
        from ontology_poc_generator import agent_requests
        conn = sqlite3.connect(':memory:', isolation_level=None)
        for statement in agent_requests.STATEMENTS:   # the table as a file made before replays holds it
            conn.execute(statement.replace("outcome IN ('waiting', 'refused', 'replayed')", agent_requests.OUTCOMES_BEFORE))
        for n in range(3):
            conn.execute("INSERT INTO agent_request(at, op, inputs_json, outcome) VALUES ('t', 'submit', '{}', 'refused')")
        conn.execute("INSERT INTO agent_request(at, op, inputs_json, outcome) VALUES ('t', 'submit', '{}', 'waiting')")
        conn.execute('DELETE FROM agent_request WHERE 0')
        conn.execute("UPDATE sqlite_sequence SET seq = 9 WHERE name = 'agent_request'")   # an id once given out is never given again
        conn.execute('BEGIN IMMEDIATE')
        agent_requests._tables(conn)
        conn.execute("INSERT INTO agent_request(at, op, inputs_json, outcome) VALUES ('t', 'submit', '{}', 'replayed')")
        conn.execute('COMMIT')
        self.assertEqual(conn.execute('SELECT id, outcome FROM agent_request ORDER BY id').fetchall(), [(1, 'refused'), (2, 'refused'), (3, 'refused'), (4, 'waiting'), (10, 'replayed')])
        with self.assertRaises(sqlite3.DatabaseError):
            conn.execute('DELETE FROM agent_request WHERE id = 1')   # still append-only
        with self.assertRaises(sqlite3.DatabaseError):
            conn.execute("INSERT INTO agent_request(at, op, inputs_json, outcome) VALUES ('t', 'submit', '{}', 'other')")
        self.assertEqual({r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE tbl_name = 'agent_request' AND type IN ('index', 'trigger')")},
                         {'agent_request_token', 'agent_request_record', 'agent_request_idem', 'agent_request_no_update', 'agent_request_no_delete'})   # the idempotency key's lookup index (results-back) is made with the rest


class DatasetRightsTests(unittest.TestCase):
    def test_the_batch_approval_asks_may_write_dataset_once_the_dataset_rights_are_on_main(self):
        """POST /api/workspace/actions/batch/decide writes a dataset version (action_batches._approve, through apply_upload). The edit lists on dataset writes
        (rights.may_write_dataset, rights.DATASET_WRITERS: branch codex/dataset-rights) gate every such writer; once both are on main the batch approval must
        ask it for its approver, as object_actions.decide does, and be listed. Until then there is nothing to hold it to."""
        from ontology_poc_generator import rights
        if not hasattr(rights, 'may_write_dataset'):
            self.skipTest('rights.may_write_dataset is not on this branch yet (codex/dataset-rights)')
        source = inspect.getsource(action_batches.decide) + inspect.getsource(action_batches._approve)
        self.assertIn('may_write_dataset', source, 'POST /api/workspace/actions/batch/decide writes a dataset without asking rights.may_write_dataset')
        self.assertIn('action_batches._approve', rights.DATASET_WRITERS)


if __name__ == '__main__':
    unittest.main()
