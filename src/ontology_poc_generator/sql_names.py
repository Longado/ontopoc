"""Names generated SQL uses beside a person's columns. An upload may call a column anything (workspace_store._unique_names only renames case duplicates and
keeps the row number reachable), so a fixed name of ours could be one of theirs, and SQLite reads theirs: a bare name in GROUP BY, HAVING and WHERE is a column
of the table before an alias, and a column called rowid, _rowid_ or oid takes that name from the row's number."""
from __future__ import annotations

from ontology_poc_generator.lang import tr

ROW_NAMES = ('rowid', '_rowid_', 'oid')   # the names SQLite reads as a row's number, while no column of the table has them


class RowNamesTaken(ValueError):
    """A table whose columns hold all three row names: its rows' numbers have no name left to be read by."""


def free_name(name: str, taken) -> str:
    """`name`, or `name`_1, _2…, the first that no name in `taken` is, ignoring case as SQLite does: the name of a value a query adds beside a person's columns
    (a row number, a marker) and reads back by name."""
    used = {str(t).lower() for t in taken}
    return next(c for c in (name, *(f'{name}_{k}' for k in range(1, len(used) + 2))) if c.lower() not in used)


def row_name(columns) -> str:
    """The name to read a row's number by in a table with these columns: rowid, or _rowid_ or oid when a column has taken it (ignoring case). With all three
    taken, RowNamesTaken: an older upload can hold them all; one made now keeps a name free (workspace_store._unique_names)."""
    used = {str(c).lower() for c in columns}
    for name in ROW_NAMES:
        if name not in used:
            return name
    raise RowNamesTaken(tr('这张表的列里同时有 rowid、_rowid_ 和 oid，按行的顺序就读不出来了：请把其中一列改个名字再上传',
                           'This table has columns called rowid, _rowid_ and oid, so the order of its rows cannot be read: rename one of them and upload it again'))


def made_row_names(inputs, after, step: str) -> None:
    """Refuse a pipeline step (`step`: its words, which step and which operator) whose table's columns hold all three row names when none of the tables it read
    (`inputs`: the column names of each) did: the fix is a name in the pipeline, not a new upload. A table that came in with all three is left to row_name."""
    reads = [{str(c).lower() for c in cols} for cols in inputs]
    has = {str(c).lower() for c in after}
    if {*ROW_NAMES} <= has and not any({*ROW_NAMES} <= r for r in reads):
        made = [n for n in ROW_NAMES if not any(n in r for r in reads)]
        raise RowNamesTaken(tr(f'{step}：{"做出了列 " + "、".join(made) + "，" if made else ""}这一步的表里就同时有 rowid、_rowid_ 和 oid，按行的顺序就读不出来了：请给这一步做出或带过来的列换个名字',
                               f'{step}: {"it makes the column " + ", ".join(made) + ", so " if made else ""}its table has columns called rowid, _rowid_ and oid, and the order of its '
                               f'rows cannot be read: give a column this step makes or brings over another name'))


def table_row(conn, table: str) -> str:
    """row_name for a table (its name as it goes into SQL, quoted or not). A temporary table is looked up in temp alone: a pipeline's tables are, and reading the
    main file's schema there would take a read lock on it inside a run's transaction, which an upload or a confirm then waits on."""
    found = conn.execute(f'PRAGMA temp.table_info({table})').fetchall() or conn.execute(f'PRAGMA main.table_info({table})').fetchall()
    return row_name(r[1] for r in found)
