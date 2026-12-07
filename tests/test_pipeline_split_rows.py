"""The split_rows operator: a text column whose cells hold several values ("a、b、c", "x;y") becomes one row per value, split on a separator taken literally; the other
columns are copied onto each row. The trial run, the preview and the run say how many rows went in and came out and how many were added (+N); an empty cell gives one
row and is counted; a separator that never occurs is reported as 0 cells split. The columns copied onto several rows are marked as copied, as a join marks them, so a
later sum says what it counted twice and the written dataset keeps the mark. Expected values are worked out here with str.split, cell by cell, not by the code under test.

The walk: recipes whose ingredients are listed in one cell, split into one row per ingredient, written out, and a relation from each line to an ingredients table that
matches per value."""
import json
from urllib.parse import quote

from ontology_poc_generator.pipeline_assist import PLAN_VERSION
from ontology_poc_generator.pipeline_ops import new_context
from ontology_poc_generator.pipelines import run_pipeline
from ontology_poc_generator.recognition import ModelCompletion
from tests.test_object_relations import table_csv
from tests.test_pipeline_ops import Workspace, store
from tests.test_two_person import SigningTestCase

PIPELINES = '/api/workspace/pipelines'
ENGLISH = {'headers': {'Accept-Language': 'en'}}


def parts_of(value, separator, trim=False, drop_empty=False):
    """What the card says one cell gives: an empty cell one row as it is; otherwise its parts (trimmed, the empty ones dropped when asked), and one empty row when no
    part is left."""
    if value is None or not str(value).strip():
        return [value]
    pieces = value.split(separator)
    if trim:
        pieces = [p.strip() for p in pieces]
    if drop_empty:
        pieces = [p for p in pieces if p != ''] or [None]
    return pieces


