#!/usr/bin/env python3
"""For maintainers only (tests and CI never run it: a CI checkout is shallow): rebuilds src/ontology_poc_generator/table_forms.py, the text of every CREATE TABLE this
repo has ever shipped, read with ast from every version of every file under src/ (so a string joined from several literals is read whole, and a docstring is not a
statement). workspace_backup accepts a table in a restored file only when its text is one of these forms (plus the columns an upgrade appends).

    python3 scripts/harvest_table_history.py            # from a full clone, in the repo root; rewrites the module

Add nothing by hand: when a table's text changes in src/, run this again (tests/test_workspace_backup.py fails until the new form is in the file). Strings that are
f-strings (tables made from a list of column names, or rebuilt from an older text) are not statements; they are the families listed in workspace_backup."""
import ast
import re
import subprocess
import sys
from collections import OrderedDict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'src'))
from ontology_poc_generator import sql_shape   # noqa: E402

OUT = ROOT / 'src' / 'ontology_poc_generator' / 'table_forms.py'
# tables of files that are not the workspace: the staging file (rows, trims) and the explorer's scratch database (t); a restored workspace may not have them
ELSEWHERE = {'rows', 'trims', 't'}
START = re.compile(r'CREATE\s+(?:VIRTUAL\s+)?TABLE\b', re.I)


def git(*args) -> str:
    return subprocess.run(['git', *args], cwd=ROOT, capture_output=True, text=True, check=True).stdout


def statements(text: str):
    for m in START.finditer(text):
        depth, i, seen_open, quote = 0, m.end(), False, None
        while i < len(text) and i - m.start() < 20000:
            c = text[i]
            if quote:
                if c == quote:
                    if text[i + 1:i + 2] == quote:
                        i += 1
                    else:
                        quote = None
            elif c == '-' and text[i + 1:i + 2] == '-':   # a comment: its quotes and brackets are not SQL
                end = text.find('\n', i)
                i = len(text) if end < 0 else end
            elif c in '\'"':
                quote = c
            elif c == '(':
                depth, seen_open = depth + 1, True
            elif c == ')':
                depth -= 1
                if seen_open and depth == 0:
                    yield text[m.start():i + 1]
                    break
            i += 1


def main() -> None:
    forms: OrderedDict = OrderedDict()   # (name, canonical) -> text
    unreadable = 0
    commits = git('log', '--format=%H', '--', 'src/').split()
    for sha in commits:
        for path in git('diff-tree', '--no-commit-id', '--name-only', '-r', sha, '--', 'src/').split():
            if not path.endswith('.py'):
                continue
            try:
                tree = ast.parse(git('show', f'{sha}:{path}'))
            except (subprocess.CalledProcessError, SyntaxError):
                continue
            for node in ast.walk(tree):
                if isinstance(node, ast.Constant) and isinstance(node.value, str) and re.search(START, node.value):
                    for text in statements(node.value):
                        text = re.sub(r'\s+', ' ', re.sub(r'--[^\n]*', '', text)).strip()
                        try:
                            kind, name, items, tail = sql_shape.parse(text)
                        except sql_shape.Refused:
                            unreadable += 1
                            continue
                        if name not in ELSEWHERE and kind != 'virtual':   # fts5 tables are compared with the build's own statement (workspace_backup)
                            forms.setdefault((name, items, tail), text)
    by_table: dict = {}
    for (name, _, _), text in forms.items():
        by_table.setdefault(name, []).append(text)
    lines = ['"""The text of every CREATE TABLE this repo has shipped, by table (scripts/harvest_table_history.py writes this file; do not edit it by hand).',
             '', f'{sum(len(v) for v in by_table.values())} forms of {len(by_table)} tables, read from {len(commits)} commits. See workspace_backup."""', 'FORMS = {']
    for name in sorted(by_table):
        lines.append(f'    {name!r}: [')
        lines += [f'        {text!r},' for text in sorted(by_table[name])]
        lines.append('    ],')
    lines.append('}')
    OUT.write_text('\n'.join(lines) + '\n', encoding='utf-8')
    print(f'{sum(len(v) for v in by_table.values())} forms, {len(by_table)} tables, {unreadable} unreadable fragments, {len(commits)} commits')


if __name__ == '__main__':
    main()
