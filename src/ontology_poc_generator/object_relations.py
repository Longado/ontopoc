"""Relations between object types, kept on the workspace like the types themselves: a relation is one element (relation:<English name>) with a person's
definition, a state, a confirmation snapshot and what it reads (element_dep: both endpoint types and both datasets).

A relation is A -> B with a cardinality and one key pair: a column of A's dataset and a column of B's dataset that hold the same value. Saving it
runs the check on the full current data of both datasets: how many rows of the many side find the one side (157 of 160), the keys that miss with
samples, and the fan-out (a key that repeats on the one side, so a join makes several rows of one: KH012 twice). Saving is allowed whatever they show: they
are the evidence a person comes to read. Confirming is not: it stops when either endpoint type is not confirmed, the person is the proposer (two-person
confirmation), the version is not the one they saw, the numbers are not the ones they saw (the data moved after they looked), a column is gone, or the
declared cardinality is false on today's data (rows a join would multiply; for one-to-one a repeat on the many side). A one-side column that is not the
type's key is a warning only. A viewer reads the counts of a check and none of the rows or keys behind them.

A relation goes to needs_look when either endpoint does (object_types._flag follows element_dep) and when a new upload changes the connected rows
(recheck_dependents calls relation_problems). One exception: a relation confirmed with every row connected and no repeated key stays confirmed while that is
still so, whatever the row counts are now; its page shows today's counts beside the ones it was confirmed on. Counts can hold while what is joined moves
(two keys swapped between rows), so the recheck also compares the object pairs it joins on the versions it was confirmed on (they are kept) with the pairs
on the current ones, and a new version that re-pairs objects which are there before and after sends it back (_pairing_problems). Saving a relation with a different key, endpoint or cardinality puts it forward again; names and the
description are edits only.

Several key pairs: `from_column` and `to_column` are each one column, or a list of 2 to MAX_PAIRS columns that pair up in order (site + slot = site + slot); a
row finds the other side when every pair holds. One pair is stored as one column, as it always was.

Many to many, in two forms, both checked per side (how many rows of each side find the other, the keys that miss, and the ones that would match only once
letter case and inner spaces are ignored: counted as near misses, never joined; rows that joined only because outer spaces were trimmed, as every surface
reads a key, are counted too):
  - through a link dataset (`link`: {'dataset', 'from_column', 'to_column'}): each link row names one object at each end; from_column / to_column are the
    columns of each type that the link's columns hold (its key, for a query to walk it). Also: the link rows that find neither end, the objects no link row
    names, and keys that repeat on a type's side (a link row would reach several objects: the cardinality does not hold). The link dataset is read like
    the two types' datasets: a new version of it is checked again, and a change in the counts sends the relation back.
  - on a shared key (no `link`): the two types' rows with equal values in the paired columns are related, many on each side (variable + value). Also: how
    many pairs the join makes. A key repeating is what this form is about, so it never makes the cardinality false.
A sum or count grouped across a many-to-many relation puts one object in several groups: the answer says so (ontology_questions, evidence.overlap).
Statistics and derived properties (derived_properties), notice conditions over a relation (notices) and the explorer's pivot follow every relation, many to
many and several column pairs too; a sum or an average across a many-to-many relation carries the doubled-sum flag (derived_properties._doubled).

A relation may carry a reverse name (`reverse_name`): how it reads from its far end (Tag -> "Tagged articles" for Article -> "Article has tag"). It is shown
from the far side wherever a relation is listed by one of its types (the type page, an object's page, the explorer) and only where the relation itself is
shown. It is checked as a name is, and as a person's words that may reach a prompt are (marker_text: no invisible character, nothing like a marker line), and
may not equal the name or reverse name of another relation, nor its own name. Changing it is an edit of words only: the relation keeps its state, nothing that
reads it goes back, and the log says who changed it.
"""
from __future__ import annotations

from ontology_poc_generator import reader_rows
from ontology_poc_generator.sql_names import table_row
from ontology_poc_generator.lang import TrMap, tr
from ontology_poc_generator.name_text import keeping, twin
import json
import re
import unicodedata

from ontology_poc_generator.object_types import (
    edit_sends_back,
    keep_unsaid,
    RELATION_PREFIX, TYPE_PREFIX, TypeRefused, _content, _edit_names, _flag_readers, _state_view, _text, _visible, dataset_columns, element_row, log_entries, refuse_if_limited, type_id,
    write_confirmation, write_elements, MAX_DESCRIPTION, MAX_NAME, ENGLISH_NAME, kept_columns)
from ontology_poc_generator.marker_text import hidden as _invisible, marker_found
from ontology_poc_generator.relation_checks import _side_numbers
from ontology_poc_generator.row_rules import restriction
from ontology_poc_generator.type_access import dataset_hidden, hidden_columns, reads_hidden
from ontology_poc_generator.workspace_store import SAMPLE_LIMIT, _quote, current_dataset, fingerprint, key_form, log_line, parse_record, record_result

CARDINALITY = TrMap({'many_to_one': ('多对一', 'many to one'), 'one_to_many': ('一对多', 'one to many'), 'one_to_one': ('一对一', 'one to one'),
                     'many_to_many': ('多对多', 'many to many')})
LINK_DEFAULTS = ('inner', 'kept')   # what a question that walks this relation does with a start object that has no linked object, when it chooses nothing (ontology_questions.LINK_CHOICES)
MAX_PAIRS = 4   # key pairs one relation joins on at most
MAX_PAIRING = 200_000   # object pairs (and objects) the recheck compares at most: past it, a new version sends the relation back
ROW_SAMPLE = 10   # rows shown for the keys that miss and for the keys that repeat
SHOWN_COLUMNS = 6


def relation_id(english_name: str) -> str:
    return f'{RELATION_PREFIX}{english_name}'


def _filled(alias: str, column: str) -> str:
    return f"({alias}.{_quote(column)} IS NOT NULL AND {alias}.{_quote(column)} <> '')"


def _all_filled(alias: str, columns: list[str]) -> str:
    return ' AND '.join(_filled(alias, c) for c in columns)


def as_list(value) -> list[str]:
    """A stored column, or list of columns, as a list."""
    return list(value) if isinstance(value, list) else [value]


def key_columns(content: dict, end: str) -> list[str]:
    """The columns of one end's type the relation joins on ('from' or 'to'), in pair order."""
    return as_list(content[f'{end}_column'])


def link_columns(content: dict, end: str) -> list[str]:
    """The columns of the link dataset that hold one end's key (a many-to-many relation through a link)."""
    return as_list(content['link'][f'{end}_column'])


def columns_text(columns) -> str:
    """site + slot; one column as itself."""
    return ' + '.join(as_list(columns))


def join_text(content: dict) -> str:
    """What a relation joins on, in one line: 客户编号 = 客户编号 (as it always read), site + slot = site + slot, or through a link: id = article_tags.article,
    article_tags.tag = tag."""
    link = content.get('link')
    if link:
        return (f'{columns_text(content["from_column"])} = {link["dataset"]}.{columns_text(link["from_column"])}{tr("，", ", ")}'
                f'{link["dataset"]}.{columns_text(link["to_column"])} = {columns_text(content["to_column"])}')
    return f'{columns_text(content["from_column"])} = {columns_text(content["to_column"])}'


def name_from(content: dict, side: str) -> str:
    """The relation's name as read from one of its ends: from its 'to' end, the reverse name when it has one; else its name. `side` is the end the reader starts
    from (a relation of a type to itself is read both ways)."""
    return content.get('reverse_name') or content['name'] if side == 'to' else content['name']


def _rows(conn, sql: str) -> list[list]:
    return [list(r) for r in conn.execute(sql)]


def check_relation(conn, content: dict, record: bool = True, user: dict | None = None, examples: bool = True) -> dict:
    """The check of a definition on the current data: {'problems': [...]} when it cannot be run (a type, dataset or column is gone), else the numbers
    (see the top of the file) and `signature`, the six counts a person confirms against. With record the two checks are kept as check_result rows. With `user`
    (and no record), an end that a row rule limits for them is read through a temporary copy of the rows they may see, so the counts and rows are theirs. With
    examples=False the rows that miss and the rows that repeat are not fetched (the graphs draw counts only)."""
    if user is None or record:   # the team's check: every row (reader_rows 'integrity')
        return _check_relation(conn, content, record, {}, examples, team=True)
    copies, made = {}, []
    try:
        for end in ('from', 'to'):
            type_row = element_row(conn, type_id(content[end]))
            limit = restriction(conn, type_row['element_id'], user) if type_row else None
            dataset = current_dataset(conn, _content(type_row)['dataset']) if limit is not None else None
            if dataset is not None:
                name = f'rr_{end}'
                conn.execute(f'DROP TABLE IF EXISTS temp.{name}')
                source = _quote(dataset['table_name'])
                row = table_row(conn, source)   # rowid, or its other name when a column is called rowid (sql_names)
                rule, params = reader_rows.where(conn, dataset, reader_rows.reader_of(conn, user), [c[1] for c in conn.execute(f'PRAGMA main.table_info({source})')], _quote)
                conn.execute(f'CREATE TEMP TABLE {name} AS SELECT * FROM {source} WHERE {rule} ORDER BY {row}', params)
                made.append(name)
                copies[end] = {**dataset, 'table_name': name, 'rows_stored': conn.execute(f'SELECT COUNT(*) FROM temp.{name}').fetchone()[0]}
        hide = {end: hidden_columns(conn, type_id(content[end]), user) for end in ('from', 'to')}   # the rows that repeat show no column kept from them
        return _check_relation(conn, content, record, copies, examples, hide, reader=reader_rows.reader_of(conn, user))
    finally:
        for name in made:
            conn.execute(f'DROP TABLE IF EXISTS temp.{name}')


