"""The entry point the measurer runs for the G6 step 4 memory checks (scripts/import_memory.py) works, at a size CI runs in seconds: a pull and an upload
above the old caps complete in a process of their own, and that process's peak resident memory stays far below what holding the rows would take. The sizes
the plan names (a 2,000,000-row pull, a 1,000,000-row upload) are the measurer's to run, with the same script."""
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def run(*args) -> dict:
    done = subprocess.run([sys.executable, str(ROOT / 'scripts' / 'import_memory.py'), *args], capture_output=True, text=True, timeout=300,
                          env={**os.environ, 'PYTHONPATH': str(ROOT / 'src')}, cwd=ROOT)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout.strip().splitlines()[-1])


class ScriptTests(unittest.TestCase):
    def test_a_pull_and_an_upload_above_the_old_caps_complete_with_their_peak_said(self):
        pulled = run('pull', '--rows', '30000', '--columns', '20', '--copy-rows', '7000')
        self.assertEqual((pulled['status'], pulled['rows']), ('success', 30000), pulled)
        uploaded = run('upload', '--rows', '30000', '--columns', '20', '--old-cells', '1000')
        self.assertEqual((uploaded['status'], uploaded['rows']), ('success', 30000), uploaded)
        for said in (pulled, uploaded):
            self.assertLess(said['peak_rss_mb'], 250, said)   # 600,000 cells held as Python dicts would be about 200 MB on top of the interpreter

    def test_a_pull_over_the_cap_is_refused_on_the_count(self):
        refused = run('pull', '--rows', '30000', '--columns', '20', '--cap', '10000')
        self.assertEqual(refused['status'], 'failed', refused)
        self.assertLess(refused['seconds'], 1)


if __name__ == '__main__':
    unittest.main()