class SplitRowsOperatorTests(Workspace):
    ROWS = [{'id': 'K1', 'tags': 'a、b、c', 'amount': '10'}, {'id': 'K2', 'tags': 'd', 'amount': '5'}, {'id': 'K3', 'tags': None, 'amount': '7'},
            {'id': 'K4', 'tags': ' e 、 f ', 'amount': '2'}, {'id': 'K5', 'tags': 'g、、h', 'amount': '4'}, {'id': 'K6', 'tags': '', 'amount': '1'},
            {'id': 'K7', 'tags': 'p.q|r', 'amount': '8'}]

    def setUp(self):
        self.tables = store(self.conn, {'t': self.ROWS})

    def op(self, **more):
        return {'op': 'split_rows', 'column': 'tags', 'separator': '、', **more}

    def rows(self, op):
        return [(r[0], r[1], r[2]) for r in super().rows([op], 't', self.tables)]

    def report(self, op):
        return self.run_ops([op], 't', tables=self.tables)['t']['operators'][0]

    def expected(self, separator, trim=False, drop_empty=False):
        return [(r['id'], part, r['amount']) for r in self.ROWS for part in parts_of(r['tags'], separator, trim, drop_empty)]

    def test_a_cell_of_three_values_gives_three_rows_and_the_report_says_plus_two(self):
        tables = store(self.conn, {'one': [{'id': 'K1', 'tags': 'a、b、c', 'amount': '10'}]})
        found = [tuple(r[:3]) for r in super().rows([self.op()], 'one', tables)]
        self.assertEqual(found, [('K1', 'a', '10'), ('K1', 'b', '10'), ('K1', 'c', '10')])   # each value its own row, the other columns copied
        report = self.run_ops([self.op()], 'one', tables=tables)['t']['operators'][0]
        self.assertEqual((report['rows_in'], report['rows_out'], report['rows_added'], report['cells_split']), (1, 3, 2, 1))
        self.assertIn('+2', report['text'])
        self.assertIn('1 行进，3 行出（+2）', report['text'])

    def test_every_cell_gives_its_parts_in_order_and_the_counts_add_up(self):
        for trim, drop in ((False, False), (True, False), (False, True), (True, True)):
            with self.subTest(trim=trim, drop_empty=drop):
                op = self.op(**({'trim': True} if trim else {}), **({'drop_empty': True} if drop else {}))
                want = self.expected('、', trim, drop)
                self.assertEqual(self.rows(op), want)
                report = self.report(op)
                self.assertEqual((report['rows_in'], report['rows_out'], report['rows_added']), (len(self.ROWS), len(want), len(want) - len(self.ROWS)))
                self.assertEqual(report['cells_split'], sum(1 for r in self.ROWS if len(parts_of(r['tags'], '、', trim, drop)) > 1))
                self.assertIn(f'+{len(want) - len(self.ROWS)}', report['text'])
        self.assertEqual([r[1] for r in self.rows(self.op(trim=True, drop_empty=True)) if r[0] in ('K4', 'K5')], ['e', 'f', 'g', 'h'])
        self.assertEqual(self.report(self.op(drop_empty=True))['parts_dropped'], 1)   # g、、h: the empty part between is dropped and counted, never silently

    def test_an_empty_cell_gives_one_row_and_is_counted(self):
        rows = self.rows(self.op(trim=True, drop_empty=True))
        self.assertEqual([r for r in rows if r[0] in ('K3', 'K6')], [('K3', None, '7'), ('K6', '', '1')])   # one row each, the value left as it was
        report = self.report(self.op(trim=True, drop_empty=True))
        self.assertEqual(report['empty_cells'], 2)
        self.assertIn('2 个空单元格各留一行', report['text'])

    def test_a_separator_that_never_occurs_reports_0_cells_split(self):
        report = self.report(self.op(separator=';'))
        self.assertEqual((report['cells_split'], report['rows_added'], report['rows_in'], report['rows_out']), (0, 0, len(self.ROWS), len(self.ROWS)))
        self.assertIn('0 个单元格被拆开', report['text'])
        self.assertIn('没有一个单元格有“;”', report['text'])
        self.assertEqual(self.rows(self.op(separator=';')), self.expected(';'))

    def test_a_separator_that_looks_like_a_pattern_is_taken_literally(self):
        for separator in ('.', '|', '.*', '[、]', '\\'):
            with self.subTest(separator=separator):
                self.assertEqual(self.rows(self.op(separator=separator)), self.expected(separator))
        self.assertEqual([r[1] for r in self.rows(self.op(separator='.')) if r[0] == 'K7'], ['p', 'q|r'])   # '.' is a dot, not any character
        with self.assertRaises(ValueError) as caught:
            self.run_ops([self.op(separator='、+', regex=True)], 't', tables=self.tables)
        self.assertIn('不支持正则', str(caught.exception))

    def test_the_split_column_says_where_it_came_from_and_the_copied_columns_are_marked_as_copied(self):
        found = {}
        spec = {'steps': [{'id': 'in', 'type': 'input', 'dataset': 't'}, {'id': 'x', 'type': 'transform', 'from': 'in', 'operators': [self.op()]}]}
        ctx = new_context(unsent={'t.tags'})
        run_pipeline(self.conn, spec, self.tables, ctx=ctx, after=lambda conn, node, compiled: found.update({node['id']: compiled['columns']}))
        shown = {c['name']: c for c in found['x'] if not c.get('hidden')}
        self.assertEqual(list(shown), ['id', 'tags', 'amount'])   # the same columns in the same order
        tags = shown['tags']
        self.assertEqual((tags['type'], tags['badge'], tags.get('unsent')), ('text', 'replaced', True))   # what may not go to the model stays so
        self.assertEqual(tags['split'], {'column': 'tags', 'origin': 't.tags', 'separator': '、'})
        self.assertNotIn('origin', tags)   # a value of the cell is not the stored cell: its confirmed meanings do not pass to it
        [side] = [c['name'] for c in found['x'] if c.get('hidden')]
        self.assertIn(side, shown['amount']['rep'])
        self.assertIn(side, shown['id']['rep'])
        self.assertNotIn(side, tags.get('rep', []))   # each part is its own value, not a copy

    def test_a_sum_after_the_split_says_what_it_counted_twice(self):
        aggregate = {'op': 'aggregate', 'group_by': [], 'aggregations': [{'fn': 'sum', 'column': 'amount', 'as': 'total'}]}
        report = self.run_ops([self.op(), aggregate], 't', tables=self.tables)['t']['operators'][1]
        [doubled] = report['double_counted']
        once = sum(int(r['amount']) for r in self.ROWS)
        copied = sum(int(r['amount']) * len(parts_of(r['tags'], '、')) for r in self.ROWS)
        self.assertEqual((doubled['examples'][0]['with'], doubled['examples'][0]['true']), (copied, once))

    def test_a_sum_after_two_splits_gives_the_true_figure_once_per_source_row(self):
        tables = store(self.conn, {'two': [{'id': 'K1', 'tags': 'a、b', 'cats': 'x;y', 'amount': '10'}]})
        split_twice = [self.op(), {'op': 'split_rows', 'column': 'cats', 'separator': ';'},
                       {'op': 'aggregate', 'group_by': [], 'aggregations': [{'fn': 'sum', 'column': 'amount', 'as': 'total'}]}]
        report = self.run_ops(split_twice, 'two', tables=tables)['t']['operators'][2]
        [doubled] = report['double_counted']
        self.assertEqual((doubled['examples'][0]['with'], doubled['examples'][0]['true']), (40, 10))   # four rows hold the one row's 10

    def test_a_sum_after_a_split_and_a_many_to_one_join_gives_the_true_figure_once_per_source_row(self):
        tables = store(self.conn, {'orders': [{'oid': 'O1', 'tags': 'a,b', 'amount': '10'}, {'oid': 'O2', 'tags': 'c', 'amount': '5'}],
                                   'lookup': [{'tag': 'a', 'kind': 'x'}, {'tag': 'b', 'kind': 'y'}, {'tag': 'c', 'kind': 'z'}]})
        spec = {'steps': [{'id': 'o', 'type': 'input', 'dataset': 'orders'}, {'id': 'l', 'type': 'input', 'dataset': 'lookup'},
                          {'id': 's', 'type': 'transform', 'from': 'o', 'operators': [{'op': 'split_rows', 'column': 'tags', 'separator': ','}]},
                          {'id': 'j', 'type': 'join', 'left': 's', 'right': 'l', 'how': 'left', 'on': [{'left': 'tags', 'right': 'tag'}]},
                          {'id': 'g', 'type': 'transform', 'from': 'j', 'operators': [{'op': 'aggregate', 'group_by': [], 'aggregations': [{'fn': 'sum', 'column': 'amount', 'as': 'total'}]}]}]}
        nodes = {n['id']: n for n in run_pipeline(self.conn, spec, tables)['nodes']}
        [doubled] = nodes['g']['operators'][0]['double_counted']
        self.assertEqual((doubled['examples'][0]['with'], doubled['examples'][0]['true']), (25, 15))   # each lookup row matches one tag: only the split copied O1's 10

    def test_two_splits_in_two_steps_can_be_joined_and_no_internal_name_reaches_a_message(self):
        tables = store(self.conn, {'orders': [{'oid': 'O1', 'tags': 'red,blue'}, {'oid': 'O2', 'tags': 'blue'}],
                                   'tagmeta': [{'tag': 'red', 'group': 'warm,bright'}, {'tag': 'blue', 'group': 'cold'}]})
        spec = {'steps': [{'id': 'o', 'type': 'input', 'dataset': 'orders'}, {'id': 'm', 'type': 'input', 'dataset': 'tagmeta'},
                          {'id': 'a', 'type': 'transform', 'from': 'o', 'operators': [{'op': 'split_rows', 'column': 'tags', 'separator': ','}]},
                          {'id': 'b', 'type': 'transform', 'from': 'm', 'operators': [{'op': 'split_rows', 'column': 'group', 'separator': ','}]},
                          {'id': 'j', 'type': 'join', 'left': 'a', 'right': 'b', 'how': 'inner', 'on': [{'left': 'tags', 'right': 'tag'}]}]}
        nodes = {n['id']: n for n in run_pipeline(self.conn, spec, tables)['nodes']}
        self.assertEqual(nodes['j']['rows_out'], 4)   # red twice (warm, bright), blue on O1 and O2 once each
        selfjoin = {'steps': [*spec['steps'][:3], {'id': 'j', 'type': 'join', 'left': 'a', 'right': 'a', 'how': 'inner', 'on': [{'left': 'tags', 'right': 'tags'}]}]}
        try:
            run_pipeline(self.conn, selfjoin, tables)
        except ValueError as exc:
            self.assertNotIn('__', str(exc))

    def test_a_split_that_would_make_more_than_the_row_cap_is_refused_before_it_runs(self):
        tables = store(self.conn, {'wide': [{'id': str(i), 'tags': ','.join(['v'] * 500)} for i in range(2001)]})
        with self.assertRaises(ValueError) as caught:
            self.run_ops([self.op(separator=',')], 'wide', tables=tables)
        self.assertIn('1,000,500', str(caught.exception))
        self.assertIn('1,000,000', str(caught.exception))
        self.assertIn('没有运行', str(caught.exception))

    def test_what_cannot_be_run_is_refused_in_words(self):
        bad = [({'separator': ''}, '1 到 10 个字'), ({'separator': 'x' * 11}, '1 到 10 个字'), ({'separator': 3}, '1 到 10 个字'), ({'column': 'nope'}, '没有列「nope」'),
               ({'column': None}, '没选列'), ({'trim': 'yes'}, 'trim'), ({'drop_empty': 1}, 'drop_empty')]
        for change, words in bad:
            with self.subTest(change=change):
                with self.assertRaises(ValueError) as caught:
                    self.run_ops([self.op(**change)], 't', tables=self.tables)
                self.assertIn(words, str(caught.exception))
        with self.assertRaises(ValueError) as caught:
            self.run_ops([self.op(column='amount')], 'n', tables=store(self.conn, {'n': [{'id': '1', 'amount': '12'}]}))
        self.assertIn('只用在文本列上', str(caught.exception))


