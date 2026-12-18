"""Turn an uploaded business table (CSV or Excel) into the source bundle the ontology builder reads."""
from __future__ import annotations

import csv
from datetime import date, datetime
import hashlib
import io
from pathlib import PurePath
import re
import unicodedata
import zipfile

from ontology_poc_generator.lang import tr
from ontology_poc_generator.name_text import header_refusal, key, kept_values, refusal
from ontology_poc_generator.sql_names import ROW_NAMES

MAX_BYTES = 10 * 1024 * 1024  # ponytail: whole file in memory; stream rows if customers bring bigger exports
MAX_UNPACKED = 50 * 1024 * 1024    # what an .xlsx may unpack to: a few hundred KB of zip can hold a sheet of a million rows
MAX_CELLS = 1_000_000              # cells read from one file, CSV or Excel: about 10 MB of ordinary rows; each kept cell costs memory
DEFAULT_PURPOSE = '描述这家公司的业务：有哪些对象（如客户、产品、订单）、它们之间怎样关联，让管理者的业务问题能在数据上回答。'
TABLE_SUFFIXES = ('.csv', '.xlsx')
FORMULA_LIST_LIMIT = 50   # formula cells read as their text that a reading names one by one; the count says how many in all
_FORMULA = re.compile(rb'<(?:\w+:)?f[\s>/]')   # a formula element in a sheet's XML


class SourceFileError(ValueError):
    """The uploaded file cannot be read as business data; the message is shown to the user."""


class TooManyCells(SourceFileError):
    """A CSV past its cell cap (_capped): a workspace upload whose setting allows more reads it a row at a time instead (workspace_datasets)."""


def not_utf8_text() -> str:
    return tr('CSV 文件不是 UTF-8 或 GBK 编码，请另存为 UTF-8 后再上传', 'The CSV file is not in UTF-8 or GBK; save it as UTF-8 and upload it again')


def too_many_cells_text(cap: int) -> str:
    return tr(f'这个 CSV 文件超过 {cap:,} 个单元格，读不完：请拆成几个文件，或只留要用的列', f'This CSV file has more than {cap:,} cells and cannot be read: split it into several files, or keep only the columns you need')


def not_a_table_text(suffix: str) -> str:
    return tr(f'数据表只支持 {" / ".join(TABLE_SUFFIXES)}，不支持 {suffix or "无扩展名"} 文件', f'A data table can only be {" / ".join(TABLE_SUFFIXES)}, not a {suffix or "no-extension"} file')


def csv_error_text(exc) -> str:
    return tr(f'无法作为 CSV 读取（可能有单元格超过 {csv.field_size_limit()} 个字符，或引号没有配对）：{exc}',
              f'Cannot be read as CSV (a cell may be longer than {csv.field_size_limit()} characters, or a quote is not closed): {exc}')


def no_rows_text() -> str:
    return tr('文件里没有数据行：第一行应是表头，下面是数据', 'The file has no data rows: the first row should be the header, with data below it')


def _cell(value) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date().isoformat() if value.time() == datetime.min.time() else value.isoformat(timespec='seconds')
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    text = str(value).strip()
    return text or None


def _headers(row) -> list[str]:
    labels = [_cell(cell) for cell in row]
    labels = [(label.lstrip('\ufeff').strip() or None) if label is not None else None for label in labels]   # a byte-order mark a program left in front of the first header
    for i, label in enumerate(labels, start=1):   # a header is a name: one that reads otherwise than it is stored (U+202E) is refused; a line break, CR or tab in it
        # (Excel wraps long headers) is what the file wrote and is let through
        if label is not None and (code := header_refusal(label)):
            raise SourceFileError(refusal(tr(f'第 {i} 列的表头', f'The header of column {i}'), code))
    held = kept_values('column')   # the columns of the dataset an upload updates, as it holds them (workspace_datasets._held)
    labels = [label if label is None or label in held else unicodedata.normalize('NFC', label) for label in labels]   # a header is kept NFC, as the file wrote it otherwise; a held one as it is held
    held_keys = {key(h) for h in held}
    kept: set[int] = set()   # a column the dataset holds keeps its exact name, whatever else in the file reads like it: its rules are on that spelling (the key is for new names only)
    for i, label in enumerate(labels, start=1):
        if label is not None and label in held and label not in {labels[k - 1] for k in kept}:
            kept.add(i)
    owners = {}
    for i in sorted(kept):
        owners.setdefault(key(labels[i - 1]), i)
    for i, label in enumerate(labels, start=1):
        if label is not None:
            owners.setdefault(key(label), i)   # reserve the first spelling, even if a generated name would appear earlier
    names = []
    next_suffix = {}
    for i, label in enumerate(labels, start=1):
        name = label or f'列{i}'
        if i in kept:
            names.append(name)
            continue
        same = key(name)
        third = same in ROW_NAMES and {*ROW_NAMES} - {same} <= {key(n) for n in names}   # the third of rowid, _rowid_, oid: one is kept for the row's number
        if owners.get(same, i) != i or third:
            suffix = next_suffix.get(same, 2)
            owner = labels[owners[same] - 1] if same in owners else None
            while key(f'{name}_{suffix}') in owners or (key(f'{name}_{suffix}') in held_keys and owner not in held):   # a suffix is a held column's name only when that column's base is held too (the same file again)
                suffix += 1
            next_suffix[same] = suffix + 1
            name = f'{name}_{suffix}'
        owners[key(name)] = i
        names.append(name)
    return names


