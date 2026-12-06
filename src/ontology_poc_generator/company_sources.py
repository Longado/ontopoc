"""Turn an uploaded business table (CSV or Excel) into the source bundle the ontology builder reads."""
from __future__ import annotations

import csv
from datetime import date, datetime
import hashlib
import io
from pathlib import PurePath
import zipfile

MAX_BYTES = 10 * 1024 * 1024  # ponytail: whole file in memory; stream rows if customers bring bigger exports
MAX_UNPACKED = 50 * 1024 * 1024    # what an .xlsx may unpack to: a few hundred KB of zip can hold a sheet of a million rows
MAX_CELLS = 1_000_000              # cells read from one file, CSV or Excel: about 10 MB of ordinary rows; each kept cell costs memory
DEFAULT_PURPOSE = '描述这家公司的业务：有哪些对象（如客户、产品、订单）、它们之间怎样关联，让管理者的业务问题能在数据上回答。'
TABLE_SUFFIXES = ('.csv', '.xlsx')


class SourceFileError(ValueError):
    """The uploaded file cannot be read as business data; the message is shown to the user."""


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
    owners = {}
    for i, label in enumerate(labels, start=1):
        if label is not None:
            owners.setdefault(label.lower(), i)   # reserve the first spelling, even if a generated name would appear earlier
    names = []
    next_suffix = {}
    for i, label in enumerate(labels, start=1):
        name = label or f'列{i}'
        key = name.lower()
        if owners.get(key, i) != i:
            suffix = next_suffix.get(key, 2)
            while f'{key}_{suffix}' in owners:
                suffix += 1
            next_suffix[key] = suffix + 1
            name = f'{name}_{suffix}'
        owners[name.lower()] = i
        names.append(name)
    return names


def _width(row) -> int:
    return sum(_cell(c) is not None for c in row)


def _records(all_rows: list[list]) -> tuple[list[dict], dict]:
    """Rows to records. Title lines above the real header (fewer filled cells than half the widest row) are skipped
    so exports that start with a report title still read their real header. The second value says what was read:
    'rows_read' (rows in the file apart from the header), 'dropped_rows' by reason ('blank', 'title') and the
    text of the 'skipped_rows' title lines; and, when the reading changed what the file wrote (read_changes), 'read_changes'."""
    rows = [r for r in all_rows if _width(r) > 0]
    if not rows:
        return [], {}
    widest = max(_width(r) for r in rows[:10])
    needed = max(2, (widest + 1) // 2) if widest >= 2 else 1
    start = next(i for i, r in enumerate(rows) if _width(r) >= needed)
    skipped = [' '.join(str(_cell(c)) for c in r if _cell(c) is not None) for r in rows[:start]]
    header_row, data = rows[start], rows[start + 1:]
    width = max(len(r) for r in [header_row, *data])
    keep = [i for i in range(width) if (i < len(header_row) and _cell(header_row[i]) is not None)
            or any(i < len(r) and _cell(r[i]) is not None for r in data)]
    header = _headers([header_row[i] if i < len(header_row) else None for i in keep])
    records = [{name: _cell(row[i]) if i < len(row) else None for i, name in zip(keep, header)} for row in data]
    dropped = {'blank': len(all_rows) - len(rows), 'title': len(skipped)}
    changes = read_changes([header_row[i] if i < len(header_row) else None for i in keep], header, [[row[i] if i < len(row) else None for i in keep] for row in data])
    return records, {'rows_read': len(all_rows) - 1, **({'dropped_rows': {k: n for k, n in dropped.items() if n}} if any(dropped.values()) else {}),
                     **({'skipped_rows': skipped} if skipped else {}), **({'read_changes': changes} if changes else {})}


def read_changes(labels: list, names: list[str], cells: list[list]) -> dict:
    """What reading a table changed of what the file wrote, so the person is told instead of finding out later: 'renamed_headers' (a header taken by another
    column of the same name, read as name_N: [{'written', 'stored'}]), 'trimmed_headers' and 'trimmed_cells' (spaces at the ends are taken off: the headers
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
    raise SourceFileError('CSV 文件不是 UTF-8 或 GBK 编码，请另存为 UTF-8 后再上传')


def _capped(rows) -> list[list]:
    """The rows of a CSV, refused in words past MAX_CELLS cells."""
    out, cells = [], 0
    for r in rows:
        cells += max(len(r), 1)   # an empty line costs a row
        if cells > MAX_CELLS:
            raise SourceFileError(f'这个 CSV 文件超过 {MAX_CELLS:,} 个单元格，读不完：请拆成几个文件，或只留要用的列')
        out.append(r)
    return out


def _read_xlsx(data: bytes) -> dict[str, tuple[list[dict], dict]]:
    import openpyxl
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            unpacked = sum(i.file_size for i in archive.infolist())
    except (zipfile.BadZipFile, OSError, ValueError) as exc:
        raise SourceFileError(f'无法作为 Excel（.xlsx）读取：{exc}') from None
    if unpacked > MAX_UNPACKED:
        raise SourceFileError(f'这个 Excel 文件解压后有 {unpacked // 1024 // 1024} MB，上限 {MAX_UNPACKED // 1024 // 1024} MB：请另存为 CSV 或拆成几个文件')
    try:
        book = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except (zipfile.BadZipFile, KeyError, OSError, ValueError) as exc:
        raise SourceFileError(f'无法作为 Excel（.xlsx）读取：{exc}') from None
    try:
        cells, sheets = 0, {}
        for sheet in book.worksheets:
            rows = []
            for r in sheet.iter_rows(values_only=True):
                cells += max(len(r), 1)
                if cells > MAX_CELLS:
                    raise SourceFileError(f'这个 Excel 文件超过 {MAX_CELLS:,} 个单元格，读不完：请拆成几个文件，或只留要用的列')
                rows.append(list(r))
            sheets[sheet.title] = _records(rows)
        return sheets
    finally:
        book.close()


def _sheets(filename: str, data: bytes) -> dict:
    """One uploaded table file to its sheets; a CSV is one sheet named after the file."""
    suffix = PurePath(filename).suffix.lower()
    if suffix not in TABLE_SUFFIXES:
        raise SourceFileError(f'数据表只支持 {" / ".join(TABLE_SUFFIXES)}，不支持 {suffix or "无扩展名"} 文件')
    if not data:
        raise SourceFileError('文件是空的')
    if suffix == '.csv':
        try:
            return {PurePath(filename).stem: _records(_capped(csv.reader(io.StringIO(_decode(data)))))}
        except csv.Error as exc:   # a cell longer than the reader allows, a stray quote that runs to the end of the file
            raise SourceFileError(f'无法作为 CSV 读取（可能有单元格超过 {csv.field_size_limit()} 个字符，或引号没有配对）：{exc}') from None
    return _read_xlsx(data)


def _bundle(sources: dict, file: dict, purpose: str | None) -> dict:
    if not sources:
        raise SourceFileError('文件里没有数据行：第一行应是表头，下面是数据')
    return {
        'schema': 'company_source_bundle.v1',
        'decision': (purpose or '').strip() or DEFAULT_PURPOSE,
        'file': file,
        'sources': sources,
    }


def load_table_file(filename: str, data: bytes, purpose: str | None = None) -> dict:
    if len(data) > MAX_BYTES:
        raise SourceFileError(f'文件太大（{len(data) // 1024 // 1024} MB），上限 {MAX_BYTES // 1024 // 1024} MB')
    sources = {name: {'records': records, 'requests': [], **info}
               for name, (records, info) in _sheets(filename, data).items() if records}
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