def _check_relation(conn, content: dict, record: bool, copies: dict, examples: bool = True, hide: dict | None = None, team: bool = False, reader=None) -> dict:
    ends = {end: element_row(conn, type_id(content[end])) for end in ('from', 'to')}
    problems = [tr(f'对象类型“{content[end]}”已经不在了', f'The object type "{content[end]}" is gone') for end, row in ends.items() if row is None]
    if problems:
        return {'problems': problems}
    types = {end: _content(row) for end, row in ends.items()}
    datasets = {end: current_dataset(conn, types[end]['dataset']) for end in ends}
    problems = [tr(f'数据集“{types[end]["dataset"]}”已经不在了', f'The dataset "{types[end]["dataset"]}" is gone') for end, d in datasets.items() if d is None]
    columns = {end: dataset_columns(conn, datasets[end]['id']) for end in ends if datasets[end]}
    problems += [tr(f'{datasets[end]["name"]} 第 {datasets[end]["version"]} 版里没有“{c}”这一列', f'{datasets[end]["name"]} version {datasets[end]["version"]} has no column "{c}"') for end in columns
                 for c in key_columns(content, end) if c not in columns[end]]
    if problems:
        return {'problems': problems}
    datasets = {end: copies.get(end, d) for end, d in datasets.items()}   # the rows a row rule leaves this person, when it limits an end
    # a table read as it is (not a copy of a reader's rows): every row for the team's check; for a reader, their own only when no rule limits it for them
    # (a link table a rule limits is left unmarked: read whole, the probe stops it)
    whole = lambda ds, end: '' if end in copies else f' {reader_rows.whole_marker(ds, "integrity")}' if team else (
        f' {reader_rows.reader_marker(ds, lim)}' if (lim := reader.limit(conn, ds['name'])).clauses is None else '')
    if content['cardinality'] == 'many_to_many':
        return _check_many(conn, content, record, types, datasets, columns, examples, whole)
    many_end, one_end = ('from', 'to') if content['cardinality'] in ('many_to_one', 'one_to_one') else ('to', 'from')
    m, o = types[many_end], types[one_end]
    m_ds, o_ds = datasets[many_end], datasets[one_end]
    m_cols, o_cols = key_columns(content, many_end), key_columns(content, one_end)
    shown = list(dict.fromkeys([*m['key'], *m_cols]))
    repeated_shown = list(dict.fromkeys([*o_cols, *[p['column'] for p in o['properties'] if p['column'] not in (hide or {}).get(one_end, set())]]))[:SHOWN_COLUMNS]
    gone = [tr(f'{ds["name"]} 第 {ds["version"]} 版里没有“{c}”这一列', f'{ds["name"]} version {ds["version"]} has no column "{c}"') for ds, wanted, end in ((m_ds, shown, many_end), (o_ds, repeated_shown, one_end))
            for c in wanted if c not in columns[end]]   # a column in double quotes that is not there would be read by SQLite as its own name, as a value
    if gone:
        return {'problems': gone}
    m_table, o_table = _quote(m_ds['table_name']) + whole(m_ds, many_end), _quote(o_ds['table_name']) + whole(o_ds, one_end)
    form = key_form(conn)   # keys compared as every workspace surface resolves them (workspace_store.rows_with_key): 7.0 is 7
    found = _side_numbers(conn, m_table, o_table, m_cols, o_cols, m_ds['rows_stored'], form)
    unmatched_rows = _unmatched_sample(conn, m_table, o_table, m_cols, o_cols, shown) if examples and found['unmatched'] else []   # none miss: nothing to look for
    o_key = ', '.join(f'{form}({_quote(c)})' for c in o_cols)
    repeated_rows = _rows(conn, f'SELECT {", ".join(_quote(c) for c in repeated_shown)} FROM {o_table} WHERE ({o_key}) IN '
                                f'(SELECT {o_key} FROM {o_table} WHERE {_all_filled(o_table, o_cols)} GROUP BY {o_key} HAVING COUNT(*) > 1) '
                                f'ORDER BY {o_key}, {table_row(conn, o_table)} LIMIT {ROW_SAMPLE}') if examples else []
    m_key = ', '.join(f'{form}(t.{_quote(c)})' for c in m_cols)
    many_repeats = conn.execute(f'SELECT COUNT(*) FROM (SELECT 1 FROM {m_table} t WHERE {_all_filled("t", m_cols)} GROUP BY {m_key} HAVING COUNT(*) > 1)').fetchone()[0] \
        if content['cardinality'] == 'one_to_one' else 0   # one to one: the many side may not repeat a key either
    rows, empty, unmatched = m_ds['rows_stored'], found['empty'], found['unmatched']
    numbers = {'rows': rows, 'matched': rows - empty - unmatched, 'unmatched': unmatched, 'fan_keys': found['fan_keys'], 'extra_rows': found['extra_rows'], 'many_repeats': many_repeats}
    o_col = columns_text(o_cols)
    warnings = [] if set(o_cols) == set(o['key']) else [   # unique today is not unique for good unless the column is what the one side is keyed on
        tr(f'“{o["name"]}”的主键是{" + ".join(f"“{k}”" for k in o["key"])}，这里连的是“{o_col}”：它现在{"有重复" if found["fan_keys"] else "没有重复"}，但没有什么保证它以后一直不重复', f'The key of "{o["name"]}" is {" + ".join(o["key"])}, but this connects on "{o_col}": it has {"repeats" if found["fan_keys"] else "no repeats"} now, but nothing guarantees it stays free of repeats')]
    ids = []
    if record:
        element = relation_id(content['english_name'])
        ids = [record_result(conn, element, m_ds['id'], 'relation_match', found['missing_sql'], rows, unmatched, empty,
                             {'distinct_keys': found['unmatched_keys'], 'keys': found['samples'], 'if_trimmed': found['near']}, 'failed' if unmatched else 'passed'),
               record_result(conn, element, o_ds['id'], 'relation_fanout', found['repeated_sql'], o_ds['rows_stored'], found['fan_keys'], 0,
                             {'source_rows': found['source_rows'], 'extra_rows': found['extra_rows'], 'keys': found['fan_samples']}, 'failed' if found['fan_keys'] else 'passed')]
    return {'problems': [], 'numbers': numbers, 'signature': list(numbers.values()), 'warnings': warnings, 'check_ids': ids, 'cardinality': content['cardinality'],
            'many': {'type': m['english_name'], 'name': m['name'], 'dataset': m_ds['name'], 'version': m_ds['version'], 'column': columns_text(m_cols)},
            'one': {'type': o['english_name'], 'name': o['name'], 'dataset': o_ds['name'], 'version': o_ds['version'], 'column': o_col},
            'empty': empty, 'samples': found['samples'], 'unmatched_keys': found['unmatched_keys'], 'if_trimmed': found['near'],
            'unmatched_rows': {'columns': shown, 'rows': unmatched_rows},
            'fanout': {'keys': found['fan_keys'], 'source_rows': found['source_rows'], 'extra_rows': found['extra_rows'], 'samples': found['fan_samples'],
                       'rows': {'columns': repeated_shown, 'rows': repeated_rows}},
            'datasets': {m_ds['name']: m_ds['version'], o_ds['name']: o_ds['version']}}


def _unmatched_sample(conn, m_table: str, o_table: str, m_cols: list[str], o_cols: list[str], shown: list[str]) -> list[list]:
    """The first rows of the many side, in table order, whose key the one side does not have. The one side's keys are put in a temporary table with an index
    first: looked up in the table itself, which has no index on that column, a miss costs a read of the whole one side, and the cost is rows times rows. Keys are
    compared in their key_form, as the check counts them."""
    form = key_form(conn)
    ks = [f'k{i}' for i in range(len(o_cols))]
    conn.execute('DROP TABLE IF EXISTS temp.rel_one_keys')
    conn.execute(f'CREATE TEMP TABLE rel_one_keys AS SELECT DISTINCT {", ".join(f"{form}({_quote(c)}) AS {k}" for c, k in zip(o_cols, ks))} FROM {o_table} o WHERE {_all_filled("o", o_cols)}')
    try:
        conn.execute(f'CREATE INDEX temp.rel_one_keys_k ON rel_one_keys({", ".join(ks)})')
        on = ' AND '.join(f'o.{k} = {form}(t.{_quote(c)})' for k, c in zip(ks, m_cols))
        return _rows(conn, f'SELECT {", ".join(f"t.{_quote(c)}" for c in shown)} FROM {m_table} t WHERE {_all_filled("t", m_cols)} AND NOT EXISTS '
                           f'(SELECT 1 FROM temp.rel_one_keys o WHERE {on}) ORDER BY t.{table_row(conn, m_table)} LIMIT {ROW_SAMPLE}')
    finally:
        conn.execute('DROP TABLE IF EXISTS temp.rel_one_keys')


# --- many to many ---------------------------------------------------------------------------------------------------------------------------------------

def _side(found: dict, raw: dict, rows: int) -> dict:
    """One end's numbers from _side_numbers: compared as keys are read (`found`) and as stored text (`raw`, for the rows that joined only once outer spaces were
    trimmed)."""
    return {'rows': rows, 'matched': rows - found['empty'] - found['unmatched'], 'unmatched': found['unmatched'], 'empty': found['empty'],
            'unmatched_keys': found['unmatched_keys'], 'samples': found['samples'], 'if_trimmed': found['near'], 'respelled': raw['unmatched'] - found['unmatched']}