def pulled_names(columns, held=()) -> list[str]:
    """The names a pull's columns are stored under, in the order the pull gives them: each NFC (one a dataset holds as it holds it), and a column whose key is an
    earlier column's gets _2, _3 as a file's header does, so two spellings of one name never overwrite each other. A column named twice with the same spelling is
    still one (the later cell's), as before."""
    held = set(held)
    spellings = list(dict.fromkeys(columns))
    nfc = {c: c if c in held or not isinstance(c, str) else unicodedata.normalize('NFC', c) for c in spellings}
    owners: dict = {}
    for c in (*(c for c in spellings if c in held), *spellings):
        owners.setdefault(key(nfc[c]) if isinstance(nfc[c], str) else nfc[c], c)
    made: dict = {}
    for c in spellings:
        name = nfc[c]
        if isinstance(name, str) and owners[key(name)] != c:
            suffix = 2
            while key(f'{name}_{suffix}') in owners:
                suffix += 1
            name = f'{name}_{suffix}'
            owners[key(name)] = c
        made[c] = name
    return [made[c] for c in columns]


def _width(row) -> int:
    return sum(_cell(c) is not None for c in row)


def _records(all_rows: list[list], formulas: dict | None = None, sheet: str | None = None, places: bool = False) -> tuple[list[dict], dict]:
    """Rows to records. Title lines above the real header (fewer filled cells than half the widest row) are skipped
    so exports that start with a report title still read their real header. The second value says what was read:
    'rows_read' (rows in the file apart from the header), 'dropped_rows' by reason ('blank', 'title') and the
    text of the 'skipped_rows' title lines; and, when the reading changed what the file wrote (read_changes), 'read_changes'.
    formulas: the formula cells of an Excel sheet, {(row index, column index): (formula, whether its last value was there)}; a cell with no value was put in
    as the formula's text, and read_changes says so ('formula_text', up to FORMULA_LIST_LIMIT, each {'sheet', 'row', 'column', 'cell', 'formula'}, and
    'formula_text_count'), and how many kept their value ('formula_values'). With places, 'row_numbers': the file's row (1 is the first) of each record, so
    a refusal can name it; the rest of the info is the same either way."""
    at = [i for i, r in enumerate(all_rows) if _width(r) > 0]
    rows = [all_rows[i] for i in at]
    if not rows:
        return [], {}
    start = _start(rows)
    skipped = [' '.join(str(_cell(c)) for c in r if _cell(c) is not None) for r in rows[:start]]
    header_row, data = rows[start], rows[start + 1:]
    width = max(len(r) for r in [header_row, *data])
    keep = [i for i in range(width) if (i < len(header_row) and _cell(header_row[i]) is not None)
            or any(i < len(r) and _cell(r[i]) is not None for r in data)]
    header = _headers([header_row[i] if i < len(header_row) else None for i in keep])
    records = [{name: _cell(row[i]) if i < len(row) else None for i, name in zip(keep, header)} for row in data]
    dropped = {'blank': len(all_rows) - len(rows), 'title': len(skipped)}
    changes = read_changes([header_row[i] if i < len(header_row) else None for i in keep], header, [[row[i] if i < len(row) else None for i in keep] for row in data])
    if formulas:
        changes.update(_formula_changes(formulas, dict(zip(keep, header)), sheet))
    return records, {'rows_read': len(all_rows) - 1, **({'dropped_rows': {k: n for k, n in dropped.items() if n}} if any(dropped.values()) else {}),
                     **({'skipped_rows': skipped} if skipped else {}), **({'read_changes': changes} if changes else {}),
                     **({'row_numbers': [i + 1 for i in at[start + 1:]]} if places else {})}


