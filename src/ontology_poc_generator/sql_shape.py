"""A small SQLite tokenizer and the one grammar the text of a table in a workspace file may use (workspace_backup compares a restored file with it).

Why not hunt for function calls in the text: a name can be quoted four ways ("f", [f], `f`, or f/**/( ... ) with a comment or a newline before the bracket), and
SQLite's authorizer does not report a function in a CHECK or a generated column. So the text is read into tokens (a string is 'str'; "x", [x] and `x` are 'id', unquoted
and lowercased; comments and white space are dropped), and only this grammar is accepted; anything else raises Refused:

  CREATE TABLE [IF NOT EXISTS] name ( item {, item} ) [WITHOUT ROWID] [STRICT]
  column item:  name type-words [(n[,m])] { PRIMARY KEY [ASC|DESC] [AUTOINCREMENT] | NOT NULL | NULL | UNIQUE | DEFAULT literal | DEFAULT (literal) | COLLATE name
                | REFERENCES t [(cols)] {ON DELETE|UPDATE action} | CHECK (column IN (literal, ...)) }
  table item:   PRIMARY KEY (cols) | UNIQUE (cols) | FOREIGN KEY (cols) REFERENCES ... | CHECK (column IN (literal, ...))
  literal:      a string, a number (with a sign), a blob, NULL, TRUE, FALSE, CURRENT_TIMESTAMP, CURRENT_DATE, CURRENT_TIME

A generated column (AS, GENERATED), a CONSTRAINT name, a CHECK or DEFAULT that holds a call or any other expression, and any token outside the grammar are refused."""
from __future__ import annotations

import re
from dataclasses import dataclass, field


class Refused(ValueError):
    """The text is outside the grammar."""


_TOKEN = re.compile(r"""
    (?P<ws>\s+) | (?P<line>--[^\n]*) | (?P<block>/\*.*?(?:\*/|\Z))
  | (?P<blob>[xX]'[0-9A-Fa-f]*') | (?P<str>'(?:[^']|'')*')
  | (?P<q1>"(?:[^"]|"")*") | (?P<q2>\[[^\]]*\]) | (?P<q3>`(?:[^`]|``)*`)
  | (?P<num>0[xX][0-9A-Fa-f]+ | (?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)
  | (?P<word>[A-Za-z_\u0080-\U0010ffff][\w$]*)
  | (?P<p>\|\||<=|>=|<>|!=|==|<<|>>|[(),;+\-*/%<>=&|~.!])
""", re.X | re.S)

LITERAL_WORDS = {'null', 'true', 'false', 'current_timestamp', 'current_date', 'current_time'}
STARTS = {'primary', 'not', 'null', 'unique', 'default', 'references', 'check', 'collate', 'generated', 'as', 'constraint'}
ACTIONS = {'cascade', 'restrict'}


def tokens(sql: str) -> list[tuple[str, str]]:
    """[(kind, value)]: kind is 'word' (unquoted, lowercased), 'id' (a quoted name, unquoted and lowercased), 'str', 'blob', 'num' or 'p' (punctuation)."""
    out, at = [], 0
    while at < len(sql):
        m = _TOKEN.match(sql, at)
        if m is None or m.end() == at:
            raise Refused(f'unreadable text at {at}')
        at = m.end()
        kind = m.lastgroup
        text = m.group()
        if kind in ('ws', 'line', 'block'):
            if kind == 'block' and not text.endswith('*/'):
                raise Refused('an unterminated comment')
            continue
        if kind == 'q1':
            out.append(('id', text[1:-1].replace('""', '"').lower()))
        elif kind == 'q2':
            out.append(('id', text[1:-1].lower()))
        elif kind == 'q3':
            out.append(('id', text[1:-1].replace('``', '`').lower()))
        elif kind == 'word':
            out.append(('word', text.lower()))
        else:
            out.append((kind, text))
    return out


def _name(tok) -> str:
    if tok[0] in ('word', 'id'):
        return tok[1]
    raise Refused('a name was expected')


@dataclass
class Column:
    type: tuple = ()
    default: tuple | None = None
    collate: str | None = None
    constraints: set = field(default_factory=set)   # primary, notnull, unique, references


