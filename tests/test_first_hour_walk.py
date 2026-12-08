"""The first-hour walk (G3, scripts/first_hour_walk.py): a new engineer on a fresh, empty service, from the first admin to the first cited answer and to the
exported cases, with the recorded model (tests/fixtures/first_hour/vent-replies.json, invented: no key, no cost).

- The walk starts its own service on a free port with an empty data folder, and stops it.
- It reaches the first cited answer (an answer quoting the confirmed requirement document) and the export of the drafted cases, drafted from the confirmed
  clauses alone: no executed records are uploaded (the wall of 2026-12-08, fixed). The document answers once it
  is confirmed, before any object type; asked before that, the refusal names the document that waits and who can confirm it.
- The rule drafter's vocabulary is picked from the list the product offers (one model call); the drafted cases' download says they are the model's (its
  file name and X-OntoPoc-Drafted-By-Model), and no model text reaches the person unlabelled (check D-1).
- It counts each step (pages, clicks, terminal commands, API calls) and times it, and writes a JSON and a markdown report.
- Every refusal, unexplained error or set-up wall it meets is listed with the exact English text, the Chinese where the product has it, and the file:line
  of the copy or check that produces it. The walk records walls; it does not fix them.
- The browser half (headless Chromium through Playwright, as the page tests in landing-page/tests run) runs only where Playwright and the built page are
  found; elsewhere it is skipped and the API walk stands alone."""
import importlib.util
import json
import os
import re
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from ontology_poc_generator import accounts

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'scripts' / 'first_hour_walk.py'
FIXTURE = ROOT / 'tests' / 'fixtures' / 'first_hour'
WHERE = re.compile(r'^(src|landing-page)/[\w./-]+\.(py|js|jsx):\d+$')
KEYS = ('DEEPSEEK_API_KEY', 'EIP_MODEL_API_KEY', 'OPENROUTER_API_KEY')