def _start(rows: list[list]) -> int:
    """Which of these rows (none blank) is the header: the first with at least half as many filled cells as the widest of the first ten; the rows above it
    are title lines."""
    widest = max(_width(r) for r in rows[:10])
    needed = max(2, (widest + 1) // 2) if widest >= 2 else 1
    return next(i for i, r in enumerate(rows) if _width(r) >= needed)


def header_at(all_rows: list[list]) -> int | None:
    """The index in all_rows of the row _records reads as the header (title lines and blank rows above it skipped); None when every row is blank."""
    at = [i for i, r in enumerate(all_rows) if _width(r) > 0]
    return at[_start([all_rows[i] for i in at])] if at else None


def _column_letter(index: int) -> str:
    """0 -> A, 26 -> AA: the column as Excel names it."""
    letters = ''
    index += 1
    while index:
        index, rest = divmod(index - 1, 26)
        letters = chr(65 + rest) + letters
    return letters


def _formula_changes(formulas: dict, names: dict, sheet: str | None) -> dict:
    """What read_changes says of an Excel sheet's formula cells (see _records)."""
    as_text = sorted((r, c, f) for (r, c), (f, had_value) in formulas.items() if not had_value)
    valued = sum(1 for _, had_value in formulas.values() if had_value)
    out: dict = {}
    if as_text:
        out['formula_text'] = [{'sheet': sheet, 'row': r + 1, 'column': names.get(c, _column_letter(c)), 'cell': f'{_column_letter(c)}{r + 1}', 'formula': f}
                               for r, c, f in as_text[:FORMULA_LIST_LIMIT]]
        out['formula_text_count'] = len(as_text)
    if valued:
        out['formula_values'] = valued
    return out


def read_changes(labels: list, names: list[str], cells: list[list]) -> dict:
    """What reading a table changed of what the file wrote, so the person is told instead of finding out later: 'renamed_headers' (a header taken by another
    column of the same name apart from case, or the third of rowid, _rowid_ and oid, read as name_N: [{'written', 'stored'}]), 'trimmed_headers' and 'trimmed_cells' (spaces at the ends are taken off: the headers
    [{'written', 'stored'}], and {column: how many cells}), and 'trimmed_together' (a column in which two values the file wrote apart are one value once
    trimmed, K1 and 'K1 ': [{'column', 'stored', 'written': [the spellings]}], the first of each column). Empty when nothing changed."""
    out: dict = {}
    for label, name in zip(labels, names):
        written = None if label is None else str(label)
        if _cell(label) is not None and _cell(label) != name:
            out.setdefault('renamed_headers', []).append({'written': _cell(label), 'stored': name})
        if isinstance(label, str) and label.strip() and label != label.strip():
            out.setdefault('trimmed_headers', []).append({'written': written, 'stored': label.strip()})
    for at, name in enumerate(names):
        texts = [c for c in (row[at] for row in cells) if isinstance(c, str) and c.strip()]
        trimmed = sum(1 for c in texts if c != c.strip())
        if not trimmed:
            continue
        out.setdefault('trimmed_cells', {})[name] = trimmed
        spellings: dict[str, list[str]] = {}
        for c in texts:
            if c not in spellings.setdefault(c.strip(), []):
                spellings[c.strip()].append(c)
        together = next((v for v, ways in spellings.items() if len(ways) > 1), None)
        if together is not None:
            out.setdefault('trimmed_together', []).append({'column': name, 'stored': together, 'written': spellings[together]})
    return out


def _decode(data: bytes) -> str:
    for encoding in ('utf-8-sig', 'gb18030'):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise SourceFileError(not_utf8_text())


def _capped(rows, cap: int | None = None) -> list[list]:
    """The rows of a CSV, refused in words past `cap` cells (MAX_CELLS when not given)."""
    cap = MAX_CELLS if cap is None else cap
    out, cells = [], 0
    for r in rows:
        cells += max(len(r), 1)   # an empty line costs a row
        if cells > cap:
            raise TooManyCells(too_many_cells_text(cap))
        out.append(r)
    return out


def data_cells(all_rows: list[list]) -> int:
    """The cells of a CSV's rows below its header (header_at), as _capped counts a line: what a workspace upload's cell setting (ONTOPOC_UPLOAD_MAX_CELLS)
    holds. The header and the title and blank lines above it are not counted."""
    at = header_at(all_rows)
    return 0 if at is None else sum(max(len(r), 1) for r in all_rows[at + 1:])


def data_cells_in(data: bytes) -> int:
    """data_cells of a CSV file's bytes, read a row at a time: only the first rows that are not blank are kept, to find the header as _start finds it."""
    cells, kept, above = 0, [], None
    for r in csv.reader(io.StringIO(_decode(data))):
        cells += max(len(r), 1)
        if above is None and _width(r) > 0:
            kept.append((r, cells))
            if len(kept) == 10:
                above = kept[_start([row for row, _ in kept])][1]
    if above is None:
        above = kept[_start([row for row, _ in kept])][1] if kept else cells
    return cells - above


def whole_read_cap_text(cap: int) -> str:
    """A CSV read whole (company_sources.MAX_CELLS on every line, its header included) refused by that count while its data rows fit the cell setting."""
    return tr(f'这个 CSV 文件连同表头和它上面的行超过 {cap:,} 个单元格，这是整个读入的文件最多能有的，虽然数据行本身没有超过设置：请拆成几个文件，或只留要用的列',
              f'This CSV file has more than {cap:,} cells counting its header and any lines above it, the most a file read whole may hold, though its data rows '
              'alone are within the setting: split it into several files, or keep only the columns you need')


def _formula_text(value) -> str:
    text = getattr(value, 'text', None) or str(value)   # an array formula is an object that holds its text
    return text if text.startswith('=') else '=' + text


def _read_xlsx(data: bytes, places: bool = False) -> dict[str, tuple[list[dict], dict]]:
    """Each sheet's records, as _records reads them. A cell's value is what Excel last worked out (data_only); a formula cell with no such value (a file
    written by a program that does not calculate) is read as the formula's text, never as an empty cell, and _records reports it. A formula whose saved result is
    empty text (t="str", which Excel writes only once it has calculated) has a value: it stays empty."""
    import openpyxl
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            unpacked = sum(i.file_size for i in archive.infolist())
            if unpacked <= MAX_UNPACKED:
                has_formulas = any(_FORMULA.search(archive.read(i)) for i in archive.infolist()
                                   if i.filename.startswith('xl/worksheets/') and i.filename.endswith('.xml'))
    except (zipfile.BadZipFile, OSError, ValueError) as exc:
        raise SourceFileError(f'无法作为 Excel（.xlsx）读取：{exc}') from None
    if unpacked > MAX_UNPACKED:
        raise SourceFileError(f'这个 Excel 文件解压后有 {unpacked // 1024 // 1024} MB，上限 {MAX_UNPACKED // 1024 // 1024} MB：请另存为 CSV 或拆成几个文件')
    try:
        book = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        written = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=False) if has_formulas else None   # the same cells as written: formulas as formulas
    except (zipfile.BadZipFile, KeyError, OSError, ValueError) as exc:
        raise SourceFileError(f'无法作为 Excel（.xlsx）读取：{exc}') from None
    try:
        cells, sheets = 0, {}
        for at, sheet in enumerate(book.worksheets):
            rows, formulas = [], {}
            as_written = written.worksheets[at].iter_rows() if written is not None else None
            for r in sheet.iter_rows(values_only=as_written is None):   # with formulas, the cells: a saved empty text and no saved value are both None
                cells += max(len(r), 1)
                if cells > MAX_CELLS:
                    raise SourceFileError(f'这个 Excel 文件超过 {MAX_CELLS:,} 个单元格，读不完：请拆成几个文件，或只留要用的列')
                if as_written is None:
                    rows.append(list(r))
                    continue
                row = [getattr(c, 'value', None) for c in r]
                for i, cell in enumerate(next(as_written, ())):
                    if getattr(cell, 'data_type', None) == 'f' and i < len(row):
                        formula = _formula_text(cell.value)
                        saved = row[i] is not None or getattr(r[i], 'data_type', None) in ('s', 'str')   # 'str': a saved text result, empty here
                        formulas[(len(rows), i)] = (formula, saved)
                        if not saved:
                            row[i] = formula
                rows.append(row)
            sheets[sheet.title] = _records(rows, formulas, sheet.title, places)
        return sheets
    finally:
        book.close()
        if written is not None:
            written.close()