@dataclass
class Table:
    name: str = ''
    columns: dict = field(default_factory=dict)
    checks: list = field(default_factory=list)       # [(column, (literal tokens...))]
    constraints: list = field(default_factory=list)  # table-level: 'primary', 'unique', 'foreign'
    tail: tuple = ()


def _split(toks: list, depth_ok: bool = True) -> list[list]:
    items, current, depth = [], [], 0
    for tok in toks:
        if tok == ('p', '('):
            depth += 1
        elif tok == ('p', ')'):
            depth -= 1
            if depth < 0:
                raise Refused('unbalanced brackets')
        if tok == ('p', ',') and depth == 0:
            items.append(current)
            current = []
        else:
            current.append(tok)
    if depth:
        raise Refused('unbalanced brackets')
    items.append(current)
    return items


def _literal(toks: list, at: int) -> tuple[tuple, int]:
    """A literal at toks[at:]: (its tokens, the index after it)."""
    start = at
    if at < len(toks) and toks[at] in (('p', '+'), ('p', '-')):
        at += 1
        if at >= len(toks) or toks[at][0] != 'num':
            raise Refused('a sign needs a number')
        return tuple(toks[start:at + 1]), at + 1
    if at < len(toks) and (toks[at][0] in ('str', 'num', 'blob') or (toks[at][0] == 'word' and toks[at][1] in LITERAL_WORDS)):
        return (toks[at],), at + 1
    raise Refused('a literal was expected')


def _bracketed(toks: list, at: int) -> tuple[list, int]:
    """The tokens inside the bracket that opens at toks[at], and the index after its closing bracket."""
    if at >= len(toks) or toks[at] != ('p', '('):
        raise Refused('a bracket was expected')
    depth, i = 0, at
    while i < len(toks):
        depth += toks[i] == ('p', '(')
        depth -= toks[i] == ('p', ')')
        i += 1
        if depth == 0:
            return toks[at + 1:i - 1], i
    raise Refused('unbalanced brackets')


def _names(toks: list) -> list[str]:
    out, expect = [], True
    for tok in toks:
        if expect:
            out.append(_name(tok))
            expect = False
        elif tok == ('p', ','):
            expect = True
        elif tok in (('word', 'asc'), ('word', 'desc')):
            continue
        else:
            raise Refused('a list of names was expected')
    return out


def _check(inner: list) -> tuple:
    """CHECK ( column IN ( literal {, literal} ) ): (column, its literals); nothing else."""
    if len(inner) < 4 or inner[0][0] not in ('word', 'id') or inner[1] != ('word', 'in'):
        raise Refused('a CHECK may only be: column IN (literals)')
    body, end = _bracketed(inner, 2)
    if end != len(inner):
        raise Refused('a CHECK may only be: column IN (literals)')
    values, at = [], 0
    while True:
        lit, at = _literal(body, at)
        values.append(lit)
        if at == len(body):
            break
        if body[at] != ('p', ','):
            raise Refused('a comma was expected')
        at += 1
    return inner[0][1], tuple(values)


def _references(toks: list, at: int) -> int:
    at += 1   # REFERENCES
    _name(toks[at])
    at += 1
    if at < len(toks) and toks[at] == ('p', '('):
        inner, at = _bracketed(toks, at)
        _names(inner)
    while at < len(toks) and toks[at] == ('word', 'on'):
        if at + 2 >= len(toks) or toks[at + 1] not in (('word', 'delete'), ('word', 'update')):
            raise Refused('ON DELETE or ON UPDATE was expected')
        word = toks[at + 2]
        if word[1] in ACTIONS:
            at += 3
        elif word[1] == 'set' and at + 3 < len(toks) and toks[at + 3][1] in ('null', 'default'):
            at += 4
        elif word[1] == 'no' and at + 3 < len(toks) and toks[at + 3][1] == 'action':
            at += 4
        else:
            raise Refused('an unknown action')
    return at


