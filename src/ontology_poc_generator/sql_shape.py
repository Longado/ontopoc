"""A small SQLite tokenizer, and the canonical form in which the stored text of a table is compared (workspace_backup).

A restored file's tables are accepted only when their text is, item for item, a form this repo has shipped (table_forms) plus the columns an upgrade appends. So the
text is not judged by what it may do; it is read into tokens and compared. Tokens: a string is 'str' (kept exactly), "x", [x] and `x` are names, unquoted word that is
not a keyword is a name too (lowercased), a keyword is 'k' (lowercased), numbers and blobs are kept as written, punctuation as is. Comments and white space are dropped;
white space is only space, tab, newline, CR and form feed, as in SQLite (every character from U+0080 up belongs to a name, so a no-break space glues two words)."""
from __future__ import annotations

import re


class Refused(ValueError):
    """The text cannot be read as one CREATE TABLE."""


_TOKEN = re.compile(r"""
    (?P<ws>[ \t\n\r\f]+) | (?P<line>--[^\n]*) | (?P<block>/\*.*?(?:\*/|\Z))
  | (?P<blob>[xX]'[0-9A-Fa-f]*') | (?P<str>'(?:[^']|'')*')
  | (?P<q1>"(?:[^"]|"")*") | (?P<q2>\[[^\]]*\]) | (?P<q3>`(?:[^`]|``)*`)
  | (?P<num>0[xX][0-9A-Fa-f]+ | (?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)
  | (?P<word>[A-Za-z_\u0080-\U0010ffff][A-Za-z0-9_$\u0080-\U0010ffff]*)
  | (?P<p>\|\||<=|>=|<>|!=|==|<<|>>|[(),;+\-*/%<>=&|~.!])
""", re.X | re.S)

KEYWORDS = frozenset('''create table virtual if not exists primary key null unique default references check collate constraint autoincrement on delete update set cascade restrict
no action asc desc as generated always stored without rowid strict foreign deferrable initially deferred immediate match and or in is between like glob case when then else
cast current_time current_date current_timestamp true false using'''.split())


def tokens(sql: str) -> list[tuple[str, str]]:
    """[(kind, value)]: 'k' a keyword, 'n' a name (unquoted if it was quoted, lowercased), 'str', 'blob', 'num' or 'p' (punctuation). Raises Refused on text it cannot read."""
    out, at = [], 0
    while at < len(sql):
        m = _TOKEN.match(sql, at)
        if m is None or m.end() == at:
            raise Refused(f'unreadable text at {at}')
        at, kind, text = m.end(), m.lastgroup, m.group()
        if kind in ('ws', 'line'):
            continue
        if kind == 'block':
            if not text.endswith('*/'):
                raise Refused('an unterminated comment')
            continue
        if kind == 'q1':
            out.append(('n', text[1:-1].replace('""', '"').lower()))
        elif kind == 'q2':
            out.append(('n', text[1:-1].lower()))
        elif kind == 'q3':
            out.append(('n', text[1:-1].replace('``', '`').lower()))
        elif kind == 'word':
            word = text.lower()
            out.append(('k' if word in KEYWORDS else 'n', word))
        else:
            out.append((kind, text))
    return out


def _close(toks: list, at: int) -> int:
    """The index after the bracket that closes the one opening at toks[at]."""
    depth = 0
    for i in range(at, len(toks)):
        depth += toks[i] == ('p', '(')
        depth -= toks[i] == ('p', ')')
        if depth == 0:
            return i + 1
    raise Refused('unbalanced brackets')


def parse(sql: str) -> tuple[str, str, tuple, tuple]:
    """(kind, name, items, tail) of a CREATE TABLE or CREATE VIRTUAL TABLE: kind 'table' or 'virtual'; items: the top-level pieces between the brackets, split at commas
    outside brackets, each a tuple of canonical tokens (a virtual table has the one piece, its whole text after the name); tail: the tokens after the closing bracket."""
    toks = tokens(sql)
    at = 0
    if toks[:1] != [('k', 'create')]:
        raise Refused('not a CREATE')
    at = 1
    kind = 'table'
    if toks[at:at + 1] == [('k', 'virtual')]:
        kind, at = 'virtual', at + 1
    if toks[at:at + 1] != [('k', 'table')]:
        raise Refused('not a CREATE TABLE')
    at += 1
    if toks[at:at + 3] == [('k', 'if'), ('k', 'not'), ('k', 'exists')]:
        at += 3
    if at >= len(toks) or toks[at][0] not in ('n', 'str'):
        raise Refused('a table name was expected')
    name = toks[at][1].strip("'").lower() if toks[at][0] == 'str' else toks[at][1]
    at += 1
    if kind == 'virtual':   # CREATE VIRTUAL TABLE name USING module(...): compared as one piece
        return kind, name, (tuple(toks[at:]),), ()
    if toks[at:at + 1] != [('p', '(')]:
        raise Refused('a bracket was expected')
    end = _close(toks, at)
    items, current, depth = [], [], 0
    for tok in toks[at + 1:end - 1]:
        depth += tok == ('p', '(')
        depth -= tok == ('p', ')')
        if tok == ('p', ',') and depth == 0:
            items.append(tuple(current))
            current = []
        else:
            current.append(tok)
    items.append(tuple(current))
    if any(not item for item in items):
        raise Refused('an empty item')
    tail = tuple(t for t in toks[end:] if t != ('p', ';'))
    return kind, name, tuple(items), tail


def item(declared: str) -> tuple:
    """The canonical item of one column as an upgrade adds it: item('flag INTEGER NOT NULL DEFAULT 1')."""
    return parse(f'CREATE TABLE t ({declared})')[2][0]