RECIPES = [{'id': 'R1', 'ingredients': '盐、糖、醋', 'cost': '12'}, {'id': 'R2', 'ingredients': '面粉', 'cost': '5'}, {'id': 'R3', 'ingredients': ' 盐 、 胡椒 ', 'cost': '9'},
           {'id': 'R4', 'ingredients': '糖、、油', 'cost': '3'}, {'id': 'R5', 'ingredients': '藏红花', 'cost': '30'}]
INGREDIENTS = [{'name': n, 'shelf': s} for n, s in (('盐', 'A'), ('糖', 'A'), ('醋', 'B'), ('面粉', 'C'), ('胡椒', 'A'), ('油', 'B'))]
SPLIT = {'op': 'split_rows', 'column': 'ingredients', 'separator': '、', 'trim': True, 'drop_empty': True}
SPEC = {'steps': [{'id': 'in', 'type': 'input', 'dataset': 'recipes'}, {'id': 't', 'type': 'transform', 'from': 'in', 'operators': [SPLIT]},
                  {'id': 'out', 'type': 'output', 'from': 't', 'name': 'recipe_lines', 'key': {'columns': ['id', 'ingredients'], 'as': 'line_key'}}]}
LINE = {'english_name': 'recipe_line', 'name': '配方行', 'dataset': 'recipe_lines', 'key': ['line_key'], 'properties': [{'column': 'id'}, {'column': 'ingredients'}]}
INGREDIENT = {'english_name': 'ingredient', 'name': '配料', 'dataset': 'ingredients', 'key': ['name'], 'properties': [{'column': 'shelf'}]}
RELATION = {'english_name': 'line_ingredient', 'name': '配方行的配料', 'from': 'recipe_line', 'to': 'ingredient', 'cardinality': 'many_to_one',
            'from_column': 'ingredients', 'to_column': 'name'}