def _sheets(filename: str, data: bytes, places: bool = False, cells: int | None = None, data_cap: int | None = None) -> dict:
    """One uploaded table file to its sheets; a CSV is one sheet named after the file. A CSV is refused past `cells` lines' cells (_capped: every line, the
    header included, as always) and, with `data_cap`, past that many cells below its header (data_cells)."""
    suffix = PurePath(filename).suffix.lower()
    if suffix not in TABLE_SUFFIXES:
        raise SourceFileError(not_a_table_text(suffix))
    if not data:
        raise SourceFileError(tr('文件是空的', 'The file is empty'))
    if suffix == '.csv':
        try:
            rows = _capped(csv.reader(io.StringIO(_decode(data))), cells)
            if data_cap is not None and data_cells(rows) > data_cap:
                raise TooManyCells(too_many_cells_text(data_cap))
            return {PurePath(filename).stem: _records(rows, places=places)}
        except csv.Error as exc:   # a cell longer than the reader allows, a stray quote that runs to the end of the file
            raise SourceFileError(csv_error_text(exc)) from None
    return _read_xlsx(data, places)


def _bundle(sources: dict, file: dict, purpose: str | None) -> dict:
    if not sources:
        raise SourceFileError(no_rows_text())
    return {
        'schema': 'company_source_bundle.v1',
        'decision': (purpose or '').strip() or DEFAULT_PURPOSE,
        'file': file,
        'sources': sources,
    }


