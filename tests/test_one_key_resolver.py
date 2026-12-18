"""D-4, one key resolver: one table of key spellings goes through every surface that turns a supplied object key into a row, and the surfaces must agree.

A surface "resolves a key" when a person, an agent or a file hands it the key of an object and it answers with a row (or with "there is no such object").
Each surface below is asked the same question for every case of the table, as the same limited person, on the same stored rows:

  objects by key      ONE, LIST and COUNT of OntoPoc Query; the explorer's "=" filter on the key; the agent's read of a derived property for one object
                      (the MCP tool read_derived_property); an action submitted on a key; an update-by-key upload (planned, not written)
  relation walks      the key is the text a row of another table carries: the explorer's "go to the related objects", the GRAPH of OntoPoc Query, the
                      relation check a person confirms against, a confirmed derived statistic over the relation (read as the agent reads it), and a chain's
                      edit step (V2: the objects it reaches through the relation, as the submitted request keeps them)

The verdict of a surface on a case is the stored keys it reached (COUNT, and the relation check, can only say how many). The test asserts every surface gives
the same verdict: the same row, or the same refusal. It does not say which spelling policy is right, only that there is one.

Disagreements found are real defects. Each is listed in KNOWN with what was seen, and its case is an expected failure: when a fix makes the surfaces
agree, the case reports an unexpected success and its entry is taken out. The twelve found on main a222558c are fixed (see KNOWN).

New surfaces. Routes are dispatched by hand in ontology_server, so the routes that take a key cannot be listed mechanically. What can be: every function that
calls one of the matching primitives (workspace_store._canonical / _key_of / merge_by_key / rows_with_key / key_form, public_ontology.normalize_value /
key_matcher / workspace_key, entity_names.matches_name / name_key). RESOLVER_SITES names each of them with the surface of the table that runs through it, or with why it is not one. A function that starts calling a
primitive, with no entry, fails `test_every_function_that_matches_keys_is_accounted_for`; so does an MCP tool that takes a `key`. What this cannot see: a
surface that compares keys in SQL of its own (object_relations and relation_checks do; they are named in SQL_SITES by hand).

Not in the table, and why:
  - the run pages (/api/ontology/runs/..., the MCP tools find_instances / instance_neighbourhood / object_rows) read a run's bundle, not confirmed workspace
    objects; their matching (normalize_value) is the public graph's, and the review of 2026-11-29 found the workspace queries borrowing it;
  - document anchors (anchors.py) hash the keys of the rows a confirmation saw; nobody supplies a key to them;
  - the explorer's single object page takes a row number, not a key;
  - re-resolving the key an action record keeps (approval, undo, notices) needs written records; those sites are named in RESOLVER_SITES as not covered."""
import ast
import os
import pathlib
import unittest
from unittest import mock

from ontology_poc_generator import mcp_server, object_relations, workspace_store
from tests.test_two_person import SigningTestCase
from tests.test_which_ones import csv_part

SRC = pathlib.Path(__file__).resolve().parents[1] / 'src' / 'ontology_poc_generator'

# --- the stored rows ---------------------------------------------------------------------------------------------------------------------------------------
# A generic domain: parts, lots of parts, and readings that name a part. `note` is different on every row, so a refusal that quotes it names the row.
PARTS = [{'id': '7', 'team': 'west'}, {'id': '007', 'team': 'west'}, {'id': 'RX-A', 'team': 'west'}, {'id': '1.50', 'team': 'west'},
         {'id': 'R 7', 'team': 'west'}, {'id': '42', 'team': 'west'}, {'id': 'HID-9', 'team': 'east'}]   # HID-9 is outside the asker's row rule
TWINS = [{'id': '3'}, {'id': '3.00'}, {'id': 'T-1'}]   # two rows whose keys differ as text and are one number (T-1 keeps the column text: a decimal column cannot be a key)
# The key check compares keys as they are resolved, so a type cannot be confirmed on TWINS: it is confirmed on the rows without 3.00, and 3.00 arrives after
# (an overwrite), as data that changes under a confirmed type does. The twin cases ask the surfaces about that type then.
TWIN_LATE = '3.00'
LOTS = [{'part': 'A', 'lot': '01'}, {'part': 'A', 'lot': '1'}, {'part': 'B|C', 'lot': 'D'}, {'part': 'B', 'lot': 'C|D'}, {'part': '10', 'lot': '2.0'}]
for _rows in (PARTS, TWINS, LOTS):
    for _i, _r in enumerate(_rows):
        _r.setdefault('team', 'west')
        _r['grade'] = 'g'
        _r['note'] = f'note{_i:02d}x'
KEYS = {'parts': ['id'], 'twins': ['id'], 'lots': ['part', 'lot']}
ROWS = {'parts': PARTS, 'twins': TWINS, 'lots': LOTS}