class Planner:
    """A model that drafts one split_rows step over the selected node, and keeps the prompts it was sent."""
    model = 'test-model'

    def __init__(self):
        self.prompts = []

    def complete_json(self, *, system_prompt, user_prompt, timeout_seconds=None):
        self.prompts.append(system_prompt)
        request = json.loads(user_prompt)
        node = request['selected'][0]['id']
        return ModelCompletion('test', self.model, json.dumps({'basis': '一格里有几种配料', 'steps': [
            {'summary': '每种配料一行', 'step': {'type': 'transform', 'from': node, 'operators': [SPLIT]}}]}, ensure_ascii=False))


class SplitRowsThroughTheServiceTests(SigningTestCase):
    def team(self, base):
        team = self.people(base, 'ann', 'bob')
        status, body = team['ann'].post('/api/workspace/datasets/upload', {'files': [table_csv('recipes.csv', RECIPES), table_csv('ingredients.csv', INGREDIENTS)]})
        self.assertEqual(status, 200, body)
        return team

    def confirm(self, bob, name):
        shown = bob.get(f'{PIPELINES}/{quote(name)}')[1]
        status, body = bob.post(f'{PIPELINES}/confirm', {'id': name, 'version': shown['version'], 'seen': {'inputs': shown['inputs_now']}})
        self.assertEqual(status, 200, body)

    def typed(self, team, t):
        status, body = team['ann'].post('/api/workspace/types', t)
        self.assertEqual(status, 200, body)
        shown = team['bob'].get(f'/api/workspace/types/{t["english_name"]}')[1]
        status, body = team['bob'].post('/api/workspace/types/confirm', {'id': t['english_name'], 'version': shown['version'], 'seen': shown['seen']})
        self.assertEqual(status, 200, body)

    def test_the_trial_the_preview_and_the_run_record_say_rows_in_out_and_added(self):
        lines = [(r['id'], p) for r in RECIPES for p in parts_of(r['ingredients'], '、', True, True)]
        added = len(lines) - len(RECIPES)
        self.assertEqual((len(lines), added), (9, 4))
        with self.service() as (base, out):
            team = self.team(base)
            ann, bob = team['ann'], team['bob']
            status, body = ann.post(PIPELINES, {'name': '配方拆行', 'description': '每种配料一行', 'spec': SPEC})
            self.assertEqual(status, 200, body)
            status, trial = ann.post(f'{PIPELINES}/summary', {'id': '配方拆行'})
            self.assertEqual(status, 200, trial)
            op = next(n for n in trial['nodes'] if n['id'] == 't')['operators'][0]
            self.assertEqual((op['rows_in'], op['rows_out'], op['rows_added'], op['cells_split']), (5, 9, added, 3))
            self.assertIn(f'5 行进，9 行出（+{added}）', op['text'])
            english = next(n for n in ann.post(f'{PIPELINES}/summary', {'id': '配方拆行'}, **ENGLISH)[1]['nodes'] if n['id'] == 't')['operators'][0]['text']
            self.assertIn(f'5 rows in, 9 out (+{added})', english)
            self.assertIn('3 cells split', english)
            status, preview = ann.post(f'{PIPELINES}/preview', {'id': '配方拆行', 'node': 't', 'operator': 0})
            self.assertEqual(status, 200, preview)
            self.assertEqual(preview['node']['operators'][0]['rows_added'], added)
            at = {c['name']: i for i, c in enumerate(preview['columns'])}
            self.assertEqual([(r[at['id']], r[at['ingredients']]) for r in preview['rows']], lines)
            column = preview['columns'][at['ingredients']]
            self.assertEqual((column['badge'], column['split']), ('replaced', {'column': 'ingredients', 'origin': 'recipes.ingredients', 'separator': '、'}))
            self.confirm(bob, '配方拆行')
            status, run = ann.post(f'{PIPELINES}/run', {'id': '配方拆行'})
            self.assertEqual((status, run['status']), (200, 'success'), run)
            kept = ann.get(f'{PIPELINES}/{quote("配方拆行")}/runs/{run["id"]}')[1]
            op = next(n for n in kept['nodes'] if n['id'] == 't')['operators'][0]
            self.assertEqual((op['rows_in'], op['rows_out'], op['rows_added']), (5, 9, added))
            self.assertEqual(ann.get('/api/workspace/datasets/recipe_lines')[1]['rows'], len(lines))
            conn = self.db(out)
            dataset = conn.execute("SELECT d.id FROM dataset d JOIN current_dataset c ON c.dataset_id = d.id WHERE c.name = 'recipe_lines'").fetchone()[0]
            marked = {n for (n,) in conn.execute('SELECT column_name FROM column_fan WHERE dataset_id = ?', (dataset,))}
            conn.close()
            self.assertIn('cost', marked)   # a recipe's cost stands on each of its lines: a sum of it would count it again, and the dataset says so
            self.assertNotIn('ingredients', marked)

    def test_the_step_round_trips_through_save_and_load_and_a_change_is_a_new_version_that_sends_back_what_stood_on_it(self):
        with self.service() as (base, out):
            team = self.team(base)
            ann, bob = team['ann'], team['bob']
            self.assertEqual(ann.post(PIPELINES, {'name': '配方拆行', 'description': '每种配料一行', 'spec': SPEC})[0], 200)
            shown = ann.get(f'{PIPELINES}/{quote("配方拆行")}')[1]
            self.assertEqual(shown['spec'], SPEC)
            self.confirm(bob, '配方拆行')
            self.assertEqual(ann.post(f'{PIPELINES}/run', {'id': '配方拆行'})[1]['status'], 'success')
            changed = {'steps': [{**s, 'operators': [{**SPLIT, 'drop_empty': False}]} if s['id'] == 't' else s for s in SPEC['steps']]}
            now = ann.get(f'{PIPELINES}/{quote("配方拆行")}')[1]
            status, body = ann.post(f'{PIPELINES}/update', {'id': '配方拆行', 'version': now['version'], 'spec': changed})
            self.assertEqual((status, body['definition_version']), (200, 2), body)
            versions = ann.get(f'{PIPELINES}/{quote("配方拆行")}/versions?from=1&to=2')[1]
            self.assertEqual([(c['id'], c['change']) for c in versions['changes']], [('t', 'MOD')])
            self.assertEqual((versions['changes'][0]['before']['operators'], versions['changes'][0]['after']['operators']), ([SPLIT], [{**SPLIT, 'drop_empty': False}]))
            self.assertEqual(versions['spec'], changed)
            output = ann.get(f'{PIPELINES}/{quote("配方拆行")}')[1]['outputs'][0]
            self.assertEqual((output['dataset'], output['stale'], output['cause']), ('recipe_lines', True, 'definition'))

    def test_a_relation_on_the_split_column_matches_per_value(self):
        lines = [p for r in RECIPES for p in parts_of(r['ingredients'], '、', True, True)]
        known = {i['name'] for i in INGREDIENTS}
        matched = sum(1 for p in lines if p in known)
        self.assertEqual((len(lines), matched), (9, 8))   # 藏红花 is not on the shelf list
        with self.service() as (base, out):
            team = self.team(base)
            ann, bob = team['ann'], team['bob']
            self.assertEqual(ann.post(PIPELINES, {'name': '配方拆行', 'description': '每种配料一行', 'spec': SPEC})[0], 200)
            self.confirm(bob, '配方拆行')
            self.assertEqual(ann.post(f'{PIPELINES}/run', {'id': '配方拆行'})[1]['status'], 'success')
            self.typed(team, INGREDIENT)
            self.typed(team, LINE)
            status, body = ann.post('/api/workspace/relations', RELATION)
            self.assertEqual(status, 200, body)
            self.assertEqual((body['numbers']['rows'], body['numbers']['matched'], body['numbers']['unmatched']), (len(lines), matched, len(lines) - matched))
            detail = ann.get('/api/workspace/relations/line_ingredient')[1]
            self.assertEqual([s['key'] for s in detail['check']['samples']], ['藏红花'])

    def test_the_editor_offers_split_rows_in_both_languages(self):
        with self.service() as (base, out):
            ann = self.team(base)['ann']
            zh = {o['op']: o for o in ann.get(f'{PIPELINES}/options')[1]['operators']}
            en = {o['op']: o for o in ann.get(f'{PIPELINES}/options', **ENGLISH)[1]['operators']}
            self.assertEqual((zh['split_rows']['name'], en['split_rows']['name']), ('拆成多行', 'Split into rows'))
            self.assertIn('原样', zh['split_rows']['text'])
            self.assertIn('literal', en['split_rows']['text'])

    def test_a_draft_that_holds_it_goes_through_the_same_dry_run_though_the_planner_is_not_yet_told_of_it(self):
        model = Planner()
        with self.service(gateway=model) as (base, out):
            ann = self.team(base)['ann']
            status, draft = ann.post(f'{PIPELINES}/ai/draft', {'spec': {'steps': [{'id': 'r', 'type': 'input', 'dataset': 'recipes'}]}, 'selected': ['r'], 'text': '每种配料拆成一行'})
            self.assertEqual(status, 200, draft)
            self.assertNotIn('split_rows', model.prompts[0])   # the planner's prompt is unchanged (pipeline_planner.v1) until it is compared on labelled samples
            self.assertEqual(PLAN_VERSION, 'pipeline_planner.v1')
            self.assertTrue(draft['check']['ok'], draft['check'])
            [step] = draft['steps']
            self.assertEqual((step['rows_in'], step['rows_out']), ([5], 9))
            [op] = step['operators']
            self.assertEqual((op['op'], op['rows_in'], op['rows_out']), ('split_rows', 5, 9))
            self.assertIn('+4', op['text'])
            self.assertEqual(ann.get(PIPELINES)[1]['pipelines'], [])   # nothing was written