def load_table_file(filename: str, data: bytes, purpose: str | None = None, places: bool = False, cells: int | None = None, data_cap: int | None = None) -> dict:
    """One table file as a source bundle; with places each sheet also carries 'row_numbers' (see _records), for the workspace's upload to name a row. `cells`:
    a CSV's cap on every line's cells, when not MAX_CELLS; `data_cap`: its cap on the cells below its header (a workspace upload's cell setting)."""
    if len(data) > MAX_BYTES:
        raise SourceFileError(f'文件太大（{len(data) // 1024 // 1024} MB），上限 {MAX_BYTES // 1024 // 1024} MB')
    sources = {name: {'records': records, 'requests': [], **info}
               for name, (records, info) in _sheets(filename, data, places, cells, data_cap).items() if records}
    return _bundle(sources, {'name': PurePath(filename).name, 'kind': 'table', 'sha256': hashlib.sha256(data).hexdigest()}, purpose)


def load_table_files(files: list[tuple[str, bytes]], purpose: str | None = None) -> dict:
    """Several tables uploaded together, read as one set so the model can see how they relate. A table keeps its own
    name; only a real collision inside this batch gets the file's name added, because that name is what later runs
    match a confirmed ontology by."""
    if not files:
        raise SourceFileError('没有选择文件')
    if len(files) == 1:
        return load_table_file(files[0][0], files[0][1], purpose)
    total = sum(len(data) for _, data in files)
    if total > MAX_BYTES:
        raise SourceFileError(f'这些文件一共 {total // 1024 // 1024} MB，上限 {MAX_BYTES // 1024 // 1024} MB，请分批上传')
    sources: dict = {}
    for filename, data in files:
        try:
            sheets = _sheets(filename, data)
        except SourceFileError as exc:
            raise SourceFileError(f'{PurePath(filename).name}：{exc}') from None
        for name, (records, info) in sheets.items():
            if not records:
                continue
            key = name
            if key in sources:
                stem = PurePath(filename).stem
                named = f'{name}（{stem}）'
                key = named if stem != name and named not in sources else next(
                    f'{name}（{n}）' for n in range(2, 99) if f'{name}（{n}）' not in sources)
            sources[key] = {'records': records, 'requests': [], **info}
    digests = sorted(hashlib.sha256(data).hexdigest() for _, data in files)
    file = {'name': '、'.join(PurePath(f).name for f, _ in files)[:200], 'kind': 'table',
            'sha256': hashlib.sha256(''.join(digests).encode()).hexdigest(),
            'files': [{'name': PurePath(f).name, 'sha256': hashlib.sha256(d).hexdigest()} for f, d in files]}
    return _bundle(sources, file, purpose)