# --- the table of key cases --------------------------------------------------------------------------------------------------------------------------------
# (case, type, the key as supplied). A value that is not a str is sent as that JSON type, to the surfaces that take one.
CASES = [
    ('int_exact', 'parts', {'id': '7'}),
    ('int_as_json_number', 'parts', {'id': 7}),
    ('int_as_json_float', 'parts', {'id': 7.0}),
    ('int_as_decimal_text', 'parts', {'id': '7.0'}),
    ('zero_padded_stored', 'parts', {'id': '007'}),
    ('zero_padded_not_stored', 'parts', {'id': '07'}),
    ('zero_padded_of_plain', 'parts', {'id': '042'}),
    ('trailing_space_number', 'parts', {'id': '7 '}),
    ('trailing_space_text', 'parts', {'id': 'RX-A '}),
    ('leading_space_text', 'parts', {'id': ' RX-A'}),
    ('text_exact', 'parts', {'id': 'RX-A'}),
    ('text_other_case', 'parts', {'id': 'rx-a'}),
    ('decimal_exact', 'parts', {'id': '1.50'}),
    ('decimal_trimmed', 'parts', {'id': '1.5'}),
    ('decimal_longer', 'parts', {'id': '1.500'}),
    ('decimal_as_json_float', 'parts', {'id': 1.5}),
    ('internal_space_exact', 'parts', {'id': 'R 7'}),
    ('internal_space_doubled', 'parts', {'id': 'R  7'}),
    ('fullwidth_digit', 'parts', {'id': '７'}),
    ('fullwidth_letters', 'parts', {'id': 'ＲＸ-Ａ'}),
    ('absent', 'parts', {'id': 'ZZ-404'}),
    ('outside_row_rule', 'parts', {'id': 'HID-9'}),
    ('twin_plain', 'twins', {'id': '3'}),
    ('twin_padded_decimal', 'twins', {'id': '3.00'}),
    ('twin_third_spelling', 'twins', {'id': '3.0'}),
    ('composite_exact', 'lots', {'part': 'A', 'lot': '01'}),
    ('composite_plain_number', 'lots', {'part': 'A', 'lot': '1'}),
    ('composite_decimal_of_plain', 'lots', {'part': 'A', 'lot': '1.0'}),
    ('composite_more_padding', 'lots', {'part': 'A', 'lot': '001'}),
    ('composite_other_case', 'lots', {'part': 'a', 'lot': '01'}),
    ('composite_separator_left', 'lots', {'part': 'B|C', 'lot': 'D'}),
    ('composite_separator_right', 'lots', {'part': 'B', 'lot': 'C|D'}),
    ('composite_number_forms', 'lots', {'part': '10.0', 'lot': '2'}),
    ('composite_trailing_space', 'lots', {'part': 'A ', 'lot': '01'}),
    ('composite_absent', 'lots', {'part': 'A', 'lot': '99'}),
]
CASE = {name: (kind, key) for name, kind, key in CASES}
WALKED = [name for name, kind, key in CASES if kind == 'parts' and isinstance(key['id'], str)]   # a relation walk reads text from a file: no JSON types
READINGS = [{'id': f'r{i:02d}', 'part': CASE[name][1]['id'], 'w': str(2 ** (i - 1))} for i, name in enumerate(WALKED, 1)]   # w: one bit a reading, so a sum says which readings are in it
READING_OF = {name: r['id'] for name, r in zip(WALKED, READINGS)}

NOT_ASKED = 'not asked'   # the surface cannot be handed this case at all (said where it is returned)
CHAIN = {'name': 'regrade parts', 'type': 'readings', 'kind': 'chain', 'description': 'reset a reading, regrade the parts it measures',
         'steps': [{'op': 'set', 'properties': ['w']}, {'op': 'edit', 'relation': 'measures', 'properties': ['grade']}]}

# --- known disagreements -------------------------------------------------------------------------------------------------------------------------------------
# case -> what was seen. Filled from the matrix this test prints with ONTOPOC_KEY_MATRIX=1. None are left: every surface resolves a supplied key as
# workspace_store.rows_with_key does (a number in its plain form, the text trimmed, case and inner spaces kept), and the key check compares keys the same way.
# Fixed on codex/one-key-fixes (from main 09a097f7):
#   NUMBER FORM   LIST, COUNT, GRAPH, the relation check and a derived statistic over the relation matched the text as written, and ONE matched the plain form
#                 only when the stored text was plain (7.0 found 7, 1.5 did not find 1.50); the other surfaces matched the plain form. Now: the workspace bundle's
#                 graph keys (public_ontology.workspace_key), ONE's SQL, the relation check's and the derived joins' SQL (workspace_store.key_form) all compare
#                 the plain form.
#   CASE, SPACES  LIST, COUNT and GRAPH folded case and runs of spaces (public_ontology.normalize_value, the public graph's matching); every other surface
#                 kept them. Now the workspace graph keeps them too (a run's draft graph still folds them). The trailing-space cases agree because every surface
#                 trims.
#   TWINS         the key check confirmed a type whose key column holds 3 and 3.00, and an action asked for 3.00 was then taken on the row 3. The key check
#                 now compares keys as they are resolved (workspace_store.check_key), so the type is refused, and when 3.00 arrives after the confirmation the
#                 type waits for another look and every surface refuses (TWIN_REFUSALS); object_actions._find never picks one of two rows that hold a key.
KNOWN: dict[str, str] = {}


# What each surface answered for each KNOWN case, as data (printed by ONTOPOC_KEY_MATRIX=1). A case stays an expected failure while the surfaces disagree;
# `test_seen_<case>` is an ordinary test that the split is still this one, so a known case that gets worse (an action on another row, a row from outside the
# row rule) fails instead of hiding under "expected failure". When a fix changes a split, this row changes with it, in the same commit.
SEEN: dict[str, dict] = {}

# What every surface says about the twins once 3.00 has arrived under the confirmed type: a refusal on each, for the reason given (disagreement() reads any
# refusal as the same verdict, so the reasons are held here).
TWIN_REFUSED = {'query ONE': 'refused 200 refused', 'query LIST': 'refused 200 refused', 'query COUNT': 'refused 200 refused',
                'explorer = filter': 'refused: drawn grey, the type is not confirmed', 'agent derived read': 'refused 409', 'action submit': 'refused 409',
                'update-by-key upload': 'refused: the stored keys are not told apart'}
TWIN_REFUSALS = {name: TWIN_REFUSED for name in ('twin_plain', 'twin_padded_decimal', 'twin_third_spelling')}

# Cases where nothing may be reached: every surface that is asked must answer with no row, not only the same answer (a leak all surfaces share would agree).
MUST_BE_EMPTY = {'outside_row_rule', 'absent', 'composite_absent', 'fullwidth_digit', 'fullwidth_letters', 'zero_padded_not_stored', 'zero_padded_of_plain',
                 'composite_more_padding'}


def typed(key: dict) -> bool:
    return any(not isinstance(v, str) for v in key.values())


