"""The plain grammar: a case set, or a set of executed records, as a table with one row each, read through a column mapping (Definition A, P0.6).

A case row has an id, a purpose (one sentence), the requirement ids it covers (clause numbers such as R4.1, or rule item ids, separated by ";" or ","),
the version of the requirement document it was written for (1, 2, ...), its steps and what it expects. An executed record has an id, its outcome (passed or
failed), its steps and what was observed. The column names are COLUMNS unless the mapping names others ({field: column}).

Steps, separated by ";" or a line break, in order:
  term=value                 the term holds this value
  term=a->b                  the term changes from a to b (an edge)
  term=value for 3 s         ... and has held it for that long
  wait 20 s                  time passes
Expected (and observed) cells, separated the same way:
  term=value                 the term ends at this value
  term=value within 200 ms   ... within that time of the last step (observed: it was seen that soon)
Times are in ms, s or min. Nothing here knows a vocabulary or a rule: case_check reads the terms and values. A part this grammar cannot read is kept as a
problem of its row, never guessed. No model is asked."""
from __future__ import annotations

import re

NAME = 'plain'
COLUMNS = {'id': 'id', 'purpose': 'purpose', 'requirements': 'requirements', 'version': 'version', 'steps': 'steps', 'expected': 'expected'}
RECORD_COLUMNS = {'id': 'run', 'outcome': 'outcome', 'steps': 'steps', 'observed': 'observed'}
OUTCOMES = ('passed', 'failed')
UNITS = {'ms': 1, 's': 1000, 'min': 60000}
MAX_CELL = 2000   # characters of one cell read
_SPLIT = re.compile(r'[;\n]')
_TIME = r'(\d+(?:\.\d+)?)\s*(ms|s|min)'
_STEP = re.compile(r'([^\s=]+)\s*=\s*([^\s=>]+?)(?:\s*->\s*([^\s=>]+))?(?:\s+for\s+' + _TIME + r')?', re.ASCII)
_WAIT = re.compile(r'wait\s+' + _TIME, re.ASCII | re.IGNORECASE)
_CELL = re.compile(r'([^\s=]+)\s*=\s*([^\s=]+)(?:\s+within\s+' + _TIME + r')?', re.ASCII)
_REQUIREMENTS = re.compile(r'[;,\s]+')


def _ms(number: str, unit: str) -> float:
    return float(number) * UNITS[unit]


def _parts(text) -> list[str]:
    return [p.strip() for p in _SPLIT.split(str(text or '')[:MAX_CELL]) if p.strip()]


def read_steps(text) -> tuple[list[dict], list[str]]:
    """([{term, value, from?, held_ms?} or {wait_ms}], the parts that could not be read)."""
    out, problems = [], []
    for part in _parts(text):
        wait = _WAIT.fullmatch(part)
        if wait:
            out.append({'wait_ms': _ms(wait[1], wait[2])})
            continue
        found = _STEP.fullmatch(part)
        if not found:
            problems.append(part)
            continue
        step = {'term': found[1], 'value': found[3] if found[3] is not None else found[2]}
        if found[3] is not None:
            step['from'] = found[2]
        if found[4] is not None:
            step['held_ms'] = _ms(found[4], found[5])
        out.append(step)
    return out, problems


def read_cells(text) -> tuple[list[dict], list[str]]:
    """([{term, value, within_ms?}], the parts that could not be read)."""
    out, problems = [], []
    for part in _parts(text):
        found = _CELL.fullmatch(part)
        if not found:
            problems.append(part)
            continue
        cell = {'term': found[1], 'value': found[2], 'text': part}
        if found[3] is not None:
            cell['within_ms'] = _ms(found[3], found[4])
        out.append(cell)
    return out, problems


def _get(row: dict, columns: dict, field: str) -> str:
    value = row.get(columns.get(field, field))
    return '' if value is None else str(value).strip()


class SharedColumn(ValueError):
    """Two fields of a mapping read from one column: the steps read as what was observed (or expected) would make every stimulus look like an outcome."""

    def __init__(self, fields: list[str], column: str):
        super().__init__(f'{" and ".join(fields)} read the same column {column}')
        self.fields, self.column = fields, column


def columns_of(mapping, default: dict) -> dict:
    """The column mapping in force: the defaults, with the fields a mapping names replaced. Raises ValueError for a field the grammar does not have, and
    SharedColumn when two fields would read one column (each field reads its own)."""
    if mapping is None:
        return dict(default)
    if not isinstance(mapping, dict) or not all(isinstance(k, str) and isinstance(v, str) and v.strip() for k, v in mapping.items()):
        raise ValueError('columns')
    unknown = sorted(set(mapping) - set(default))
    if unknown:
        raise ValueError(', '.join(unknown))
    out = {**default, **{k: v.strip() for k, v in mapping.items()}}
    readers: dict[str, list[str]] = {}
    for field, column in out.items():
        readers.setdefault(column, []).append(field)
    for column, fields in readers.items():
        if len(fields) > 1:
            raise SharedColumn(fields, column)
    return out


def crossed(columns: dict, default: dict) -> list[list[str]]:
    """The pairs of fields that each read the other's usual column (steps from "observed" and observed from "steps"): a mapping columns_of cannot refuse,
    since each field reads its own column, but one that likely swaps them. Shown with a warning, never refused."""
    out = []
    fields = list(default)
    for n, a in enumerate(fields):
        for b in fields[n + 1:]:
            if columns.get(a) == default[b] and columns.get(b) == default[a] and default[a] != default[b]:
                out.append([a, b])
    return out


def read_case(row: dict, columns: dict | None = None) -> dict:
    """One case row: {id, purpose, requirements, version, steps, expected, problems}."""
    columns = columns or COLUMNS
    steps, bad_steps = read_steps(_get(row, columns, 'steps'))
    expected, bad_cells = read_cells(_get(row, columns, 'expected'))
    return {'id': _get(row, columns, 'id'), 'purpose': _get(row, columns, 'purpose')[:MAX_CELL],
            'requirements': [r for r in _REQUIREMENTS.split(_get(row, columns, 'requirements')) if r],
            'version': _get(row, columns, 'version') or None, 'steps': steps, 'expected': expected,
            'problems': [*({'where': 'steps', 'text': p} for p in bad_steps), *({'where': 'expected', 'text': p} for p in bad_cells)]}


def read_record(row: dict, columns: dict | None = None) -> dict:
    """One executed record: {id, outcome (passed, failed, or None when it says neither), steps, observed, problems}."""
    columns = columns or RECORD_COLUMNS
    outcome = _get(row, columns, 'outcome').lower()
    steps, bad_steps = read_steps(_get(row, columns, 'steps'))
    observed, bad_cells = read_cells(_get(row, columns, 'observed'))
    return {'id': _get(row, columns, 'id'), 'outcome': outcome if outcome in OUTCOMES else None, 'steps': steps, 'observed': observed,
            'problems': [*({'where': 'steps', 'text': p} for p in bad_steps), *({'where': 'observed', 'text': p} for p in bad_cells)]}