def _check_many(conn, content: dict, record: bool, types: dict, datasets: dict, columns: dict, examples: bool, whole=lambda ds, end: '') -> dict:
    """The check of a many-to-many relation (see the top of the file): through its link dataset, or on the key both types share."""
    form = key_form(conn)
    tables = {end: _quote(datasets[end]['table_name']) + whole(datasets[end], end) for end in ('from', 'to')}
    cols = {end: key_columns(content, end) for end in ('from', 'to')}
    named = lambda end: {'type': types[end]['english_name'], 'name': types[end]['name'], 'dataset': datasets[end]['name'], 'version': datasets[end]['version'],
                         'column': columns_text(cols[end])}
    link = content.get('link')
    sides, numbers, ids = {}, {}, []
    if link:
        l_ds = current_dataset(conn, link['dataset'])
        if l_ds is None:
            return {'problems': [tr(f'数据集“{link["dataset"]}”已经不在了', f'The dataset "{link["dataset"]}" is gone')]}
        l_known = dataset_columns(conn, l_ds['id'])
        gone = [tr(f'{l_ds["name"]} 第 {l_ds["version"]} 版里没有“{c}”这一列', f'{l_ds["name"]} version {l_ds["version"]} has no column "{c}"')
                for end in ('from', 'to') for c in link_columns(content, end) if c not in l_known]
        if gone:
            return {'problems': gone}
        l_table, l_rows = _quote(l_ds['table_name']) + whole(l_ds, 'link'), l_ds['rows_stored']
        for end in ('from', 'to'):
            l_cols = link_columns(content, end)
            found = _side_numbers(conn, l_table, tables[end], l_cols, cols[end], l_rows, form)
            raw = _side_numbers(conn, l_table, tables[end], l_cols, cols[end], l_rows)
            named_by = _side_numbers(conn, tables[end], l_table, cols[end], l_cols, datasets[end]['rows_stored'], form)   # the objects that no link row names
            sides[end] = {**named(end), **_side(found, raw, l_rows), 'link_column': columns_text(l_cols), 'unlinked': named_by['unmatched'],
                          'fanout': {'keys': found['fan_keys'], 'source_rows': found['source_rows'], 'extra_rows': found['extra_rows'], 'samples': found['fan_samples']}}
            if record:
                ids.append(record_result(conn, f'{relation_id(content["english_name"])}:{end}', l_ds['id'], 'relation_match', found['missing_sql'], l_rows, found['unmatched'], found['empty'],
                                         {'distinct_keys': found['unmatched_keys'], 'keys': found['samples'], 'if_trimmed': found['near']}, 'failed' if found['unmatched'] else 'passed'))
        both, neither, filled = _link_both(conn, l_table, tables, {e: link_columns(content, e) for e in ('from', 'to')}, cols, form)
        f, t = sides['from'], sides['to']
        numbers = {'rows': l_rows, 'matched': both, 'unmatched': filled - both, 'fan_keys': f['fanout']['keys'] + t['fanout']['keys'],
                   'extra_rows': f['fanout']['extra_rows'] + t['fanout']['extra_rows'], 'many_repeats': 0,
                   'from_matched': f['matched'], 'from_unmatched': f['unmatched'], 'from_unlinked': f['unlinked'],
                   'to_matched': t['matched'], 'to_unmatched': t['unmatched'], 'to_unlinked': t['unlinked'], 'neither': neither}
        link_out = {'dataset': l_ds['name'], 'version': l_ds['version'], 'rows': l_rows, 'neither': neither, 'empty': l_rows - filled}
        used = {datasets['from']['name']: datasets['from']['version'], datasets['to']['name']: datasets['to']['version'], l_ds['name']: l_ds['version']}
    else:
        for end, other in (('from', 'to'), ('to', 'from')):
            rows = datasets[end]['rows_stored']
            found = _side_numbers(conn, tables[end], tables[other], cols[end], cols[other], rows, form)
            raw = _side_numbers(conn, tables[end], tables[other], cols[end], cols[other], rows)
            sides[end] = {**named(end), **_side(found, raw, rows), 'other': types[other]['name']}
            if record:
                ids.append(record_result(conn, f'{relation_id(content["english_name"])}:{end}', datasets[end]['id'], 'relation_match', found['missing_sql'], rows, found['unmatched'], found['empty'],
                                         {'distinct_keys': found['unmatched_keys'], 'keys': found['samples'], 'if_trimmed': found['near']}, 'failed' if found['unmatched'] else 'passed'))
        f, t = sides['from'], sides['to']
        pairs = _pair_count(conn, tables, cols, form)
        numbers = {'rows': f['rows'] + t['rows'], 'matched': f['matched'] + t['matched'], 'unmatched': f['unmatched'] + t['unmatched'], 'fan_keys': 0, 'extra_rows': 0, 'many_repeats': 0,
                   'from_matched': f['matched'], 'from_unmatched': f['unmatched'], 'to_matched': t['matched'], 'to_unmatched': t['unmatched'], 'pairs': pairs}
        link_out = None
        used = {datasets['from']['name']: datasets['from']['version'], datasets['to']['name']: datasets['to']['version']}
    if not examples:
        for side in sides.values():
            side['samples'] = []
    return {'problems': [], 'numbers': numbers, 'signature': list(numbers.values()), 'warnings': _many_warnings(content, types, cols), 'check_ids': ids,
            'cardinality': 'many_to_many', 'sides': sides, **({'link': link_out} if link_out else {}), 'datasets': used}


def _many_warnings(content: dict, types: dict, cols: dict) -> list[str]:
    """Through a link, each side's columns should be that type's key: a query walks the relation only then."""
    if not content.get('link'):
        return []
    return [tr(f'“{types[e]["name"]}”的主键是{" + ".join(f"“{k}”" for k in types[e]["key"])}，链接表对的是“{columns_text(cols[e])}”：问答只沿对上整个主键的关系走',
               f'The key of "{types[e]["name"]}" is {" + ".join(types[e]["key"])}, but the link table names "{columns_text(cols[e])}": questions only follow a relation that names the whole key')
            for e in ('from', 'to') if set(cols[e]) != set(types[e]['key'])]


def _link_both(conn, l_table: str, tables: dict, l_cols: dict, cols: dict, form: str) -> tuple[int, int, int]:
    """(link rows whose two ends are both found, link rows filled on both ends that find neither, link rows filled on both ends). Each type's keys go into a
    temporary table with an index first, so the cost follows the rows."""
    names = {'from': 'rel_from_keys', 'to': 'rel_to_keys'}
    try:
        for end in ('from', 'to'):
            ks = [f'k{i}' for i in range(len(cols[end]))]
            conn.execute(f'DROP TABLE IF EXISTS temp.{names[end]}')
            conn.execute(f'CREATE TEMP TABLE {names[end]} AS SELECT DISTINCT {", ".join(f"{form}({_quote(c)}) AS {k}" for c, k in zip(cols[end], ks))} '
                         f'FROM {tables[end]} o WHERE {_all_filled("o", cols[end])}')
            conn.execute(f'CREATE INDEX temp.{names[end]}_k ON {names[end]}({", ".join(ks)})')
        hit = {end: f'EXISTS (SELECT 1 FROM temp.{names[end]} x WHERE ' + ' AND '.join(f'x.k{i} = {form}(l.{_quote(c)})' for i, c in enumerate(l_cols[end])) + ')'
               for end in ('from', 'to')}
        filled = f'{_all_filled("l", l_cols["from"])} AND {_all_filled("l", l_cols["to"])}'
        row = conn.execute(f'SELECT COUNT(*), COALESCE(SUM({hit["from"]} AND {hit["to"]}), 0), COALESCE(SUM(NOT {hit["from"]} AND NOT {hit["to"]}), 0) '
                           f'FROM {l_table} l WHERE {filled}').fetchone()
        return row[1], row[2], row[0]
    finally:
        for name in names.values():
            conn.execute(f'DROP TABLE IF EXISTS temp.{name}')


def shared_pairs(conn, content: dict, reader) -> int | None:
    """How many pairs a many-to-many relation on a shared key makes over the rows this reader may read (reader_rows.Reader: each table read under their own
    limit, with its marker; a reader no rule limits counts every row); None when a dataset is gone. Whether a question may walk it is decided on this
    (workspace_questions._walk_problem): a count over every row would refuse a row-limited person for rows they may not read. A dataset version's table is
    never changed once imported, so the count is kept per version of each side and the reader's limit on it, as query_sql.KEY_CHECKS keeps a key check."""
    rows = {e: element_row(conn, type_id(content[e])) for e in ('from', 'to')}
    if any(r is None for r in rows.values()):
        return None
    ds = {e: current_dataset(conn, _content(r)['dataset']) for e, r in rows.items()}
    if any(d is None for d in ds.values()):
        return None
    from ontology_poc_generator import query_sql
    cols = {e: key_columns(content, e) for e in ('from', 'to')}
    form = key_form(conn)
    cache = ('pairs', *((d['id'], d['file_sha256'], d['imported_at'], d['table_name'], reader.limit(conn, d['name']).key, tuple(cols[e])) for e, d in ds.items()), form)

    def count() -> int:
        rules = {e: reader_rows.where(conn, d, reader, [c[1] for c in conn.execute(f'PRAGMA main.table_info({_quote(d["table_name"])})')], _quote)
                 for e, d in ds.items()}
        return _pair_count(conn, {e: _quote(d['table_name']) for e, d in ds.items()}, cols, form, rules, tidied=True)   # blank keys dropped as _shared_pairs drops them
    return query_sql.key_check(conn, cache, count)