class Matrix(SigningTestCase):
    """The service with the three types, a derived property and an action on each, a relation, and a row rule that keeps one part from Dana."""

    def confirm_type(self, client, name):
        shown = client.get(f'/api/workspace/types/{name}')[1]
        status, body = client.post('/api/workspace/types/confirm', {'id': name, 'version': shown['version'], 'seen': shown['seen']})
        self.assertEqual(status, 200, body)

    def world(self, base):
        team = self.people(base, 'ann', 'bob', 'dana')
        ann, bob, admin = team['ann'], team['bob'], team['admin']
        first = {**ROWS, 'twins': [r for r in TWINS if r['id'] != TWIN_LATE]}
        files = [csv_part(f'{name}.csv', rows) for name, rows in first.items()] + [csv_part('readings.csv', READINGS)]
        status, body = ann.post('/api/workspace/datasets/upload', {'files': files})
        self.assertEqual(status, 200, body)
        for name in [*ROWS, 'readings']:
            columns = list((ROWS.get(name) or READINGS)[0])
            payload = {'english_name': name, 'name': name, 'dataset': name, 'key': KEYS.get(name, ['id']), 'properties': [{'column': c} for c in columns]}
            status, body = ann.post('/api/workspace/types', payload)
            self.assertEqual(status, 200, body)
            self.confirm_type(bob, name)
        for name in ROWS:
            formula = {'type': name, 'english_name': 'one', 'name': f'{name} one', 'kind': 'function', 'expression': 'if(team = "west", 1, 0)'}
            status, body = ann.post('/api/workspace/types/derived', formula)
            self.assertEqual(status, 200, body)
            line = next(d for d in bob.get(f'/api/workspace/types/{name}/derived')[1]['derived'] if d['id'] == 'one')
            status, body = bob.post('/api/workspace/types/derived/confirm', {'type': name, 'english_name': 'one', 'version': line['version'], 'seen': line['seen']})
            self.assertEqual(status, 200, body)
            action = {'name': f'never {name}', 'type': name, 'properties': ['grade'], 'description': 'a change no row can take',
                      'conditions': [{'column': 'note', 'op': 'eq', 'value': 'never'}]}
            status, body = ann.post('/api/workspace/actions', action)
            self.assertEqual(status, 200, body)
            shown = bob.get('/api/workspace/actions/' + action['name'].replace(' ', '%20'))[1]
            status, body = bob.post('/api/workspace/actions/confirm', {'id': action['name'], 'version': shown['version']})
            self.assertEqual(status, 200, body)
        relation = {'english_name': 'measures', 'name': 'measures', 'from': 'readings', 'to': 'parts', 'cardinality': 'many_to_one', 'from_column': 'part', 'to_column': 'id'}
        status, body = ann.post('/api/workspace/relations', relation)
        self.assertEqual(status, 200, body)
        detail = bob.get('/api/workspace/relations/measures')[1]
        status, body = bob.post('/api/workspace/queue/confirm', {'element': 'relation:measures', 'version': detail['version'], 'seen': detail['check']['signature']})
        self.assertEqual(status, 200, body)
        weight = {'type': 'parts', 'english_name': 'reading_bits', 'name': 'sum of reading w', 'kind': 'statistic', 'path': ['measures'], 'measure': {'column': 'w'}, 'fn': 'sum'}
        status, body = ann.post('/api/workspace/types/derived', weight)
        self.assertEqual(status, 200, body)
        line = next(d for d in bob.get('/api/workspace/types/parts/derived')[1]['derived'] if d['id'] == 'reading_bits')
        status, body = bob.post('/api/workspace/types/derived/confirm', {'type': 'parts', 'english_name': 'reading_bits', 'version': line['version'], 'seen': line['seen']})
        self.assertEqual(status, 200, body)
        status, body = ann.post('/api/workspace/actions', CHAIN)   # its set step makes every submit a request, so one that reaches no part is still asked
        self.assertEqual(status, 200, body)
        shown = bob.get('/api/workspace/actions/' + CHAIN['name'].replace(' ', '%20'))[1]
        status, body = bob.post('/api/workspace/actions/confirm', {'id': CHAIN['name'], 'version': shown['version']})
        self.assertEqual(status, 200, body)
        dana_id = next(u['id'] for u in admin.get('/api/users')[1]['users'] if u['username'] == 'dana')
        status, body = admin.post('/api/workspace/row-rules', {'type': 'parts', 'rules': [{'column': 'team', 'value': 'west', 'user_ids': [dana_id]}]})
        self.assertEqual(status, 200, body)
        status, body = ann.post('/api/workspace/datasets/upload', {'files': [{**csv_part('twins.csv', TWINS), 'target': 'twins', 'mode': 'overwrite'}]})   # 3.00 arrives
        self.assertEqual(status, 200, body)
        return team

    # --- objects by key: each returns the stored keys it reached (a sorted tuple of tuples), a count, or NOT_ASKED ----------------------------------------

    def where(self, kind, key):
        return ' AND '.join(f's.{c} = ${c}' for c in KEYS[kind]), {c: key[c] for c in KEYS[kind]}

    def query_rows(self, who, kind, key, select):
        condition, params = self.where(kind, key)
        status, body = who.post('/api/workspace/query', {'text': f'SELECT {select} s FROM (s:{kind}) WHERE {condition}', 'params': params})
        if status != 200 or body.get('status') not in ('answered', 'no_data'):
            return f'refused {status} {body.get("status") or body.get("error")}'
        if body['status'] == 'no_data':
            return ()
        objects = body['answer']['objects']
        at = [[c['column'] for c in objects['columns']].index(c) for c in KEYS[kind]]
        return tuple(sorted(tuple(r[i] for i in at) for r in objects['rows']))

    def surface_one(self, ctx, kind, key):
        return self.query_rows(ctx['dana'], kind, key, 'ONE')

    def surface_list(self, ctx, kind, key):
        return self.query_rows(ctx['dana'], kind, key, 'LIST')

    def surface_count(self, ctx, kind, key):
        condition, params = self.where(kind, key)
        status, body = ctx['dana'].post('/api/workspace/query', {'text': f'SELECT count(s) FROM (s:{kind}) WHERE {condition}', 'params': params})
        if status != 200 or body.get('status') not in ('answered', 'no_data'):
            return f'refused {status} {body.get("status") or body.get("error")}'
        return 0 if body['status'] == 'no_data' else int(body['answer']['total'])

    def surface_explorer(self, ctx, kind, key):
        if typed(key):
            return NOT_ASKED   # a filter value on the page is text
        filters = [{'field': c, 'op': 'eq', 'value': key[c]} for c in KEYS[kind]]
        status, body = ctx['dana'].post('/api/workspace/explore/table', {'query': {'type': kind, 'filters': filters}})
        if status != 200:
            return f'refused {status}'
        if not body['standing']['confirmed']:
            return 'refused: drawn grey, the type is not confirmed'   # the explorer shows the rows of a type waiting for another look, and says it stands on nothing
        at = [[c['column'] for c in body['columns']].index(c) for c in KEYS[kind]]
        return tuple(sorted(tuple(r[i] for i in at) for r in body['rows']))

    def surface_derived(self, ctx, kind, key):
        status, body = ctx['dana'].post('/api/workspace/agent/derived', {'type': kind, 'name': 'one', 'key': key})
        if status == 404:
            return ()
        if status != 200:
            return f'refused {status}'
        return tuple(sorted(tuple(o['key'][c] for c in KEYS[kind]) for o in body['objects']))

    def surface_action(self, ctx, kind, key):
        status, body = ctx['dana'].post('/api/workspace/actions/submit', {'action': f'never {kind}', 'key': key, 'params': {'grade': 'h'}, 'reason': 'key table'})
        if status == 404:
            return ()
        text = str(body)
        named = [r for r in ROWS[kind] if r['note'] in text]   # the refused condition quotes the row's own note
        if status != 409 or len(named) != 1:
            return f'refused {status}'
        return (tuple(named[0][c] for c in KEYS[kind]),)

    def surface_upload(self, ctx, kind, key):
        if typed(key):
            return NOT_ASKED   # a file holds text
        if kind == 'parts' and key['id'] == 'HID-9':
            return NOT_ASKED   # an upload has no reader: the row rule is not its concern
        conn = self.db(ctx['out'])
        try:
            before = workspace_store.dataset_records(conn, workspace_store.current_dataset(conn, kind))
            plan = workspace_store.plan_upload(conn, kind, [{**key, 'team': 'west', 'grade': 'g', 'note': 'incoming'}], mode='update_by_key', key_columns=KEYS[kind])
        except ValueError:
            return 'refused: the stored keys are not told apart'   # merge_by_key reads two stored rows as one key
        finally:
            conn.close()
        hit = [before[i] for i, r in enumerate(plan['records'][:len(before)]) if r.get('note') == 'incoming']
        return tuple(sorted(tuple(r[c] for c in KEYS[kind]) for r in hit))

    OBJECT_SURFACES = {'query ONE': surface_one, 'query LIST': surface_list, 'query COUNT': surface_count, 'explorer = filter': surface_explorer,
                       'agent derived read': surface_derived, 'action submit': surface_action, 'update-by-key upload': surface_upload}

    # --- relation walks: the key is what the reading row carries -----------------------------------------------------------------------------------------

    def walk_explorer(self, ctx, case):
        source = {'type': 'readings', 'filters': [{'field': 'id', 'op': 'eq', 'value': READING_OF[case]}]}
        status, body = ctx['dana'].post('/api/workspace/explore/table', {'query': {'type': 'parts', 'pivot': {'relation': 'measures', 'side': 'from', 'source': source}}})
        if status != 200:
            return f'refused {status}'
        at = [c['column'] for c in body['columns']].index('id')
        return tuple(sorted((r[at],) for r in body['rows']))

    def walk_graph(self, ctx, case):
        if 'graph' not in ctx:
            status, body = ctx['dana'].post('/api/workspace/query', {'text': 'SELECT GRAPH FROM (r:readings)-[:measures]->(s:parts)'})
            self.assertEqual((status, body.get('status')), (200, 'answered'), body)
            graph = body['answer']['graph']
            self.assertFalse(graph.get('truncated'), graph.get('truncated'))
            nodes = {n['id']: n for n in graph['nodes']}
            ctx['graph'] = [(nodes[e['from']]['key'], nodes[e['to']]['key']) for e in graph['edges']]
        return tuple(sorted((str(to),) for start, to in ctx['graph'] if str(start) == READING_OF[case]))

    def walk_check(self, ctx, case):
        if CASE[case][1]['id'] == 'HID-9':
            return NOT_ASKED   # the confirmed check is the whole table's, not one reader's
        if 'missing' not in ctx:
            conn = self.db(ctx['out'])
            try:
                content = {'english_name': 'measures', 'name': 'measures', 'from': 'readings', 'to': 'parts', 'cardinality': 'many_to_one', 'from_column': 'part', 'to_column': 'id'}
                with mock.patch.object(object_relations, 'ROW_SAMPLE', 1000):
                    check = object_relations.check_relation(conn, content, record=False)
            finally:
                conn.close()
            ctx['check'] = check
            ctx['missing'] = {str(row[0]) for row in check['unmatched_rows']['rows']}
        return 0 if READING_OF[case] in ctx['missing'] else 1

    def walk_statistic(self, ctx, case):
        """A confirmed statistic of parts over the relation (the sum of the readings' w, one bit each), read as the agent reads it: the parts whose sum holds this reading."""
        if 'bits' not in ctx:
            status, body = ctx['dana'].post('/api/workspace/agent/derived', {'type': 'parts', 'name': 'reading_bits'})
            self.assertEqual(status, 200, body)
            self.assertEqual(body['pages'], 1, body)
            ctx['bits'] = {o['key']['id']: int(float(o['value'] or 0)) for o in body['objects']}
        bit = int(next(r['w'] for r in READINGS if r['id'] == READING_OF[case]))
        return tuple(sorted((part,) for part, total in ctx['bits'].items() if total & bit))

    def walk_chain(self, ctx, case):
        """A chain on the reading, its second step editing the parts it measures: the parts the submitted request names (it keeps the plan the approval runs)."""
        if CASE[case][1]['id'] == 'HID-9':
            return NOT_ASKED   # a step reaching a row kept from the runner refuses the whole chain (V2, all or nothing), in words that name no row: tests/test_action_chains.py
        dana = ctx['dana']
        status, body = dana.post('/api/workspace/actions/submit', {'action': CHAIN['name'], 'key': {'id': READING_OF[case]}, 'params': {'1:w': '0', '2:grade': 'h'}, 'reason': 'key table'})
        if status != 200:
            return f'refused {status}'
        records = dana.get('/api/workspace/actions/' + CHAIN['name'].replace(' ', '%20'))[1]['records']
        record = next(r for r in records if r['id'] == body['record'])
        return tuple(sorted((o['key']['id'],) for o in record['steps'][1]['objects']))

    WALK_SURFACES = {'explorer related objects': walk_explorer, 'query GRAPH edge': walk_graph, 'relation check': walk_check, 'derived statistic walk': walk_statistic,
                     'chain step walk': walk_chain}

    # --- the matrix, worked out once ---------------------------------------------------------------------------------------------------------------------------

    _matrix = None

    def matrix(self):
        if Matrix._matrix is None:
            with self.service(gateway=None) as (base, out):
                team = self.world(base)
                ctx = {'dana': team['dana'], 'out': out}
                found = {}
                for name, kind, key in CASES:
                    found[name] = {label: fn(self, ctx, kind, key) for label, fn in self.OBJECT_SURFACES.items()}
                    if name in READING_OF and key['id'] == key['id'].strip():   # the upload reader trims a cell: such a reading is stored as the exact spelling
                        found[name].update({label: fn(self, ctx, name) for label, fn in self.WALK_SURFACES.items()})
                Matrix._matrix = found
        return Matrix._matrix