def walker():
    spec = importlib.util.spec_from_file_location('first_hour_walk', SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def no_keys():
    return mock.patch.dict(os.environ, {k: '' for k in KEYS})


class FixtureTests(unittest.TestCase):
    def test_the_fixture_is_invented_and_small(self):
        spec = (FIXTURE / 'vent-spec.md').read_text(encoding='utf-8')
        self.assertIn('invented', spec)
        for name in ('vent-spec.md', 'vent-terms.csv', 'vent-runs.csv', 'vent-replies.json'):
            self.assertLess((FIXTURE / name).stat().st_size, 8000, name)
        self.assertEqual(json.loads((FIXTURE / 'vent-replies.json').read_text(encoding='utf-8'))['model'], 'recorded')


class ApiWalkTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = Path(tempfile.mkdtemp())
        with no_keys(), mock.patch.object(accounts, 'SCRYPT_N', 2 ** 10):
            cls.report = walker().walk(cls.folder, browser=False)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.folder, ignore_errors=True)

    def test_it_reaches_the_first_cited_answer_and_the_export(self):
        r = self.report
        self.assertTrue(r['reached']['first_cited_answer'], r['steps'])
        self.assertTrue(r['reached']['export'], r['steps'])
        answer = next(s for s in r['steps'] if s['name'] == 'ask_again')
        self.assertEqual(answer['result']['status'], 'from_documents')
        self.assertIn('rain_sensor', answer['result']['quote'])
        exported = Path(r['export']['file'])
        self.assertTrue(exported.is_file())
        rows = exported.read_text(encoding='utf-8-sig').strip().splitlines()
        self.assertEqual(len(rows), 1 + 4)   # a header and the four drafted cases
        self.assertEqual(r['export']['template'], None)   # codex/case-template is not on main: the plain export

    def test_each_step_is_counted_and_timed(self):
        r = self.report
        self.assertEqual(r['mode'], {'browser': False, 'model': 'recorded'})
        for s in r['steps']:
            for key in ('n', 'phase', 'name', 'pages', 'clicks', 'terminal', 'api', 'seconds', 'walls'):
                self.assertIn(key, s, s['name'])
            self.assertGreaterEqual(s['seconds'], 0)
        self.assertEqual([s['n'] for s in r['steps']], list(range(1, len(r['steps']) + 1)))
        self.assertEqual({s['phase'] for s in r['steps']}, {1, 2, 3, 4, 5})
        for goal in ('first_cited_answer', 'export'):
            total = r['totals'][goal]
            self.assertGreater(total['api'], 0)
            self.assertGreaterEqual(total['terminal'], 1)   # the first admin is made at the terminal
        self.assertGreater(r['totals']['export']['api'], r['totals']['first_cited_answer']['api'])

    def test_the_document_answers_before_any_object_type_and_waits_for_confirmation_before_that(self):
        steps = {s['name']: s for s in self.report['steps']}
        early = steps['ask_before_types']
        self.assertEqual((early['result']['status'], early['result']['types']), ('from_documents', 0))
        self.assertIn('rain_sensor', early['result']['quote'])
        self.assertLess(early['n'], steps['propose_terms']['n'])
        self.assertEqual(self.report['answer'], early['result'])   # the first cited answer comes here
        self.assertEqual(self.report['totals']['first_cited_answer']['steps'], early['n'])
        first = steps['ask_first']
        self.assertEqual(first['result']['status'], 'refused')
        [wall] = first['walls']   # still a wall: the document waits; it is named, with who can confirm it
        self.assertIn('vent-spec.md', wall['en'])
        self.assertIn('who can confirm: admin', wall['en'])
        self.assertTrue(wall['where'].startswith('src/ontology_poc_generator/document_answers.py:'), wall)
        self.assertFalse(any('no confirmed object type' in (w['en'] or '') for w in self.report['walls']))

    def test_the_vocabulary_is_picked_from_the_list_and_drafted_cases_download_labelled(self):
        steps = {s['name']: s for s in self.report['steps']}
        self.assertNotIn('draft_rules_first', steps)
        drafted = steps['draft_rules']
        self.assertEqual((drafted['result']['offered'], drafted['walls']), (['term'], []))
        self.assertEqual(drafted['result']['drafted'], 4)
        label = self.report['export']['labelled']
        self.assertTrue(label['header'].startswith('case_drafter:'), label)
        self.assertIn('AI-drafted', label['file_name'])
        self.assertEqual(self.report['model_text_leaks'], [])

    def test_cases_are_drafted_and_exported_without_executed_records(self):
        """The wall of 2026-12-08 (drafting cases needed executed records) is gone: the cases are drafted from the confirmed clauses alone, with no step
        that uploads records, and the set says no run evidence was used. 15 steps to the export, down from 17."""
        steps = {s['name']: s for s in self.report['steps']}
        self.assertNotIn('draft_cases_first', steps)
        self.assertNotIn('upload_records', steps)
        drafted = steps['draft_cases']
        self.assertEqual(drafted['walls'], [])
        self.assertEqual((drafted['result']['cases'], drafted['result']['records']), (4, None))
        self.assertEqual(self.report['totals']['export']['steps'], 15)
        self.assertEqual(self.report['totals']['export']['walls'], self.report['totals']['first_cited_answer']['walls'])   # no wall after the answer

    def test_the_walls_that_remain_are_still_found(self):
        steps = {s['name']: s for s in self.report['steps']}
        self.assertEqual([w['shown'] for w in steps['make_admin']['walls']], ['terminal', 'terminal'])   # the first admin: terminal only

    def test_every_wall_has_its_text_and_the_place_that_produces_it(self):
        walls = self.report['walls']
        self.assertTrue(walls)
        for w in walls:
            self.assertIn(w['kind'], ('setup', 'refusal', 'error'), w)
            self.assertTrue(w['en'] or w['zh'], w)
            self.assertRegex(w['where'] or '', WHERE, w)
        first = walls[0]
        self.assertEqual((first['step'], first['kind']), ('open_app', 'setup'))
        self.assertIn('There are no accounts yet', first['en'])
        self.assertIn('还没有账号', first['zh'])
        self.assertTrue(first['where'].startswith('src/ontology_poc_generator/auth_http.py:'))

    def test_the_reports_are_written(self):
        out = Path(self.report['out'])
        kept = json.loads((out / 'first-hour-walk.json').read_text(encoding='utf-8'))
        self.assertEqual(kept['totals'], self.report['totals'])
        text = (out / 'first-hour-walk.md').read_text(encoding='utf-8')
        self.assertIn('first cited answer', text)
        for w in self.report['walls']:
            self.assertIn(w['where'], text)

    def test_the_service_and_its_data_are_its_own(self):
        r = self.report
        self.assertTrue(Path(r['data_dir']).is_relative_to(Path(r['out'])))
        # ask: before the types and after the rules. case_drafter v2: the walk's recorded model names no provider, so a call has the default 8192 tokens
        # and takes 3 clauses (case_drafter.clauses_per_call); the 4 clauses go in 2 clause calls by section (V1.1, V1.2 | V2.1, V3.1), then 1
        # interaction call over all 4.
        self.assertEqual(r['model_calls'], {'object_types': 1, 'rule_drafter': 1, 'ask': 2, 'case_drafter': 3})


class LiveTests(unittest.TestCase):
    def test_live_needs_a_key_and_asks_nothing_without_one(self):
        with no_keys(), tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(SystemExit) as stopped:
                walker().main(['--live', '--no-browser', '--out', folder])
        self.assertIn('key', str(stopped.exception.code))


class BrowserWalkTests(unittest.TestCase):
    def test_the_page_walk_reaches_the_same_goals_headless(self):
        module = walker()
        missing = module.browser_missing()
        if missing:
            self.skipTest(missing)
        with tempfile.TemporaryDirectory() as folder, no_keys(), mock.patch.object(accounts, 'SCRYPT_N', 2 ** 10):
            report = module.walk(Path(folder), browser=True)
            self.assertEqual(report['mode']['browser'], True)
            self.assertTrue(report['reached']['first_cited_answer'], report['steps'])
            self.assertTrue(report['reached']['export'], report['steps'])
            for s in report['steps']:
                self.assertTrue(Path(s['shot']).is_file(), s['name'])
            self.assertGreater(report['totals']['export']['clicks'], 0)
            self.assertEqual(report['model_text_leaks'], [])
            self.assertEqual(next(s for s in report['steps'] if s['name'] == 'draft_rules')['gaps'], [])   # the pick list was found and used
            self.assertIn('AI-drafted', report['export']['labelled']['file_name'])


if __name__ == '__main__':
    unittest.main()