def _pair_count(conn, tables: dict, cols: dict, form: str, rules: dict | None = None, tidied: bool = False) -> int:
    """How many pairs of rows a join on the shared key makes: for each key both sides have, the rows of one side times the rows of the other. `rules`: each
    side's (condition, params) from reader_rows.where, to count over a reader's rows only. `tidied`: a key part is blank when it is blank in the form keys
    are matched in (a cell of spaces is), as workspace_questions._shared_pairs drops it; else when the stored cell is (the relation check's numbers)."""
    rules = rules or {}
    filled = lambda end: (' AND '.join(f"NULLIF({form}(t.{_quote(c)}), '') IS NOT NULL" for c in cols[end]) if tidied else _all_filled('t', cols[end]))
    grouped = lambda end: (f'SELECT {", ".join(f"{form}({_quote(c)}) AS k{i}" for i, c in enumerate(cols[end]))}, COUNT(*) AS n FROM {tables[end]} t '
                           f'WHERE {filled(end)}{f" AND {rules[end][0]}" if end in rules else ""} '
                           f'GROUP BY {", ".join(f"{form}({_quote(c)})" for c in cols[end])}')   # by the key itself: GROUP BY k0 would read a column called k0
    on = ' AND '.join(f'a.k{i} = b.k{i}' for i in range(len(cols['from'])))
    params = [*(rules['from'][1] if 'from' in rules else ()), *(rules['to'][1] if 'to' in rules else ())]
    return conn.execute(f'SELECT COALESCE(SUM(a.n * b.n), 0) FROM ({grouped("from")}) a JOIN ({grouped("to")}) b ON {on}', params).fetchone()[0]


# --- the pairs a relation joins ------------------------------------------------------------------------------------------------------------------

def _version_table(conn, name: str, version) -> str | None:
    """The table that holds this version of a dataset, when it is still stored."""
    row = conn.execute('SELECT table_name FROM dataset WHERE name = ? AND version = ?', (name, version)).fetchone()
    if row is None or not conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (row[0],)).fetchone():
        return None
    return row[0]


def _whole(table: str) -> str:
    """A dataset table read whole for the team's check of a relation (_pairing: its standing after a write), with reader_rows' marker."""
    return f'{_quote(table)} {reader_rows.whole_marker({"table_name": table}, "integrity")}'


def _pairing(conn, content: dict, versions: dict, objects: bool = False) -> dict | None:
    """The object pairs this relation joins on these dataset versions ({name: version}): a set of (the from object's key, the to object's key), each key as it is
    matched (key_form). For one to many and one to one, a row of each type whose relation columns agree; through a link, the two objects a link row names; on a
    shared key, the two objects whose shared columns agree. With objects, also {end: every key of that type on that version}. None when a version or a column is
    not there to read; {'over': MAX_PAIRING} when there are more than MAX_PAIRING pairs (or objects) to compare. Each type's keys go into a temporary table with an index first, so the
    cost follows the rows."""
    types = {}
    for end in ('from', 'to'):
        row = element_row(conn, type_id(content[end]))
        if row is None:
            return None
        types[end] = _content(row)
    link = content.get('link')
    tables = {end: _version_table(conn, types[end]['dataset'], versions.get(types[end]['dataset'])) for end in ('from', 'to')}
    l_table = _version_table(conn, link['dataset'], versions.get(link['dataset'])) if link else None
    if None in tables.values() or (link and l_table is None):
        return None
    needed = [(tables[end], [*types[end]['key'], *key_columns(content, end)]) for end in ('from', 'to')] + ([(l_table, [*link_columns(content, 'from'), *link_columns(content, 'to')])] if link else [])
    for table, cols in needed:
        have = {r[1] for r in conn.execute(f'PRAGMA table_info({_quote(table)})')}
        if not set(cols) <= have:
            return None
    form = key_form(conn)
    keys = {end: types[end]['key'] for end in ('from', 'to')}
    names = {'from': 'rel_pair_from', 'to': 'rel_pair_to'}
    try:
        for end in ('from', 'to'):
            cols = key_columns(content, end)
            conn.execute(f'DROP TABLE IF EXISTS temp.{names[end]}')
            conn.execute(f'CREATE TEMP TABLE {names[end]} AS SELECT DISTINCT '
                         + ', '.join([*(f'{form}({_quote(c)}) AS p{i}' for i, c in enumerate(keys[end])), *(f'{form}({_quote(c)}) AS k{i}' for i, c in enumerate(cols))])
                         + f' FROM {_whole(tables[end])} t WHERE {_all_filled("t", cols)}')
            conn.execute(f'CREATE INDEX temp.{names[end]}_k ON {names[end]}({", ".join(f"k{i}" for i in range(len(cols)))})')
        picked = ', '.join([*(f'f.p{i}' for i in range(len(keys['from']))), *(f't.p{i}' for i in range(len(keys['to'])))])
        if link:
            on = {end: ' AND '.join(f'{alias}.k{i} = {form}(l.{_quote(c)})' for i, c in enumerate(link_columns(content, end))) for end, alias in (('from', 'f'), ('to', 't'))}
            sql = (f'SELECT DISTINCT {picked} FROM {_whole(l_table)} l JOIN temp.{names["from"]} f ON {on["from"]} JOIN temp.{names["to"]} t ON {on["to"]} '
                   f'WHERE {_all_filled("l", link_columns(content, "from"))} AND {_all_filled("l", link_columns(content, "to"))}')
        else:
            on = ' AND '.join(f'f.k{i} = t.k{i}' for i in range(len(key_columns(content, 'from'))))
            sql = f'SELECT DISTINCT {picked} FROM temp.{names["from"]} f JOIN temp.{names["to"]} t ON {on}'
        rows = conn.execute(f'{sql} LIMIT {MAX_PAIRING + 1}').fetchall()
    finally:
        for name in names.values():
            conn.execute(f'DROP TABLE IF EXISTS temp.{name}')
    if len(rows) > MAX_PAIRING:
        return {'over': MAX_PAIRING}
    n = len(keys['from'])
    out = {'pairs': {(tuple(r[:n]), tuple(r[n:])) for r in rows}}
    if objects:
        out['objects'] = {}
        for end in ('from', 'to'):
            found = conn.execute(f'SELECT DISTINCT {", ".join(f"{form}({_quote(c)})" for c in keys[end])} FROM {_whole(tables[end])} LIMIT {MAX_PAIRING + 1}').fetchall()
            if len(found) > MAX_PAIRING:
                return {'over': MAX_PAIRING}
            out['objects'][end] = {tuple(r) for r in found}
    return out


def _pairing_problems(conn, content: dict, was: dict, now_versions: dict) -> list[str]:
    """After a new version with the counts as they were: whether the relation still joins the same objects, comparing the pairs on the versions it was confirmed
    on (kept, was['datasets']) with the pairs on the current ones. Two keys swapped between rows leave every count the same and change every answer that walks
    the relation. A pair that is gone while both of its objects are still there, or a new pair between two objects that were both there, sends it back; pairs
    that came or went with their objects follow the counts (a fully connected relation that grew stays confirmed). Nothing new is stored. When the pairs cannot
    be compared it goes back: unknown is not unchanged."""
    then = _pairing(conn, content, was.get('datasets') or {}, objects=True)
    now = _pairing(conn, content, now_versions, objects=True) if then is not None and 'over' not in then else then
    if then is None or now is None:
        return [tr('确认时的那一版数据已经不在了，没法比较它连起来的对，要重新确认',
                   'A dataset version it was confirmed on is no longer there, so the pairs it joins cannot be compared and it needs confirming again')]
    if 'over' in then or 'over' in now:
        return [tr(f'它连起来的对太多（超过 {MAX_PAIRING} 对），没法比较，要重新确认', f'Too many pairs to compare (more than {MAX_PAIRING}), so it needs confirming again')]
    added, removed = now['pairs'] - then['pairs'], then['pairs'] - now['pairs']
    moved = any(a in now['objects']['from'] and b in now['objects']['to'] for a, b in removed) \
        or any(a in then['objects']['from'] and b in then['objects']['to'] for a, b in added)
    if not moved:
        return []
    return [tr(f'它连起来的行变了（多了 {len(added)} 对，少了 {len(removed)} 对）', f'The rows it pairs changed ({len(added)} pairs added, {len(removed)} removed)')]


def evidence_lines(result: dict) -> list[dict]:
    """What a person reads before confirming, as sentences: [{'ok', 'text'}]."""
    if result['problems']:
        return [{'ok': False, 'text': p} for p in result['problems']]
    if result.get('sides'):
        return _many_lines(result)
    n, many, one = result['numbers'], result['many'], result['one']
    lines = [{'ok': n['unmatched'] == 0 and n['matched'] == n['rows'], 'text': tr(f'{many["dataset"]} 第 {many["version"]} 版的 {n["rows"]} 行里，{n["matched"]} 行用“{many["column"]}”连上了 {one["dataset"]} 的“{one["column"]}”', f'Of the {n["rows"]} rows in {many["dataset"]} version {many["version"]}, {n["matched"]} connected through "{many["column"]}" to "{one["column"]}" in {one["dataset"]}')}]
    if n['unmatched']:
        keys = tr('、', ', ').join(s['key'] for s in result['samples'])
        etc = tr(f' 等 {result["unmatched_keys"]} 个编号', f' and {result["unmatched_keys"] - len(result["samples"])} more keys') if result['unmatched_keys'] > len(result['samples']) else ''
        lines.append({'ok': False, 'strong': True,   # the rows that belong to nobody are what a person confirming this has to see first: they are in no statistic through the relation
                      'text': tr(f'{n["unmatched"]} 行{many["name"]}找不到{one["name"]}', f'{n["unmatched"]} {many["name"]} rows have no {one["name"]}') + (tr(f'：{keys}{etc}', f': {keys}{etc}') if keys else '')
                              + (tr(f'；其中 {result["if_trimmed"]} 行去掉空格、忽略大小写后能对上', f'; {result["if_trimmed"]} of them would match once spaces and letter case are ignored') if result['if_trimmed'] else '')})
    if result['empty']:
        lines.append({'ok': False, 'text': tr(f'{result["empty"]} 行的“{many["column"]}”是空的，没有连任何{one["name"]}', f'{result["empty"]} rows have an empty "{many["column"]}" and connect to no {one["name"]}')})
    f = result['fanout']
    lines += [{'ok': False, 'text': text} for text in (_fanout_line(result), _repeat_line(result)) if text]
    if not f['keys'] and not n['many_repeats']:
        lines.append({'ok': True, 'text': tr(f'{one["dataset"]} 里“{one["column"]}”没有重复，一个{many["name"]}只会连上一个{one["name"]}', f'"{one["column"]}" in {one["dataset"]} has no repeats, so one {many["name"]} connects to only one {one["name"]}')})
    lines += [{'ok': False, 'text': tr(f'提醒：{w}', f'Note: {w}')} for w in result.get('warnings', [])]
    return lines