def disagreement(verdicts: dict) -> str | None:
    """None when every surface that was asked gives the same verdict (a count agrees with a list of that many; a refusal agrees with a refusal, whatever its
    words), else the verdicts side by side."""
    shown = {s: v for s, v in verdicts.items() if v != NOT_ASKED}
    asked = {s: 'refused' if isinstance(v, str) and v.startswith('refused') else v for s, v in shown.items()}
    full = {s: v for s, v in asked.items() if not isinstance(v, int)}
    counts = {s: v for s, v in asked.items() if isinstance(v, int)}
    sizes = {len(v) if isinstance(v, tuple) else v for v in full.values()} | set(counts.values())
    if len(set(full.values())) <= 1 and len(sizes) <= 1:
        return None
    return '; '.join(f'{s}: {v!r}' for s, v in shown.items())


class OneKeyResolver(Matrix):
    """One test per case of the table, made below."""

    def check_case(self, name):
        verdicts = self.matrix()[name]
        self.assertGreaterEqual(len([v for v in verdicts.values() if v != NOT_ASKED]), 5, verdicts)
        if name in MUST_BE_EMPTY:
            self.assertEqual({s: v for s, v in verdicts.items() if v not in ((), 0, NOT_ASKED)}, {}, f'{name} {CASE[name][1]!r}: a surface reached a row')
        self.assertIsNone(disagreement(verdicts), f'{name} {CASE[name][1]!r}: the surfaces disagree: {disagreement(verdicts)}')

    def check_seen(self, name):
        self.assertEqual(self.matrix()[name], SEEN[name], f'{name}: the known disagreement is not the one recorded in SEEN')

    def test_the_fixture_is_stored_as_written(self):
        """The cases mean what they say only when the stored keys, and the keys the readings carry, are the text of the fixture. The one change is the
        reader's: it trims a cell, so the readings written with a space around the key are stored without it, and the walks are not asked those cases."""
        with self.service(gateway=None) as (base, out):
            team = self.people(base, 'ann')
            files = [csv_part(f'{name}.csv', rows) for name, rows in ROWS.items()] + [csv_part('readings.csv', READINGS)]
            self.assertEqual(team['ann'].post('/api/workspace/datasets/upload', {'files': files})[0], 200)
            conn = self.db(out)
            try:
                stored = {name: workspace_store.dataset_records(conn, workspace_store.current_dataset(conn, name)) for name in [*ROWS, 'readings']}
            finally:
                conn.close()
        for name, rows in {**ROWS, 'readings': READINGS}.items():
            self.assertEqual([{c: r[c] for c in rows[0]} for r in stored[name]], [{c: v.strip() for c, v in r.items()} for r in rows], name)

    def test_the_relation_check_counts_the_readings_the_resolver_matches(self):
        """The counts a person confirms the relation on (rows, matched, unmatched), not only the sample of unmatched rows the matrix reads: a reading counts as
        matched when rows_with_key finds its part, as the stored text says (the reader trims it). Compared as text, 7.0, 1.5 and 1.500 would miss too."""
        stored = [r['part'].strip() for r in READINGS]
        unmatched = sum(1 for part in stored if not workspace_store.rows_with_key(PARTS, ['id'], {'id': part}))
        self.assertLess(unmatched, sum(1 for part in stored if part not in {p['id'] for p in PARTS}))   # the case would not tell the two apart otherwise
        with self.service(gateway=None) as (base, out):
            self.world(base)
            conn = self.db(out)
            try:
                content = {'english_name': 'measures', 'name': 'measures', 'from': 'readings', 'to': 'parts', 'cardinality': 'many_to_one', 'from_column': 'part', 'to_column': 'id'}
                numbers = object_relations.check_relation(conn, content, record=False)['numbers']
            finally:
                conn.close()
        self.assertEqual({k: numbers[k] for k in ('rows', 'matched', 'unmatched')}, {'rows': len(READINGS), 'matched': len(READINGS) - unmatched, 'unmatched': unmatched})

    def test_twins_are_refused_on_every_surface(self):
        for name, said in TWIN_REFUSALS.items():
            self.assertEqual(self.matrix()[name], said, name)

    def test_a_key_column_holding_one_number_twice_is_refused(self):
        """3 and 3.00 differ as text and are one key to every surface: the type is refused when it is proposed, and the refusal names both spellings."""
        with self.service(gateway=None) as (base, out):
            ann = self.people(base, 'ann')['ann']
            self.assertEqual(ann.post('/api/workspace/datasets/upload', {'files': [csv_part('twins.csv', TWINS)]})[0], 200)
            status, body = ann.post('/api/workspace/types', {'english_name': 'twins', 'name': 'twins', 'dataset': 'twins', 'key': ['id'],
                                                             'properties': [{'column': c} for c in TWINS[0]]})
        self.assertEqual(status, 400, body)
        self.assertEqual(body['key_check']['repeated'], [{'key': ['3'], 'rows': 2, 'spellings': ['3', '3.00']}])
        self.assertIn('3、3.00', body['error'])

    def test_an_action_never_lands_on_another_row_than_the_one_named(self):
        """_find, under every action write (submit, approval, undo), when two rows of the current version hold the key: no row is chosen."""
        from ontology_poc_generator import object_actions
        from ontology_poc_generator.object_types import TypeRefused
        conn = workspace_store.open_workspace(':memory:')
        try:
            dataset = workspace_store.import_records(conn, 'twins', TWINS, 'test', 'sha', 'ann')
            content = {'key': ['id']}
            for spelled in ('3', '3.00', '3.0', 3):
                with self.assertRaises(TypeRefused) as caught:
                    object_actions._find(conn, content, dataset, {'id': spelled})
                self.assertEqual(caught.exception.status, 409)
                self.assertIsNone(object_actions._find(conn, content, dataset, {'id': spelled}, ambiguous_as_missing=True))
            self.assertEqual(object_actions._find(conn, content, dataset, {'id': 'T-1'})['note'], 'note02x')
        finally:
            conn.close()

    def test_known_disagreements_name_cases_of_the_table(self):
        self.assertLessEqual(set(KNOWN), set(CASE))
        self.assertEqual(set(SEEN), set(KNOWN))
        self.assertEqual(MUST_BE_EMPTY & set(KNOWN), set())
        self.assertLessEqual(MUST_BE_EMPTY, set(CASE))


