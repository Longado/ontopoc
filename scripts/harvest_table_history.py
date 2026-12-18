#!/usr/bin/env python3
"""For maintainers only (tests and CI never run it against the project: a CI checkout is shallow): rebuilds src/ontology_poc_generator/table_forms.py, the text of every
CREATE TABLE this repo has SHIPPED, read with ast (so a string joined from several literals is read whole, and a docstring is not a statement). workspace_backup accepts
a table in a restored file only when its text is one of these forms (plus the columns an upgrade adds).

Shipped means the trees main has been in: the first-parent commits of the ref (default origin/main), whose merge commits carry each pull request's final state, and the
working tree. A commit inside a side branch never reached anyone, and a weaker CREATE TABLE of an intermediate commit must not become an accepted form.

    git fetch origin && python3 scripts/harvest_table_history.py [--ref origin/main]       # in the repo root, from a full clone; rewrites the module

Add nothing by hand: when a table's text changes in src/, run this again (tests/test_workspace_backup.py fails until the new form is in the file). Strings that are
f-strings (tables made from a list of column names, or rebuilt from an older text) are not statements; they are the families listed in workspace_backup."""
import argparse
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


def read_forms(source: str, forms: OrderedDict) -> int:
    """Adds the CREATE TABLE statements of one Python file's text to forms; returns how many fragments were not readable."""
    unreadable = 0
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return 0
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
    return unreadable


def harvest(repo: Path, ref: str, subdir: str = 'src', working_tree: bool = True) -> tuple[OrderedDict, int, int]:
    """(forms, unreadable fragments, first-parent commits read): the files under subdir at each first-parent commit of ref (the files that commit changed against its first
    parent), then the working tree of repo."""
    def run(*args) -> str:
        return subprocess.run(['git', *args], cwd=repo, capture_output=True, text=True, check=True).stdout
    forms: OrderedDict = OrderedDict()
    unreadable = 0
    commits = run('rev-list', '--first-parent', '--reverse', ref).split()
    for sha in commits:
        parents = run('rev-list', '--parents', '-n', '1', sha).split()[1:]
        if parents:
            names = run('diff', '--name-only', parents[0], sha, '--', subdir).split()
        else:
            names = run('ls-tree', '-r', '--name-only', sha, '--', subdir).split()
        for path in names:
            if path.endswith('.py'):
                try:
                    unreadable += read_forms(run('show', f'{sha}:{path}'), forms)
                except subprocess.CalledProcessError:   # deleted in that commit
                    pass
    if working_tree:
        for path in sorted((repo / subdir).rglob('*.py')):
            unreadable += read_forms(path.read_text(encoding='utf-8'), forms)
    return forms, unreadable, len(commits)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('--ref', default='origin/main', help='the branch that is shipped (default origin/main; fetch it first)')
    forms, unreadable, commits = harvest(ROOT, parser.parse_args().ref)
    by_table: dict = {}
    for (name, _, _), text in forms.items():
        by_table.setdefault(name, []).append(text)
    lines = ['"""The text of every CREATE TABLE this repo has shipped, by table (scripts/harvest_table_history.py writes this file; do not edit it by hand).',
             '', f'{sum(len(v) for v in by_table.values())} forms of {len(by_table)} tables, read from {commits} first-parent commits of main and the working tree. See workspace_backup."""', 'FORMS = {']
    for name in sorted(by_table):
        lines.append(f'    {name!r}: [')
        lines += [f'        {text!r},' for text in sorted(by_table[name])]
        lines.append('    ],')
    lines.append('}')
    OUT.write_text('\n'.join(lines) + '\n', encoding='utf-8')
    print(f'{sum(len(v) for v in by_table.values())} forms, {len(by_table)} tables, {unreadable} unreadable fragments, {commits} first-parent commits')


if __name__ == '__main__':
    main()