def _many_lines(result: dict) -> list[dict]:
    """The lines of a many-to-many check: one block per side, then the link rows that find neither end, or the pairs a shared key makes."""
    lines, link = [], result.get('link')
    for end in ('from', 'to'):
        s = result['sides'][end]
        if link:
            head = tr(f'{link["dataset"]} 第 {link["version"]} 版的 {s["rows"]} 行里，{s["matched"]} 行用“{s["link_column"]}”连上了 {s["dataset"]} 的“{s["column"]}”（{s["name"]}）',
                      f'Of the {s["rows"]} rows in {link["dataset"]} version {link["version"]}, {s["matched"]} connected through "{s["link_column"]}" to "{s["column"]}" in {s["dataset"]} ({s["name"]})')
        else:
            head = tr(f'{s["dataset"]} 第 {s["version"]} 版的 {s["rows"]} 行里，{s["matched"]} 行在{s["other"]}里找到了一样的“{s["column"]}”',
                      f'Of the {s["rows"]} rows in {s["dataset"]} version {s["version"]}, {s["matched"]} found the same "{s["column"]}" in {s["other"]}')
        lines.append({'ok': s['unmatched'] == 0 and s['empty'] == 0, 'text': head})
        if s['unmatched']:
            keys = tr('、', ', ').join(k['key'] for k in s['samples'])
            lines.append({'ok': False, 'strong': True, 'text': tr(f'{s["unmatched"]} 行对不上{s["name"]}', f'{s["unmatched"]} rows find no {s["name"]}') + (tr(f'：{keys}', f': {keys}') if keys else '')
                          + (tr(f'；其中 {s["if_trimmed"]} 行去掉空格、忽略大小写后能对上，没有连上', f'; {s["if_trimmed"]} of them would match once spaces and letter case are ignored, and are not joined') if s['if_trimmed'] else '')})
        if s['respelled']:
            lines.append({'ok': True, 'text': tr(f'{s["respelled"]} 行是按主键的读法（去掉首尾空格、数字按数值）才对上的', f'{s["respelled"]} rows matched only once read as keys are read (outer spaces trimmed, numbers by value)')})
        if s['empty']:
            lines.append({'ok': False, 'text': tr(f'{s["empty"]} 行的“{s.get("link_column", s["column"])}”是空的', f'{s["empty"]} rows have an empty "{s.get("link_column", s["column"])}"')})
        if s.get('unlinked'):
            lines.append({'ok': True, 'text': tr(f'{s["unlinked"]} 个{s["name"]}没有出现在 {link["dataset"]} 里', f'{s["unlinked"]} {s["name"]} objects appear in no row of {link["dataset"]}')})
        fan = s.get('fanout') or {}
        if fan.get('keys'):
            lines.append({'ok': False, 'text': tr(f'{s["dataset"]} 里“{s["column"]}”有 {fan["keys"]} 个值重复：链接表的一行会连上几个{s["name"]}', f'"{s["column"]}" in {s["dataset"]} has {fan["keys"]} repeated values: one link row reaches several {s["name"]} objects')})
    if link and link['neither']:
        lines.append({'ok': False, 'text': tr(f'{link["dataset"]} 里有 {link["neither"]} 行两头都对不上', f'{link["neither"]} rows of {link["dataset"]} find neither end')})
    if not link:
        lines.append({'ok': True, 'text': tr(f'两边按“{result["sides"]["from"]["column"]}”连起来，一共 {result["numbers"]["pairs"]} 对', f'Joined on "{result["sides"]["from"]["column"]}", the two sides make {result["numbers"]["pairs"]} pairs')})
    lines.append({'ok': True, 'text': tr('多对多：按一边分组再求和或计数时，一个对象会落进几个组，各组加起来比总数多', 'Many to many: a sum or count grouped by one side puts an object in several groups, so the groups add up to more than the total')})
    return lines


def _fanout_line(result: dict) -> str | None:
    """The keys that repeat on the one side, in words; None when none does."""
    f, one = result['fanout'], result['one']
    if not f['keys']:
        return None
    keys = tr('、', ', ').join(tr(f'{s["key"]}（{s["rows"]} 次）', f'{s["key"]} ({s["rows"]} times)') for s in f['samples'])
    head = tr(f'{one["dataset"]} 里“{one["column"]}”有 {f["keys"]} 个值重复{f"：{keys}" if keys else ""}', f'"{one["column"]}" in {one["dataset"]} has {f["keys"]} repeated value{"" if f["keys"] == 1 else "s"}{f": {keys}" if keys else ""}')
    if not f['extra_rows']:
        return tr(f'{head}；现在没有行连上它们，但以后连上就会多出行，按{one["name"]}汇总会重复算', f'{head}; no rows connect to them now, but any that do later will add rows, and totals by {one["name"]} will count twice')
    return tr(f'{head}；连上它们的 {f["source_rows"]} 行会多出 {f["extra_rows"]} 行，按{one["name"]}汇总会重复算', f'{head}; the {f["source_rows"]} rows that connect to them gain {f["extra_rows"]} extra rows, and totals by {one["name"]} will count twice')


def _repeat_line(result: dict) -> str | None:
    """For one-to-one: the values of the many side that appear more than once; None when none does."""
    n, many = result['numbers'], result['many']
    return tr(f'一对一不成立：{many["dataset"]} 里“{many["column"]}”有 {n["many_repeats"]} 个值出现了不止一次', f'One to one does not hold: "{many["column"]}" in {many["dataset"]} has {n["many_repeats"]} values that appear more than once') if n['many_repeats'] else None


def cardinality_false(result: dict) -> list[str]:
    """What makes the declared cardinality untrue on today's data, in words: rows that a join would multiply (extra_rows on the one side), or for one-to-one a
    value that repeats on the many side. Keys that repeat with no row connected to them are a warning in the lines, not this."""
    if result.get('sides'):   # many to many: only a key that repeats on a type's side, under a link row, makes it untrue (a shared key repeats by design)
        return [tr(f'{s["dataset"]} 里“{s["column"]}”有 {s["fanout"]["keys"]} 个值重复，链接表的 {s["fanout"]["source_rows"]} 行会多出 {s["fanout"]["extra_rows"]} 行',
                   f'"{s["column"]}" in {s["dataset"]} has {s["fanout"]["keys"]} repeated values, and the {s["fanout"]["source_rows"]} link rows that name them gain {s["fanout"]["extra_rows"]} extra rows')
                for s in result['sides'].values() if (s.get('fanout') or {}).get('extra_rows')]
    return [text for text in (_fanout_line(result) if result['numbers']['extra_rows'] else None, _repeat_line(result)) if text]


def counts_only(result: dict) -> dict:
    """The check as a viewer reads it: the counts, and none of the rows or keys behind them (no unmatched rows, fan-out rows or samples)."""
    if result['problems']:
        return result
    if result.get('sides'):
        return {**result, 'sides': {e: {**s, 'samples': [], **({'fanout': {**s['fanout'], 'samples': []}} if 'fanout' in s else {})} for e, s in result['sides'].items()}, 'counts_only': True}
    nothing = {'columns': [], 'rows': []}
    return {**result, 'samples': [], 'unmatched_rows': nothing, 'fanout': {**result['fanout'], 'samples': [], 'rows': nothing}, 'counts_only': True}


def _describe(numbers: dict, many: str, one: str) -> str:
    if 'from_matched' in numbers:   # many to many: each side
        return tr(f'{many} {numbers["from_matched"]} 行、{one} {numbers["to_matched"]} 行对上，共 {numbers["rows"]} 行里 {numbers["matched"]} 行两头都对上',
                  f'{numbers["from_matched"]} rows for {many} and {numbers["to_matched"]} for {one} matched, {numbers["matched"]} of {numbers["rows"]} rows on both ends')
    return tr(f'{numbers["matched"]} / {numbers["rows"]} 行连上{one}，{numbers["fan_keys"]} 个重复的{one}键', f'{numbers["matched"]} / {numbers["rows"]} rows connect to {one}, {numbers["fan_keys"]} repeated {one} keys')


def _fully_connected(numbers: dict) -> bool:
    """Every row of the many side finds the one side (none empty, none unmatched), and no key repeats on either side. A table with no rows connects nothing."""
    return (numbers['rows'] > 0 and numbers['matched'] == numbers['rows'] and not numbers['unmatched'] and not numbers['fan_keys']
            and not numbers.get('many_repeats'))