def _case_test(name):
    def test(self):
        self.check_case(name)
    test.__name__ = f'test_case_{name}'
    test.__doc__ = f'{name}: every surface gives the same verdict for {CASE[name][1]!r}'
    return unittest.expectedFailure(test) if name in KNOWN else test


def _seen_test(name):
    def test(self):
        self.check_seen(name)
    test.__name__ = f'test_seen_{name}'
    test.__doc__ = f'{name}: the known disagreement is still the recorded one'
    return test


for _name in CASE:
    setattr(OneKeyResolver, f'test_case_{_name}', _case_test(_name))
for _name in KNOWN:
    setattr(OneKeyResolver, f'test_seen_{_name}', _seen_test(_name))


def load_tests(loader, standard, pattern):
    suite = unittest.TestSuite()
    for cls in (OneKeyResolver, ResolverSites):
        suite.addTests(loader.loadTestsFromTestCase(cls))
    return suite


# --- every function that matches keys is accounted for -----------------------------------------------------------------------------------------------------
PRIMITIVES = {'_canonical', '_key_of', 'merge_by_key', 'rows_with_key', 'key_form', 'key_matcher', 'workspace_key', 'normalize_value', 'matches_name', 'name_key',
              'canonical_sql', '_key_sql'}   # row_sql.canonical_sql: _canonical as SQL; explorer._key_sql: the key columns in it
