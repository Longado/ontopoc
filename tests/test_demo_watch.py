"""The demo watch: deploy/demo/watch.sh checks the public demo's home page and health endpoint, retrying so one blip
does not count, and prints a report for the demo-down issue; .github/workflows/demo-watch.yml runs it on a schedule
with only the built-in token. These run the script against a local server that plays the demo up, down and flaky."""
import re
import subprocess
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'deploy' / 'demo' / 'watch.sh'
WORKFLOW = ROOT / '.github' / 'workflows' / 'demo-watch.yml'
HEALTH = '/api/ontology/health'


class FakeDemo:
    """Answers / and the health path from a list of (home, health) replies, one pair per attempt; the last repeats."""

    def __init__(self, *attempts):
        self.attempts = list(attempts)
        self.health_calls = 0
        demo = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                index = min(demo.health_calls, len(demo.attempts) - 1)
                home, health = demo.attempts[index]
                if self.path == HEALTH:
                    demo.health_calls += 1
                    status, body = health
                elif self.path == '/':
                    status, body = home
                else:
                    status, body = 404, b'not found'
                self.send_response(status)
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.url = f'http://127.0.0.1:{self.server.server_address[1]}'
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


UP = ((200, b'<!doctype html><div id="root"></div>'), (200, b'{"ok": true, "demo": true}'))


def watch(url: str) -> subprocess.CompletedProcess:
    return subprocess.run(['sh', str(SCRIPT), url], capture_output=True, text=True, timeout=60,
                          env={'PATH': '/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin', 'WATCH_RETRY_WAIT': '0'})


class WatchScriptTests(unittest.TestCase):
    def run_against(self, *attempts):
        demo = FakeDemo(*attempts)
        self.addCleanup(demo.close)
        return watch(demo.url), demo

    def test_up_when_both_answer_200_and_health_says_ok(self):
        done, demo = self.run_against(UP)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn('up', done.stdout.lower())
        self.assertEqual(demo.health_calls, 1)

    def test_down_when_health_does_not_report_ok_after_three_tries(self):
        done, demo = self.run_against(((200, b'<html>'), (200, b'{"ok": false}')))
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertEqual(demo.health_calls, 3)
        self.assertIn('{"ok": false}', done.stdout)

    def test_down_when_the_home_page_fails_and_the_report_names_both_status_codes(self):
        done, _ = self.run_against(((502, b'Bad Gateway from the proxy'), (200, b'{"ok": true}')))
        self.assertEqual(done.returncode, 1)
        self.assertRegex(done.stdout, r'502')
        self.assertRegex(done.stdout, r'200')
        self.assertIn('Bad Gateway from the proxy', done.stdout)
        self.assertRegex(done.stdout, r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z')

    def test_one_blip_then_up_is_up(self):
        done, demo = self.run_against(((503, b'starting'), (503, b'starting')), UP)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(demo.health_calls, 2)

    def test_the_report_keeps_only_the_first_300_bytes_of_a_response(self):
        body = b'A' * 300 + b'TAIL-NOT-SHOWN'
        done, _ = self.run_against(((200, b'<html>'), (500, body)))
        self.assertEqual(done.returncode, 1)
        self.assertIn('A' * 300, done.stdout)
        self.assertNotIn('TAIL-NOT-SHOWN', done.stdout)

    def test_nothing_listening_is_down_with_status_000(self):
        demo = FakeDemo(UP)
        url = demo.url
        demo.close()
        done = watch(url)
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertIn('000', done.stdout)

    def test_no_url_is_a_usage_error_not_a_down_report(self):
        done = watch('')
        self.assertEqual(done.returncode, 2)


class WatchWorkflowTests(unittest.TestCase):
    text = WORKFLOW.read_text(encoding='utf-8') if WORKFLOW.exists() else ''

    def test_runs_every_30_minutes_and_by_hand(self):
        self.assertIn("cron: '*/30 * * * *'", self.text)
        self.assertIn('workflow_dispatch:', self.text)

    def test_the_demo_url_is_written_once(self):
        self.assertEqual(len(re.findall(r'sslip\.io', self.text)), 1)
        self.assertRegex(self.text, r'(?m)^env:\n  DEMO_URL: https://')

    def test_only_the_built_in_token_and_only_issues_write(self):
        self.assertRegex(self.text, r'(?m)^permissions:\n  issues: write\n  contents: read\n(?!  )')
        self.assertNotIn('secrets.', self.text)

    def test_the_maintenance_switch_skips_the_check(self):
        self.assertIn("vars.DEMO_WATCH_OFF != '1'", self.text)

    def test_it_calls_the_script_and_uses_the_demo_down_label(self):
        self.assertIn('deploy/demo/watch.sh', self.text)
        self.assertIn('demo-down', self.text)


if __name__ == '__main__':
    unittest.main()