def relation_problems(conn, row: dict) -> list[str]:
    """For a confirmed relation, after a dataset moved: what is different now, in words. Empty when the connected rows are the same as when it was confirmed, and
    when it was fully connected then and still is (_fully_connected): rows came or went, and what the person stood behind, every row finding exactly one, holds."""
    content = _content(row)
    result = check_relation(conn, content)
    if result['problems']:
        return result['problems']
    was = json.loads(row['anchors_json'])
    if content['cardinality'] == 'many_to_many':   # what it relates can change with every count the same (D24: sending back too often is safe)
        link = content.get('link')
        if link and was['datasets'].get(link['dataset']) != result['datasets'].get(link['dataset']):
            return [tr(f'链接表 {link["dataset"]} 有了第 {result["datasets"].get(link["dataset"])} 版：它的行就是这个关系连起来的对，要重新确认',
                       f'The link table {link["dataset"]} has version {result["datasets"].get(link["dataset"])}: its rows are the pairs this relation relates, so it needs confirming again')]
        if not link and result['numbers'].get('pairs') != was['numbers'].get('pairs'):
            return [tr(f'按共有的键连出的对从 {was["numbers"].get("pairs")} 对变成了 {result["numbers"]["pairs"]} 对', f'The pairs the shared key makes went from {was["numbers"].get("pairs")} to {result["numbers"]["pairs"]}')]
    if result['numbers'] == was['numbers'] or (_fully_connected(was['numbers']) and _fully_connected(result['numbers'])):   # numbers by name: the anchors are stored with their keys sorted
        return _pairing_problems(conn, content, was, result['datasets'])   # the counts hold: are the pairs the ones it was confirmed on
    many, one = (result['many'], result['one']) if 'many' in result else ({'name': result['sides']['from']['name']}, {'name': result['sides']['to']['name']})
    moved = tr('、', ', ').join(tr(f'{name} 第 {v} 版', f'{name} version {v}') for name, v in result['datasets'].items() if was['datasets'].get(name) != v)
    return [tr(f'{moved}之后，连接的行变了：确认时 {_describe(was["numbers"], many["name"], one["name"])}，现在 {_describe(result["numbers"], many["name"], one["name"])}', f'After {moved}, the connected rows changed: when confirmed, {_describe(was["numbers"], many["name"], one["name"])}; now, {_describe(result["numbers"], many["name"], one["name"])}')]


# --- the definition a person writes -------------------------------------------------------------------------------------------------------------

def check_definition(conn, payload: dict, user: dict | None, english_name: str | None = None) -> dict:
    """The content of a relation as a person wrote it: names, the two types (which this person may see), a cardinality that is offered, and a column of
    each type's dataset. TypeRefused says what is wrong."""
    english = payload.get('english_name') if english_name is None else english_name
    if not isinstance(english, str) or not ENGLISH_NAME.fullmatch(english):
        raise TypeRefused(tr('英文名只能用字母、数字和下划线，字母开头，最多 40 个字符', 'The English name may use only letters, digits and underscores, must start with a letter, and is at most 40 characters'))
    if english.casefold() == 'new':
        raise TypeRefused(tr('英文名不能叫 new：页面的“新建”用了这个地址', 'The English name cannot be "new": the New page uses that address'))
    name = _text(payload.get('name'), tr('名称', 'The name'), MAX_NAME, field='name')
    description = _text(payload.get('description') or '', tr('说明', 'The description'), MAX_DESCRIPTION, required=False, prose=True, field='description')
    for end in ('from', 'to'):
        row = element_row(conn, type_id(str(payload.get(end))))
        if row is None or not _visible(conn, row, user):
            raise TypeRefused(tr(f'没有“{payload.get(end)}”这个对象类型', f'There is no object type "{payload.get(end)}"'), 404)
        if hidden_columns(conn, row['element_id'], user):
            raise TypeRefused(kept_columns(), 403)
    if payload.get('cardinality') not in CARDINALITY:
        raise TypeRefused(tr('基数要选多对一、一对多、一对一或多对多', 'Pick many to one, one to many, one to one or many to many for the cardinality'))
    pair = _column_pair(payload.get('from_column'), payload.get('to_column'))
    content = {'name': name, 'english_name': english, 'description': description, 'from': payload['from'], 'to': payload['to'], 'cardinality': payload['cardinality'],
               'from_column': pair[0], 'to_column': pair[1]}
    reverse = _reverse_name(payload.get('reverse_name'))
    if reverse:   # stored only when there is one: a relation without it reads as it always did
        content['reverse_name'] = reverse
    default = payload.get('link_default')
    if default not in (None, ''):   # stored only when there is one: a relation without it behaves as it always did
        if default not in LINK_DEFAULTS:   # a list or a number is no member of the tuple either
            raise TypeRefused(tr('没有关联对象时的默认处理只有 inner（只留有关联的）和 kept（都留下并数出）', 'The default for objects with no linked object is inner (keep only those with one) or kept (keep all and count them)'))
        content['link_default'] = default
    link = payload.get('link')
    if link is not None:
        if payload['cardinality'] != 'many_to_many':
            raise TypeRefused(tr('只有多对多才经过链接表', 'Only a many-to-many relation goes through a link table'))
        if not isinstance(link, dict) or not isinstance(link.get('dataset'), str) or not link['dataset']:
            raise TypeRefused(tr('链接表要写明是哪个数据集（link.dataset）', 'Name the link table\'s dataset (link.dataset)'))
        if current_dataset(conn, link['dataset']) is None or dataset_hidden(conn, link['dataset'], user):
            raise TypeRefused(tr(f'没有“{link["dataset"]}”这个数据集', f'There is no dataset "{link["dataset"]}"'), 404)
        sides = [_column_pair(link.get(f'{end}_column'), content[f'{end}_column']) for end in ('from', 'to')]   # each of the link's columns pairs with one of its type's
        content['link'] = {'dataset': link['dataset'], 'from_column': sides[0][0], 'to_column': sides[1][0]}
    problems = check_relation(conn, content, record=False)['problems']
    if problems:
        raise TypeRefused(tr('；', '; ').join(problems), 409)
    return content


def _reverse_name(value) -> str:
    """The reverse name as a person wrote it, trimmed; '' for none. Checked as a name is (1 line, at most MAX_NAME characters) and as a person's words that may
    reach a prompt are: no control or invisible character, nothing like a marker line (marker_text.marker_found). TypeRefused (400) says what is wrong."""
    if value is None:
        return ''
    if not isinstance(value, str):
        raise TypeRefused(tr('反向名称要写成文字', 'The reverse name must be text'))
    text = _text(value, tr('反向名称', 'The reverse name'), MAX_NAME, required=False, field='reverse_name')
    if any(unicodedata.category(c).startswith('C') for c in text) or _invisible(text):
        raise TypeRefused(tr('反向名称里不能有控制字符或看不见的字符', 'The reverse name may not hold control or invisible characters'))
    found = marker_found(text)
    if found == '-----':
        raise TypeRefused(tr('反向名称里不能有像标记行的写法：五个以上连着的 - 或 =', 'The reverse name may not hold anything like a marker line: five or more dashes or equals signs in a row'))
    if found:
        raise TypeRefused(tr(f'反向名称里有标记行的字「{found}」，请换个说法', f'The reverse name holds the marker line\'s words "{found}": reword it'))
    return text


def _column_pair(a, b) -> tuple:
    """Two ends' columns as stored: each one column, or a list of 2 to MAX_PAIRS columns of the same length (pairs in order). A list of one is one column.
    TypeRefused says what is wrong."""
    def one(value):
        if isinstance(value, str) and value:
            return [value]
        if isinstance(value, list) and value and all(isinstance(c, str) and c for c in value):
            return value
        raise TypeRefused(tr('两边各要选一列', 'Pick one column on each side'))
    a, b = one(a), one(b)
    if len(a) != len(b):
        raise TypeRefused(tr('两边的列要一样多，一列对一列', 'Pick the same number of columns on each side, one for one'))
    if len(a) > MAX_PAIRS:
        raise TypeRefused(tr(f'一个关系最多连 {MAX_PAIRS} 对列', f'A relation joins on at most {MAX_PAIRS} column pairs'))
    if len(set(a)) != len(a) or len(set(b)) != len(b):
        raise TypeRefused(tr('同一边的一列只能用一次', 'Use a column only once on each side'))
    return (a[0], b[0]) if len(a) == 1 else (list(a), list(b))


def preview_relation(conn, payload: dict, user: dict | None) -> dict:
    """How many rows would connect for a relation not yet saved: the same check a save runs, on the rows this person may read, kept nowhere. Names are not needed.
    TypeRefused says what is wrong (a type that is not theirs, a column that is not there)."""
    content = check_definition(conn, {**payload, 'english_name': 'preview', 'name': tr('预览', 'Preview')}, user)
    result = check_relation(conn, content, record=False, user=user)
    n = result['numbers']
    if result.get('sides'):   # many to many: each side's counts, the link's
        return {'rows': n['rows'], 'matched': n['matched'], 'unmatched': n['unmatched'], 'empty': n['rows'] - n['matched'] - n['unmatched'], 'samples': [],
                'many_name': result['sides']['from']['name'], 'one_name': result['sides']['to']['name'], 'fan_keys': n['fan_keys'], 'cardinality_holds': not cardinality_false(result),
                'sides': {e: {k: s[k] for k in ('name', 'rows', 'matched', 'unmatched', 'empty', 'if_trimmed', 'respelled', 'samples', 'unlinked', 'other') if k in s} for e, s in result['sides'].items()},
                **({'link': result['link']} if result.get('link') else {})}
    return {'rows': n['rows'], 'matched': n['matched'], 'unmatched': n['unmatched'], 'empty': result['empty'], 'samples': result['samples'],
            'many_name': result['many']['name'], 'one_name': result['one']['name'], 'fan_keys': result['fanout']['keys'], 'cardinality_holds': not cardinality_false(result)}