# 'surface: <names of the table>' for a function a surface of the table runs through; anything else says why the function resolves no supplied object key, or
# that it does and is not run through the table (those start with 'NOT COVERED').
QUERY = 'surface: query LIST, query COUNT, query GRAPH edge'
RUN_BUNDLE = "a run's bundle (the public graph), not confirmed workspace objects"
VALUES = 'compares the values of a property (a condition, a filter, a choice), not a supplied object key'
RESOLVER_SITES: dict[str, str] = {
    'agent_access.read_derived': 'surface: agent derived read',
    'explorer._matches': 'surface: explorer = filter',   # a filter on a derived property, read in Python on the rows SQL picked
    'explorer._filter_sql': 'surface: explorer = filter',   # a filter on a stored column: the wanted value in its plain form, matched in SQL (row_sql.canonical_sql)
    'explorer._key_sql': 'surface: explorer related objects',   # a relation's key columns in row_sql.canonical_sql, for _pivot and _stored
    'explorer._pivot': 'surface: explorer related objects',   # the target rows whose key, in row_sql.canonical_sql, is one the source rows reach
    'explorer._stored': 'NOT COVERED: a chart grouped through a relation places each row by its key in row_sql.canonical_sql, against the keys explorer._key read on '
                        'the other end; the table asks the relation walk through the pivot, and tests.test_store_queries holds the chart to its Python reading',
    'explorer._key': 'surface: explorer related objects, chain step walk',   # a row's key on a relation's columns, every pair: _pivot reads it (and _reach, a chart grouped through a relation, which the table asks only through the pivot); a chain's edit step walks its relation through it too (object_actions.plan_step)
    'object_actions._find': 'surface: action submit',
    'object_actions._approved_on': 'NOT COVERED: an approved record of another action on the same object (the order between actions), its kept key against the row by '
                                   '_key_of; needs written records',
    'action_batches._key_tuple': 'NOT COVERED: a batch child\'s kept key in the plain form key_index groups by; needs written records',
    'action_batches._approve': 'NOT COVERED: finds the object of each kept child record of a batch again at approval (key_index, _find\'s grouped form, as '
                               'object_actions.decide finds one); '
                               'needs written records',
    'workspace_questions._lookup': 'surface: query ONE',
    'workspace_store._key_of': 'surface: update-by-key upload, action submit',
    'workspace_store.merge_by_key': 'surface: update-by-key upload',
    'workspace_store.plan_upload': 'surface: update-by-key upload',
    'workspace_store.check_key': 'the key check a type is confirmed against: GROUP BY key_form, as rows_with_key compares (the twin cases)',
    'object_relations._check_relation': 'surface: relation check',
    'object_relations._unmatched_sample': 'surface: relation check',
    'object_relations._check_many': 'NOT COVERED: the check of a many-to-many relation (C2), per side through _side_numbers with key_form as the relation check '
                                    'compares; the key table builds single-key relations only',
    'object_relations.shared_pairs': 'NOT COVERED: counts the pairs of a many-to-many relation on a shared key (C2) over the asker\'s rows, in key_form, to refuse a walk over the cap; '
                                     'no object row is reached',
    'object_relations._pairing': 'NOT COVERED: the object pairs a relation joins, compared between the versions it was confirmed on and the current ones to decide '
                                 'whether it goes back (review of f1f0266d); in key_form, as the relation check matches; no object is shown or answered from it',
    'workspace_questions._shared_pairs': 'NOT COVERED: pairs the rows of a many-to-many relation on a shared key (C2) for a query, read as key_form reads keys '
                                         '(_canonical); the key table builds no such relation',
    'derived_properties._tables': 'surface: derived statistic walk',
    'public_ontology._build_graph': QUERY,
    'public_ontology.workspace_key': QUERY,
    'public_ontology.key_matcher': QUERY,
    'workspace_store.rows_with_key': 'surface: action submit',
    'workspace_store.version_diff': "a new version against the previous one, row by row, by the declared key as an update matches it (_key_of): it pairs the rows of two stored versions; no key is supplied to it",
    'workspace_pipelines._key_changed': 'a pipeline output whose key went from none to one: whether the stored rows are unique and filled in it, by workspace_store._key_of as an update by key matches them (tests.test_pipeline_output_contract); no key is supplied to it',
    'workspace_pipelines._merge_plan': 'a pipeline output that appends: the keys of the run rows against the keys stored, by workspace_store._key_of as an update by key matches them (tests.test_pipeline_output_contract); no key is supplied to it',
    'workspace_store.keys_made_one': 'a pipeline output: are the keys it checked still apart in the text a dataset keeps; no key is supplied to it',
    'case_check.run': 'the ids of an external case set, read as object keys are (_canonical) so that two spellings of one id are refused as a repeat; no object row is reached',
    'ontology_questions.condition_normalizer': QUERY,   # the key reading a query's WHERE matches with (moved out of _matcher, which calls it); a plan step's value anchors read it too
    'ontology_questions.run_query': QUERY,
    'public_ontology._kept': QUERY,
    'public_ontology._identity_reader': QUERY,   # _identities with the population's work done once, as _build_graph reads every row
    'row_rules.keeps': 'the row rule every surface applies (the outside_row_rule case): matches a rule value to a column, not a supplied key',
    'row_sql.rule_sql': 'row_rules.keeps as SQL (the outside_row_rule case), on the explorer\'s pages: a rule value matched to a column, not a supplied key',
    'object_actions.decide': 'NOT COVERED: finds the object of a kept action record again at approval; needs written records',
    'object_actions.overwritten_by_upload': 'NOT COVERED: finds the object of a kept action record again after an upload; needs written records',
    'object_types._action_line_readable': 'NOT COVERED: finds the object of a kept action record again to decide who may read its log line',
    'notices._still_readable': 'NOT COVERED: finds the object of a kept action record again to decide who may read its notice',
    'notices.deliver': 'NOT COVERED: walks a relation from the changed object to the people to notify; needs written records',
    'notices._aggregate': 'NOT COVERED: finds the changed object again in its current data to read its aggregate for a notice condition; needs written records',
    'notices._matching': 'matches a person attribute to a value, not an object key',
    'agent_requests._request_hash': 'the key of a request in the plain form (_canonical), for telling a replay from another request under one idempotency_key; no object row is reached',
    'object_actions._holds': VALUES, 'object_actions._allowed_values': VALUES, 'object_actions._check_values': VALUES, 'object_actions.check_submit': VALUES,
    'object_actions._moved': VALUES, 'object_actions._changed': VALUES + " (whether a chain step's new values differ from the objects' current ones)",
    'object_actions.chain_readable': 'NOT COVERED: finds the objects a kept chain record names again, by the keys kept on its steps (rows_with_key, as an action '
                                     'submit resolves), to decide who may read the record, its log lines and its notice; needs written records',
    'object_actions._seen_by_submitter': 'NOT COVERED: finds again the objects a chain approval reaches, by the keys on its plan (rows_with_key, as an action '
                                         'submit resolves), to tell which of them the submitter may read (O5); needs written records',
    'object_views.kept_positions': VALUES + ' (the rows a named view keeps)',
    'answer_checks.column_values': VALUES, 'answer_checks._left_in': VALUES, 'answer_checks.choose_rows': VALUES,
    # filter_conditions and upstream_problems read a filter's values through it, an identity field's key among them
    'answer_checks._read_as': "reads a filter's key through key_matcher, the resolver the query it warns about uses (ontology_questions._matcher), so the "
                              "warning reads the key as the answer did; it reaches no object row, only counts the damaged rows that warning names",
    'answer_checks._key_of': 'NOT COVERED: the answer checks recount an answer by key with the public graph matching; no key is supplied to them',
    'answer_checks.upstream_problems': 'NOT COVERED: the answer checks recount an answer by key with the public graph matching; no key is supplied to them',
    'ontology_questions._found_elsewhere': VALUES, 'ontology_questions.flag_unasked_filters': VALUES,
    # G6.2b: a query worked out in SQLite reads keys as the Python engine does: workspace_key in row_sql.canonical_sql (Python's _canonical on a value
    # with a NUL or not text); a WHERE value through condition_normalizer (key_form or normalize_value), the same function the graph's _matcher calls
    'query_sql.Rows': 'surface: query COUNT',
    'query_sql._key': 'surface: query COUNT',   # workspace_key on a stored key part, in row_sql.canonical_sql
    'query_sql._carries': VALUES + ' (ontology_questions._found_elsewhere, for a value no start object has, in SQL)',
    'entity_names.matches_name': 'matches a name (the "name is" filter), not a key',
    'row_sql.register': 'registers entity_names.matches_name for the explorer\'s "name is" filter in SQL: matches a name, not a key',
    'name_checks._read': RUN_BUNDLE, 'name_checks._groups': RUN_BUNDLE, 'name_checks._compare': RUN_BUNDLE, 'ontology_card._unique': RUN_BUNDLE,
    'ontology_eval._identity_conflicts': RUN_BUNDLE, 'ontology_eval._identity_spellings': RUN_BUNDLE, 'ontology_eval._relations': RUN_BUNDLE,
    'open_items._same_name': RUN_BUNDLE, 'public_ontology._unique_keys': RUN_BUNDLE, 'public_ontology.field_catalog': RUN_BUNDLE,
}
# Functions that compare keys in SQL they write themselves: the scan above cannot find these, so a new one of this kind is not caught.
SQL_SITES: dict[str, str] = {
    'derived_properties._joins': 'surface: derived statistic walk',   # JOIN ... ON to_column = from_column, the text as stored
    'derived_properties._orphans': 'surface: derived statistic walk',
    'relation_checks._side_numbers': 'surface: relation check',   # object_relations.check_relation counts through it
    'object_relations._unmatched_sample': 'surface: relation check',
    'object_relations._link_both': 'NOT COVERED: a many-to-many link row found at both ends, or neither (C2), in key_form',
    'object_relations._pair_count': 'NOT COVERED: the pairs a many-to-many relation on a shared key makes (C2), in key_form',
    'object_relations._pairing': 'NOT COVERED: the pairs a relation joins, for the recheck after a new version (review of f1f0266d), in key_form',
    'workspace_questions._lookup': 'surface: query ONE',
    'workspace_store.check_key': 'the key check a type is confirmed against (GROUP BY key_form)',
    'query_sql.Rows._run': 'surface: query COUNT',   # a walk: the start rows joined to the rows of the next type on the key parts, each in query_sql._key
    'query_sql.Rows._condition': 'surface: query COUNT',   # WHERE on a key field: query_sql._key = the wanted value as condition_normalizer reads it
    'query_sql.Rows._check_unique': 'surface: query COUNT',   # each object one row: COUNT(DISTINCT query_sql._key) of the rows this person may read
    'query_sql.Rows._elsewhere': VALUES + ' (the keys of other kinds of object that carry a value no start object has: _found_elsewhere)',
    'explorer._filter_sql': 'surface: explorer = filter',   # row_sql.canonical_sql(column) = the wanted value's plain form
    'explorer._pivot': 'surface: explorer related objects',   # the target rows whose key, in row_sql.canonical_sql, is one the source rows reach
    'explorer._pivot_counts': 'surface: explorer related objects',   # the target rows counted per key, in row_sql.canonical_sql
    'explorer._stored': 'NOT COVERED: a chart grouped through a relation places each row by its key in row_sql.canonical_sql, against the keys explorer._key read on '
                        'the other end; the table asks the relation walk through the pivot, and tests.test_store_queries holds the chart to its Python reading',
}
KEY_TOOLS: dict[str, str] = {
    'read_derived_property': 'surface: agent derived read',
    'ontopoc_query': 'surface: query ONE, query LIST, query COUNT, query GRAPH edge',
    'find_instances': RUN_BUNDLE,
    'instance_neighbourhood': RUN_BUNDLE,
    'request_action': 'surface: action submit',   # an agent's action request makes every check a submit makes (agent_requests.submit, object_actions.check_submit)
}