def _column(toks: list, table: Table) -> None:
    col = Column()
    name = _name(toks[0])
    at, type_words = 1, []
    while at < len(toks) and toks[at][0] == 'word' and toks[at][1] not in STARTS:
        type_words.append(toks[at][1])
        at += 1
    if at < len(toks) and toks[at] == ('p', '(') and type_words:
        inner, at = _bracketed(toks, at)
        if not inner or any(t[0] != 'num' and t not in (('p', ','), ('p', '-'), ('p', '+')) for t in inner):
            raise Refused('a type size is numbers only')
        type_words.append('(' + ''.join(t[1] for t in inner) + ')')
    col.type = tuple(type_words)
    while at < len(toks):
        tok = toks[at]
        if tok == ('word', 'primary') and at + 1 < len(toks) and toks[at + 1] == ('word', 'key'):
            at += 2
            col.constraints.add('primary')
            if at < len(toks) and toks[at][1] in ('asc', 'desc'):
                at += 1
            if at < len(toks) and toks[at] == ('word', 'autoincrement'):
                at += 1
        elif tok == ('word', 'not') and at + 1 < len(toks) and toks[at + 1] == ('word', 'null'):
            col.constraints.add('notnull')
            at += 2
        elif tok == ('word', 'null'):
            at += 1
        elif tok == ('word', 'unique'):
            col.constraints.add('unique')
            at += 1
        elif tok == ('word', 'default'):
            at += 1
            if at < len(toks) and toks[at] == ('p', '('):
                inner, after = _bracketed(toks, at)
                lit, end = _literal(inner, 0)
                if end != len(inner):
                    raise Refused('a DEFAULT in brackets may only be a literal')
                col.default, at = lit, after
            else:
                col.default, at = _literal(toks, at)
        elif tok == ('word', 'collate') and at + 1 < len(toks):
            col.collate = _name(toks[at + 1])
            at += 2
        elif tok == ('word', 'references'):
            col.constraints.add('references')
            at = _references(toks, at)
        elif tok == ('word', 'check') and at + 1 < len(toks):
            inner, at = _bracketed(toks, at + 1)
            table.checks.append(_check(inner))
        else:
            raise Refused('a column constraint outside the grammar')
    if name in table.columns:
        raise Refused('a column twice')
    table.columns[name] = col


def parse_table(sql: str) -> Table:
    toks = tokens(sql)
    if toks[:2] != [('word', 'create'), ('word', 'table')]:
        raise Refused('not a CREATE TABLE')
    at = 2
    if toks[at:at + 3] == [('word', 'if'), ('word', 'not'), ('word', 'exists')]:
        at += 3
    table = Table(name=toks[at][1] if toks[at][0] in ('word', 'id', 'str') else '')
    if toks[at][0] not in ('word', 'id', 'str'):
        raise Refused('a table name was expected')
    inner, end = _bracketed(toks, at + 1)
    tail = [t for t in toks[end:] if t != ('p', ';')]
    if any(t[0] != 'word' or t[1] not in ('without', 'rowid', 'strict') for t in tail):
        raise Refused('text after the table')
    table.tail = tuple(t[1] for t in tail)
    for item in _split(inner):
        if not item:
            raise Refused('an empty item')
        head = item[0]
        if head == ('word', 'primary') and item[1:2] == [('word', 'key')]:
            _names(_bracketed(item, 2)[0])
            table.constraints.append('primary')
        elif head == ('word', 'unique'):
            _names(_bracketed(item, 1)[0])
            table.constraints.append('unique')
        elif head == ('word', 'foreign') and item[1:2] == [('word', 'key')]:
            cols, after = _bracketed(item, 2)
            _names(cols)
            if item[after:after + 1] != [('word', 'references')]:
                raise Refused('REFERENCES was expected')
            _references(item, after)
            table.constraints.append('foreign')
        elif head == ('word', 'check'):
            inner_check, after = _bracketed(item, 1)
            if after != len(item):
                raise Refused('text after a CHECK')
            table.checks.append(_check(inner_check))
        elif head == ('word', 'constraint'):
            raise Refused('a named constraint')
        else:
            _column(item, table)
    if not table.columns:
        raise Refused('no column')
    return table


def column_form(declared: str) -> tuple:
    """(type, default) of a column as the statement that adds a column to an older file declares it, read by the same grammar: column_form('INTEGER NOT NULL DEFAULT 1')."""
    col = parse_table(f'CREATE TABLE t (c {declared})').columns['c']
    return col.type, col.default