def check_names_free(conn, content: dict, old: dict | None = None) -> None:
    """The English name, the name and the reverse name are free: no other relation has them (ignoring case, in any spelling that reads the same: name_text.twin) as its
    English name, name or reverse name, and the reverse name is not the relation's own name. A refusal names only what this person wrote. What the old definition (`old`,
    an update) holds in a field is not asked again in that field."""
    mine = relation_id(content['english_name'])
    reverse = content.get('reverse_name')
    new_name, new_reverse = not (old and old.get('name') == content['name']), not (old and old.get('reverse_name') == reverse)
    if reverse and (new_name or new_reverse) and twin(reverse, [content['name']]) is not None:
        raise TypeRefused(tr('反向名称和名称一样：从另一头读要换个说法', 'The reverse name is the same as the name: say how it reads from the other end'), 409)
    for element_id, other in conn.execute("SELECT element_id, content_json FROM element_state WHERE element_id LIKE 'relation:%'"):
        if element_id == mine:
            continue
        if element_id.casefold() == mine.casefold():
            raise TypeRefused(tr(f'英文名“{content["english_name"]}”和已有的“{element_id[len(RELATION_PREFIX):]}”只差大小写', f'The English name "{content["english_name"]}" differs from the existing "{element_id[len(RELATION_PREFIX):]}" only in case'), 409)
        theirs = json.loads(other)
        if new_name and twin(content['name'], [theirs['name']]) is not None:
            raise TypeRefused(tr(f'已经有叫“{content["name"]}”的关系', f'There is already a relation named "{content["name"]}"'), 409)
        taken = [n for n in (theirs['name'], theirs.get('reverse_name')) if n]
        for said, new in ((content['name'], new_name), (reverse, new_reverse)):
            if said and new and twin(said, taken) is not None:
                raise TypeRefused(tr(f'已经有关系叫“{said}”（名称或反向名称）', f'Another relation is already called "{said}" (as its name or reverse name)'), 409)


def reset_reasons(old: dict, new: dict) -> list[str]:
    """What changed that a confirmation was about: the two types, the cardinality, the key columns. Names and the description are not on the list."""
    names = {'from': tr('起点类型', 'the start type'), 'to': tr('终点类型', 'the end type'), 'cardinality': tr('基数', 'the cardinality'), 'from_column': tr('起点的列', 'the start column'), 'to_column': tr('终点的列', 'the end column'),
             'link': tr('链接表', 'the link table')}
    return [label for key, label in names.items() if old.get(key) != new.get(key)]


def _evidence(result: dict) -> str:
    return ','.join([*(f'check_result:{i}' for i in result['check_ids']), *(f'dataset:{n}@v{v}' for n, v in result['datasets'].items())])


def _reads(content: dict, result: dict) -> list[str]:
    return [type_id(content['from']), type_id(content['to']), *(f'dataset:{n}' for n in result['datasets'])]


def _change(content: dict, result: dict, who: str | None) -> tuple:
    anchors = {'numbers': result['numbers'], 'datasets': result['datasets']}
    return (relation_id(content['english_name']), 'checked', _evidence(result), who, content, anchors, who)


def create_relation(conn, payload: dict, who: str | None, user: dict | None) -> dict:
    """Put a relation forward (state checked, the person its proposer): the check runs on the full data now and is kept. Returns {'id', 'numbers', 'warnings'}
    as this person may read them (_as_read)."""
    content = check_definition(conn, payload, user)
    if element_row(conn, relation_id(content['english_name'])):
        raise TypeRefused(tr(f'已经有英文名“{content["english_name"]}”的关系', f'There is already a relation with the English name "{content["english_name"]}"'), 409)
    check_names_free(conn, content)
    result = check_relation(conn, content)
    write_elements(conn, [_change(content, result, who)], {relation_id(content['english_name']): _reads(content, result)})
    told = _as_read(conn, content, result, user)
    return {'id': content['english_name'], 'numbers': told.get('numbers'), 'warnings': told.get('warnings', [])}


def _as_read(conn, content: dict, result: dict, user: dict | None) -> dict:
    """The check as this person may read it. What is kept is counted over every row (what a confirmation stands on); a person a row rule limits on either end
    is answered the same check over the rows they may read (check_relation with user), never the whole data's counts or whether a key repeats in it: else a
    value they guess could be tested against rows they may not read."""
    if any(restriction(conn, type_id(content[e]), user) is not None for e in ('from', 'to')):
        return check_relation(conn, content, record=False, user=user)
    return result


def update_relation(conn, payload: dict, who: str | None, user: dict | None) -> dict:
    """{id, version, ...the fields of create}: a change to the endpoints, cardinality or columns puts it forward again as this person's (and what reads it
    moves to needs_look); so does saving a draft that was sent back; names and the description keep the state (on one that waits; a confirmed one is put forward again by any change of what it says, whoever makes it: object_types.edit_sends_back). 409 when the version has moved."""
    row = element_row(conn, relation_id(str(payload.get('id'))))
    if row is None or not _relation_visible(conn, row, user):
        raise TypeRefused(tr('没有这个关系', 'There is no such relation'), 404)
    if payload.get('version') != row['version']:
        raise TypeRefused(tr('这个关系在你打开之后被改了，请刷新后再改', 'This relation was changed after you opened it. Refresh and edit again'), 409)
    old = _content(row)
    said = _keep_unsaid_definition(keep_unsaid(payload, old), old)
    with keeping(old):   # a name or text it already holds is not refused again by a newer rule
        content = check_definition(conn, said, user, old['english_name'])
    check_names_free(conn, content, old)
    reset = reset_reasons(old, content) or edit_sends_back(row, user, (old['name'], old['description'], old.get('link_default')) != (content['name'], content['description'], content.get('link_default')))   # a default changes what answers say: a confirmed relation is put forward again for another person to confirm
    if reset or row['state'] in ('proposed', 'rejected'):
        result = check_relation(conn, content)
        after = (lambda c: _flag_readers(c, row['element_id'], tr(f'它用的“{old["name"]}”关系改了{tr("、", ", ").join(reset)}，要重新确认', f'The relation "{old["name"]}" it uses changed ({", ".join(reset)}) and needs confirming again'), [])) if reset and row['state'] == 'confirmed' else None
        write_elements(conn, [_change(content, result, who)], {row['element_id']: _reads(content, result)}, {row['element_id']: row['version']}, after)
        warnings = _as_read(conn, content, result, user).get('warnings', [])
        if old.get('link_default') != content.get('link_default'):   # the log says what was set, beside the line of the relation put forward again
            conn.execute('BEGIN IMMEDIATE')
            log_line(conn, who or tr('未署名', 'unsigned'), row['element_id'], 'link_default_set', before={'link_default': old.get('link_default')}, after={'link_default': content.get('link_default'), 'state': element_row(conn, row['element_id'])['state']})
            conn.execute('COMMIT')
    else:
        warnings = []
        if (old['name'], old['description']) != (content['name'], content['description']):
            _edit_names(conn, row, content, who)
        if old.get('reverse_name') != content.get('reverse_name'):
            _edit_reverse(conn, row['element_id'], content.get('reverse_name'), who)
        if old.get('link_default') != content.get('link_default'):
            _edit_default(conn, row['element_id'], content.get('link_default'), who)
    return {'id': old['english_name'], 'state': element_row(conn, row['element_id'])['state'], 'reset': reset, 'warnings': warnings}


SHAPE = ('from', 'to', 'cardinality', 'from_column', 'to_column')


def _keep_unsaid_definition(payload: dict, old: dict) -> dict:
    """An edit keeps what it does not say: the name, the reverse name, each part of the shape (the two types, the cardinality, the columns) and, when it says
    nothing of the shape, the link table. A field sent empty is a change (an empty reverse name takes it away)."""
    out = {**{k: old[k] for k in ('name', *SHAPE) if k in old and k not in payload}, **payload}
    if 'reverse_name' not in payload:
        out['reverse_name'] = old.get('reverse_name')
    if 'link_default' not in payload:
        out['link_default'] = old.get('link_default')
    if 'link' not in payload and old.get('link') and not any(k in payload for k in SHAPE):
        out['link'] = old['link']
    return out


def _edit_reverse(conn, element_id: str, reverse: str | None, who: str | None) -> None:
    """A new reverse name (None takes it away) written over the definition as it stands: the state stays (a confirmed relation stays confirmed), nothing that
    reads it moves, and the person is not counted among those who changed what a confirmation is about (the record of who changed it is kept as it was, for the
    content as it now stands). The log says who and what."""
    conn.execute('BEGIN IMMEDIATE')
    try:
        state, text, changed = conn.execute('SELECT state, content_json, changed_json FROM element_state WHERE element_id = ?', (element_id,)).fetchone()
        content = json.loads(text)
        before = content.get('reverse_name')
        content.pop('reverse_name', None)
        if reverse:
            content['reverse_name'] = reverse
        new = json.dumps(content, ensure_ascii=False, sort_keys=True)
        record = parse_record(changed)
        if record is not None and record.get('of') == fingerprint(text):   # a record that described the content still describes it: only the reverse name moved
            changed = json.dumps({**record, 'of': fingerprint(new)}, ensure_ascii=False, sort_keys=True)
        conn.execute('UPDATE element_state SET content_json = ?, changed_json = ?, version = version + 1 WHERE element_id = ?', (new, changed, element_id))
        log_line(conn, who or tr('未署名', 'unsigned'), element_id, 'reverse_named', before={'reverse_name': before}, after={'reverse_name': reverse, 'state': state})
        conn.execute('COMMIT')
    except BaseException:
        conn.execute('ROLLBACK')
        raise