def primitive_callers() -> dict[str, set]:
    found: dict[str, set] = {}
    for path in sorted(SRC.glob('*.py')):
        def visit(node, top):
            for child in ast.iter_child_nodes(node):
                inside = top or (child.name if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) else None)
                if isinstance(child, ast.Call):
                    called = child.func.id if isinstance(child.func, ast.Name) else child.func.attr if isinstance(child.func, ast.Attribute) else None
                    if called in PRIMITIVES and not (path.stem == 'workspace_pipelines' and called == '_canonical'):   # that one is its own: a pipeline spec as text
                        found.setdefault(f'{path.stem}.{inside or "<module>"}', set()).add(called)
                visit(child, inside)
        visit(ast.parse(path.read_text(encoding='utf-8')), None)
    return found


class ResolverSites(unittest.TestCase):
    def test_every_function_that_matches_keys_is_accounted_for(self):
        callers = primitive_callers()
        self.assertEqual(sorted(set(callers) - set(RESOLVER_SITES)), [], 'a function matches keys with a primitive and has no entry in RESOLVER_SITES: '
                         'add it with the surface of the key table that runs through it (and add that surface), or with why it resolves no object key')
        self.assertEqual(sorted(set(RESOLVER_SITES) - set(callers)), [], 'an entry of RESOLVER_SITES no longer calls a primitive: take it out')

    def test_the_surfaces_the_sites_name_are_in_the_table(self):
        surfaces = {*Matrix.OBJECT_SURFACES, *Matrix.WALK_SURFACES}
        named = {s.strip() for said in [*RESOLVER_SITES.values(), *SQL_SITES.values(), *KEY_TOOLS.values()] if said.startswith('surface: ')
                 for s in said[len('surface: '):].split(',')}
        self.assertLessEqual(named, surfaces)
        self.assertEqual(sorted(surfaces - named), [], 'a surface of the table that no site names')

    def test_sites_that_compare_keys_in_sql_are_still_there(self):
        for site in SQL_SITES:
            module, function = site.split('.')[0], site.split('.')[-1]
            tree = ast.parse((SRC / f'{module}.py').read_text(encoding='utf-8'))
            self.assertIn(function, {n.name for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)}, site)

    def test_every_mcp_tool_that_takes_a_key_is_accounted_for(self):
        """A tool whose arguments hold an object key, a node, or a query text that can name one."""
        takes = {t['name'] for t in mcp_server.TOOLS if {'key', 'node', 'params', 'query'} & set(t['inputSchema']['properties'])}
        self.assertEqual(sorted(takes - set(KEY_TOOLS)), [], 'an MCP tool takes a key and has no entry in KEY_TOOLS')
        self.assertEqual(sorted(set(KEY_TOOLS) - {t['name'] for t in mcp_server.TOOLS}), [])


if os.environ.get('ONTOPOC_KEY_MATRIX'):   # prints the whole matrix, to fill KNOWN from
    class Dump(Matrix):
        def test_dump(self):
            for name, verdicts in self.matrix().items():
                print(('DISAGREE ' if disagreement(verdicts) else 'agree    ') + name, CASE[name][1])
                for s, v in verdicts.items():
                    print(f'      {s:28} {v!r}')
            print('SEEN = {')
            for name in KNOWN:
                print(f'    {name!r}: {{')
                for surface, verdict in self.matrix()[name].items():
                    print(f'        {surface!r}: {verdict!r},')
                print('    },')
            print('}')

    def load_tests(loader, standard, pattern):   # noqa: F811
        return loader.loadTestsFromTestCase(Dump)


if __name__ == '__main__':
    unittest.main()