def _edit_default(conn, element_id: str, default: str | None, who: str | None) -> None:
    """A new default for objects with no linked object (None takes it away) on a relation that waits to be confirmed: the state stays and the log says who and what.
    (On a confirmed one the edit puts it forward again instead: update_relation.)"""
    conn.execute('BEGIN IMMEDIATE')
    try:
        state, text = conn.execute('SELECT state, content_json FROM element_state WHERE element_id = ?', (element_id,)).fetchone()
        content = json.loads(text)
        before = content.get('link_default')
        content.pop('link_default', None)
        if default:
            content['link_default'] = default
        conn.execute('UPDATE element_state SET content_json = ?, version = version + 1 WHERE element_id = ?', (json.dumps(content, ensure_ascii=False, sort_keys=True), element_id))
        log_line(conn, who or tr('未署名', 'unsigned'), element_id, 'link_default_set', before={'link_default': before}, after={'link_default': default, 'state': state})
        conn.execute('COMMIT')
    except BaseException:
        conn.execute('ROLLBACK')
        raise


def confirm_relation(conn, payload: dict, who: str | None, user: dict | None) -> dict:
    """{id, version, seen}: confirm what the person looked at. `seen` is the `signature` of the detail they read (the six counts); the check runs again on the
    data as it is and the confirmation is refused (409) when the counts are not those: the data moved after they looked. Both endpoint types must be confirmed."""
    row = element_row(conn, relation_id(str(payload.get('id'))))
    if row is None or not _relation_visible(conn, row, user):
        raise TypeRefused(tr('没有这个关系', 'There is no such relation'), 404)
    refuse_if_limited(conn, row, user)
    if payload.get('version') != row['version']:
        raise TypeRefused(tr('确认要带上你看到的那一版；它在你看过之后被改了，请刷新后重新看一遍', 'Confirming needs the version you saw; it was changed after you looked, so refresh and look again'), 409)
    if row['state'] == 'confirmed':
        raise TypeRefused(tr('已经确认过了', 'Already confirmed'), 409)
    if row['state'] == 'rejected':
        raise TypeRefused(tr('已经被退回了：要先按退回的理由改，再重新提出', 'It was sent back: change it as the reason says, then put it forward again'), 409)
    if not isinstance(payload.get('seen'), list):
        raise TypeRefused(tr('确认要带上你看到的连接行数（seen）', 'Confirming needs the connected row counts you saw (seen)'))
    content = _content(row)
    unconfirmed = [_content(r)['name'] for r in (element_row(conn, type_id(content[e])) for e in ('from', 'to')) if r['state'] != 'confirmed']
    if unconfirmed:
        raise TypeRefused(tr(f'关系要连接的对象类型都确认之后才能确认：“{"”、“".join(unconfirmed)}”还没有确认', f'A relation can be confirmed only after the object types it connects are confirmed: {", ".join(unconfirmed)} not confirmed yet'), 409)
    result = check_relation(conn, content)
    if result['problems']:
        raise TypeRefused(tr(f'按现在的数据过不了检查，不能确认：{tr("；", "; ").join(result["problems"])}', f'It fails the checks on the current data and cannot be confirmed: {"; ".join(result["problems"])}'), 409)
    if payload['seen'] != result['signature']:
        raise TypeRefused(tr('数据在你看过之后变了，连接的行数和你看到的不一样，请刷新后重新看一遍', 'The data changed after you looked, and the connected row counts are not what you saw. Refresh and look again'), 409)
    false = cardinality_false(result)
    if false:   # saving such a relation is allowed (the evidence is what a person comes to read); standing behind it is not
        raise TypeRefused(tr(f'按现在的数据，{CARDINALITY[content["cardinality"]]}不成立，不能确认：{tr("；", "; ").join(false)}', f'On the current data, {CARDINALITY[content["cardinality"]]} does not hold, so it cannot be confirmed: {"; ".join(false)}'), 409)
    write_confirmation(conn, row['element_id'], content, _evidence(result), who, {'numbers': result['numbers'], 'datasets': result['datasets']}, result['datasets'],
                       row['version'], _reads(content, result))   # what it reads is taken from its two types as they are now
    return {'state': 'confirmed'}


# --- what the pages read ------------------------------------------------------------------------------------------------------------------------

def _relation_visible(conn, row: dict, user: dict | None) -> bool:
    """A relation is seen by those who may see both of its types (a viewer also needs it, and so them, to be confirmed)."""
    content = _content(row)
    if user is not None and user['role'] == 'viewer' and row['state'] != 'confirmed':
        return False
    return all((r := element_row(conn, type_id(content[e]))) is not None and _visible(conn, r, user) for e in ('from', 'to')) \
        and not reads_hidden(conn, row['element_id'], user, content) \
        and not (content.get('link') and dataset_hidden(conn, content['link']['dataset'], user))   # a join column, or the link table, kept from them


def relation_view(conn, row: dict, user: dict | None) -> dict:
    """The state of a relation for a page: _state_view, and that a relation whose endpoint types are not confirmed cannot be confirmed yet."""
    content = _content(row)
    state = _state_view(conn, row, user)
    waiting_on = [{'id': content[e], 'name': _content(r)['name'], 'state': r['state']} for e in ('from', 'to') if (r := element_row(conn, type_id(content[e]))) and r['state'] != 'confirmed']
    return {**state, 'can_confirm': state['can_confirm'] and not waiting_on, 'waiting_on': waiting_on}


def _type_names(conn, content: dict) -> dict:
    return {e: _content(element_row(conn, type_id(content[e])))['name'] for e in ('from', 'to') if element_row(conn, type_id(content[e]))}


def list_relations(conn, user: dict | None) -> list[dict]:
    """Every relation this person may see, by English name, with the connected rows as they are now."""
    out = []
    for element_id, in conn.execute("SELECT element_id FROM element_state WHERE element_id LIKE 'relation:%' ORDER BY element_id").fetchall():
        row = element_row(conn, element_id)
        if not _relation_visible(conn, row, user):
            continue
        content = _content(row)
        result = check_relation(conn, content, record=False, user=user)
        names = _type_names(conn, content)
        out.append({'id': content['english_name'], 'name': content['name'], **({'reverse_name': content['reverse_name']} if content.get('reverse_name') else {}),
                    'from': content['from'], 'to': content['to'], 'from_name': names.get('from'), 'to_name': names.get('to'),
                    'cardinality': content['cardinality'], **({'link': content['link']} if content.get('link') else {}), **({'link_default': content['link_default']} if content.get('link_default') else {}),
                    'numbers': result.get('numbers'), 'problems': result['problems'], **relation_view(conn, row, user)})
    return out


def relation_detail(conn, english_name: str, user: dict | None) -> dict:
    row = element_row(conn, relation_id(english_name))
    if row is None or not _relation_visible(conn, row, user):
        raise TypeRefused(tr('没有这个关系', 'There is no such relation'), 404)
    content = _content(row)
    result = check_relation(conn, content, record=False, user=user)
    anchors = json.loads(row['anchors_json']) if row['anchors_json'] else None
    if anchors and any(restriction(conn, type_id(content[e]), user) is not None for e in ('from', 'to')):
        # a row rule limits this person: the numbers kept at confirmation count every row. They get the same check on the rows they may see (check_relation with
        # user, above) while the data is the data it was confirmed on, and nothing once a dataset has moved since (those rows are not recounted).
        same = not result['problems'] and result['datasets'] == anchors.get('datasets')
        anchors = {**anchors, 'numbers': result['numbers']} if same else None
    if user is not None and user['role'] == 'viewer':   # a viewer reads the counts; the rows and keys behind them are data
        result = counts_only(result)
    names = _type_names(conn, content)
    return {'id': content['english_name'], 'name': content['name'], **({'reverse_name': content['reverse_name']} if content.get('reverse_name') else {}),
            'description': content['description'], 'from': content['from'], 'to': content['to'],
            'from_name': names.get('from'), 'to_name': names.get('to'), 'cardinality': content['cardinality'], 'from_column': content['from_column'], 'to_column': content['to_column'],
            **({'link': content['link']} if content.get('link') else {}), **({'link_default': content['link_default']} if content.get('link_default') else {}), 'check': result, 'lines': evidence_lines(result), 'anchored': anchors, **relation_view(conn, row, user)}


def relation_columns(conn, user: dict | None) -> list[dict]:
    """For the form: each type this person may see with the columns of its dataset (and its key), so the key pair can be picked."""
    out = []
    for element_id, in conn.execute("SELECT element_id FROM element_state WHERE element_id LIKE 'objtype:%' ORDER BY element_id").fetchall():
        row = element_row(conn, element_id)
        if not _visible(conn, row, user) or hidden_columns(conn, element_id, user):   # a type with a column kept from them: no relation of theirs to define on it
            continue
        content = _content(row)
        dataset = current_dataset(conn, content['dataset'])
        if dataset:
            out.append({'id': content['english_name'], 'name': content['name'], 'dataset': content['dataset'], 'key': content['key'], 'state': row['state'],
                        'columns': [{'name': n, 'type': c['type']} for n, c in dataset_columns(conn, dataset['id']).items()]})
    return out


def link_datasets(conn, user: dict | None) -> list[dict]:
    """For the form: the datasets a many-to-many relation can go through (the current version of each this person may see), with their columns."""
    out = []
    for (name,) in conn.execute('SELECT d.name FROM dataset d JOIN current_dataset c ON c.dataset_id = d.id ORDER BY d.name').fetchall():
        if dataset_hidden(conn, name, user):
            continue
        dataset = current_dataset(conn, name)
        out.append({'name': name, 'columns': [{'name': n, 'type': c['type']} for n, c in dataset_columns(conn, dataset['id']).items()]})
    return out


def relation_log(conn, english_name: str, user: dict | None) -> list[dict]:
    relation_detail_row = element_row(conn, relation_id(english_name))
    if relation_detail_row is None or not _relation_visible(conn, relation_detail_row, user):
        raise TypeRefused(tr('没有这个关系', 'There is no such relation'), 404)
    return log_entries(conn, [relation_id(english_name)], user)   # a reason that quotes whole-data counts is not read to a person a row rule limits
