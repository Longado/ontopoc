"""A lab's own Excel template for drafted case sets (W3): a demo .xlsx gives the sheets, the header rows and the example rows; code proposes which column holds
which field of a case; a person confirms that mapping once; a drafted set (case_drafter) then exports into the template.

The template is a convention, a tracked element `convention:<English name>` (workspace_store.TRACKED): put forward by one builder, confirmed by someone who
did not write or change it since it was last confirmed, and any edit puts it forward again. What is confirmed is the mapping together with the SHA-256 of the
demo file it was read from; the file itself is kept apart (case_template_file), never as a dataset, never read as rows of data.

Reading the demo file goes through the uploads' own reader first (company_sources._read_xlsx: its unpacked-size and cell caps), with a smaller cap of its own
on the file (MAX_BYTES) and the cells (MAX_CELLS). A file that carries macros (a VBA project, macro sheets) is refused; nothing in it is run, and openpyxl
runs nothing. Every formula cell is reported with its sheet, cell and formula (a pivot's calculated field too), every link to another workbook with its
target, and every kind of thing the export leaves out with its count; none is worked out. A
header over MAX_HEADER characters is refused naming its cell, and so is a merged range that runs from a header row down into the rows below it.

The mapping is proposed from the header names alone, by exact name and synonym in English and Chinese after folding case, width and punctuation (propose); a
header it cannot place, or one whose field an earlier column already took, is left unmapped for a person. Columns filled when a case runs (an actual result,
pass or fail, a tester, a date, remarks) are proposed as "leave empty". No model is asked.

The export (GET /api/workspace/case-sets/export?set=&template=) writes nothing: it refuses an unconfirmed mapping, and names each column of the sheet that
takes the cases that has no mapping and is not marked "leave empty". Otherwise it builds a new workbook from a whitelist: the sheet names and their order;
every cell's value and look (font, fill, border, alignment, number format: below a header only a plain number or date format) on the kept sheets, and on the sheet that takes the cases those of the header rows
only; column widths, row heights, frozen panes and merged ranges (on the cases sheet, those within the header rows); then one row per case, in the template's
column order, each cell in the first example row's look. It writes no formula at all: a formula cell becomes the value Excel last saved for it, or empty when
none was saved, and the provenance sheet lists it with its formula. Nothing else is carried (charts, drawings, images, pivots, tables, data validations,
conditional formats, defined names, links to other workbooks, comments, hyperlinks, custom XML, controls); the upload lists each kind found (LEFT_OUT) and the
provenance sheet counts them. Text is always written as text: a value that begins with "=" is not a formula. Two sheets are added: a note (the set, its
document, model and level, the default count grouped by value as the case check counted it, the convention and who confirmed it, what was left out) and the
provenance of every cell written: drafted (the model wrote it), cited clause (the clauses code accepted as cited, the ones coverage counts, a clause the case
lists but never cites named beside it as claimed, not cited; an expected value a rule item backs), observed run (an
expected value a passed run showed), default (an expected value that rests on a default), code (the case id, a count or a name code put there) or left empty;
each formula replaced, with its formula; and each kind left out, with its count. Like any download of a drafted set, the file name says AI-drafted, the
X-OntoPoc-Drafted-By-Model header carries the set's origin and X-OntoPoc-Model-Written-Columns names the columns that hold the model's words, by the
template's headers (workspace_datasets.drafted_file_name, drafted_headers; model_columns). A set drafted without executed records has no observed run, and an
expected value of a case the check calls "needs a look: no run evidence" says so in its provenance."""
from __future__ import annotations

import base64
import binascii
import copy
import hashlib
import html
import io
import re
import unicodedata
import zipfile
from pathlib import PurePath

from ontology_poc_generator import case_check, company_sources
from ontology_poc_generator.lang import tr
from ontology_poc_generator.name_text import refusal, refused_in_name
from ontology_poc_generator.object_types import ENGLISH_NAME, TypeRefused, _confirmers, _content, element_row, held_note, write_confirmation
from ontology_poc_generator.workspace_datasets import drafted_file_name, drafted_headers
from ontology_poc_generator.workspace_store import SelfConfirmation, StaleElement, element_ids, element_state_writes, now_text

PREFIX = 'convention:'
KIND = 'case_template'
MAX_BYTES = 2 * 1024 * 1024   # a demo template is a few sheets of headers and examples
MAX_CELLS = 50_000
MAX_SHEETS = 20
MAX_COLUMNS = 60
MAX_TEMPLATES = 50
MAX_NAME = 60
MAX_HEADER = 200   # characters in one header cell
EXAMPLES_SHOWN = 2
NOTE_SHEET = 'OntoPoc note'
PROVENANCE_SHEET = 'OntoPoc provenance'
USES = ('cases', 'keep')   # the sheet that takes the cases, and the sheets kept as they are
FIELDS = ('id', 'title', 'preconditions', 'steps', 'expected', 'clauses', 'sources', 'method', 'to_be_confirmed', 'defaults', 'level', 'document')
LEAVE_EMPTY = ''
_TABLE = 'CREATE TABLE IF NOT EXISTS case_template_file (sha256 TEXT PRIMARY KEY, filename TEXT NOT NULL, data BLOB NOT NULL, at TEXT NOT NULL)'

# The names a lab's header may give each field, folded (_key). One field per name: a name two fields could claim ("Description", "Status") is not here.
SYNONYMS = {
    'id': ('id', 'case id', 'test case id', 'tc id', 'case no', 'case number', 'test id', 'no', 'number',
           '用例编号', '用例id', '用例号', '测试用例编号', '用例标识', '编号', '序号'),
    'title': ('title', 'case title', 'test case title', 'name', 'case name', 'test case name', 'purpose', 'objective', 'test objective', 'summary',
              '用例名称', '用例标题', '测试用例名称', '标题', '名称', '测试目的', '目的', '测试项'),
    'preconditions': ('precondition', 'preconditions', 'pre condition', 'pre conditions', 'prerequisite', 'prerequisites', 'setup', 'initial state',
                      'initial conditions', '前置条件', '预置条件', '前提条件', '初始条件', '初始状态'),
    'steps': ('steps', 'step', 'test steps', 'procedure', 'test procedure', 'actions', '测试步骤', '步骤', '操作步骤', '执行步骤', '测试过程'),
    'expected': ('expected', 'expected result', 'expected results', 'expected outcome', 'expected value', 'expected values', 'pass criteria',
                 '预期结果', '期望结果', '预期', '预期值', '期望值', '判定标准'),
    'clauses': ('requirement', 'requirements', 'requirement id', 'requirement ids', 'req id', 'clause', 'clauses', 'covered requirements', 'traceability',
                '需求编号', '需求', '需求id', '条款', '条款编号', '对应需求', '关联需求', '需求追溯'),
    'sources': ('sources', 'source', 'basis', 'citations', 'cited', '依据', '来源', '引用'),
    'method': ('method', 'design method', 'test method', 'technique', 'test technique', '设计方法', '测试方法', '用例设计方法'),
    'to_be_confirmed': ('to be confirmed', 'tbc', 'open points', 'open questions', '待确认', '待确认事项', '待定'),
    'defaults': ('defaults', 'default values', 'default count', '默认值', '默认值个数'),
    'level': ('draft level', 'drafting level', '起草级别'),
    'document': ('document', 'specification', 'spec', 'source document', '文档', '需求文档', '规格书'),
}
# Columns filled when a case runs: proposed as "leave empty".
EXECUTION = ('actual result', 'actual results', 'actual', 'result', 'pass fail', 'passfail', 'verdict', 'tester', 'executed by', 'execution date', 'test date',
             'date', 'remarks', 'comments', 'comment', 'notes', '实际结果', '测试结果', '结果', '是否通过', '通过失败', '测试人', '执行人', '测试日期', '执行日期', '备注')
_FOLD = re.compile(r'[\s_\-./:()\[\]#*?？,，、]+')


def _key(header) -> str:
    """A header as names are compared: width folded (NFKC), case folded, spaces and punctuation taken out ("Test  steps", "TEST_STEPS", "测试步骤：")."""
    return _FOLD.sub('', unicodedata.normalize('NFKC', str(header or '')).casefold())


_BY_KEY: dict[str, str | None] = {}
for _field, _names in SYNONYMS.items():
    for _name in _names:
        _BY_KEY[_key(_name)] = _field if _BY_KEY.get(_key(_name), _field) == _field else None   # a name two fields share places neither
_EXECUTION = {_key(n) for n in EXECUTION}


class TemplateRefused(ValueError):
    """A template request that cannot be served: str() says why, in the asker's language; `status` is the HTTP status."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def _refuse(zh: str, en: str, status: int = 400):
    raise TemplateRefused(tr(zh, en), status)


def _gate(conn, user) -> None:
    """As the case check and the case drafter: a builder or an admin whom no type list, column rule or row rule limits."""
    try:
        case_check._may(conn, user)
    except case_check.CaseCheckRefused as exc:
        raise TemplateRefused(str(exc), exc.status) from None


# --- the proposal ----------------------------------------------------------------------------------------------------------------------------------------

def propose(headers: list) -> list[dict]:
    """Each header with the field proposed for it ({header, field, how}): how 'header' (its name or a synonym), 'execution' (filled when a case runs: leave
    empty, field ''), or None (not placed: field None). A field goes to the first header that names it."""
    out, taken = [], set()
    for header in headers:
        key = _key(header)
        field = _BY_KEY.get(key)
        if field is not None and field not in taken:
            taken.add(field)
            out.append({'header': header, 'field': field, 'how': 'header'})
        elif field is None and key in _EXECUTION:
            out.append({'header': header, 'field': LEAVE_EMPTY, 'how': 'execution'})
        else:
            out.append({'header': header, 'field': None, 'how': None})
    return out


def _text(value) -> str:
    shown = company_sources._cell(value)
    return '' if shown is None else shown[:200]


def _sheet(ws) -> dict:
    """One sheet as the template keeps it: its header row (1 is the first), each column with its letter and header (as the uploads' reader names them), how
    many example rows there are below it and the first EXAMPLES_SHOWN of them as text."""
    rows = [[c.value for c in r] for r in ws.iter_rows()]
    at = company_sources.header_at(rows)
    if at is None:
        return {'name': ws.title, 'header_row': None, 'columns': [], 'examples': 0, 'example_rows': [], 'use': 'keep'}
    head, data = rows[at], rows[at + 1:]
    for merged in ws.merged_cells.ranges:
        if merged.min_row <= at + 1 < merged.max_row:
            _refuse(f'工作表“{ws.title}”的 {merged.coord} 从表头合并到了下面的行：请先取消合并', f'The sheet "{ws.title}" merges {merged.coord} from the header into the rows below it: unmerge it first')
    width = max(len(r) for r in [head, *data])
    keep = [i for i in range(width) if (i < len(head) and company_sources._cell(head[i]) is not None)
            or any(i < len(r) and company_sources._cell(r[i]) is not None for r in data)]
    if len(keep) > MAX_COLUMNS:
        _refuse(f'工作表“{ws.title}”有 {len(keep)} 列，模板最多 {MAX_COLUMNS} 列', f'The sheet "{ws.title}" has {len(keep)} columns; a template has at most {MAX_COLUMNS}')
    for i in keep:
        named = company_sources._cell(head[i]) if i < len(head) else None
        if named is not None and len(named) > MAX_HEADER:
            where = f'{company_sources._column_letter(i)}{at + 1}'
            _refuse(f'工作表“{ws.title}”的表头 {where} 有 {len(named)} 个字符，最多 {MAX_HEADER} 个', f'The sheet "{ws.title}" has a header at {where} of {len(named)} characters; at most {MAX_HEADER}')
    names = company_sources._headers([head[i] if i < len(head) else None for i in keep])
    examples = [r for r in data if company_sources._width(r) > 0]
    columns = [{'letter': company_sources._column_letter(i), **p} for i, p in zip(keep, propose(names))]
    return {'name': ws.title, 'header_row': at + 1, 'columns': columns, 'examples': len(examples), 'use': 'keep',
            'example_rows': [[_text(r[i]) if i < len(r) else '' for i in keep] for r in examples[:EXAMPLES_SHOWN]]}


def read_template(filename, data: bytes) -> dict:
    """{'file', 'sheets', 'formulas', 'formula_count', 'external_links', 'left_out'} of a demo template, with the mapping proposed; refused (400) for a file that is not an .xlsx, is over a
    cap, carries macros or cannot be read."""
    if not isinstance(filename, str) or PurePath(filename).suffix.lower() != '.xlsx':
        _refuse('模板要是 Excel（.xlsx）文件', 'A template is an Excel (.xlsx) file')
    if not data:
        _refuse('文件是空的', 'The file is empty')
    if len(data) > MAX_BYTES:
        _refuse(f'模板文件太大（{len(data) // 1024} KB），最多 {MAX_BYTES // 1024} KB', f'The template file is too large ({len(data) // 1024} KB); at most {MAX_BYTES // 1024} KB')
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            names = [i.filename.lower() for i in archive.infolist()]
    except (zipfile.BadZipFile, OSError, ValueError):
        _refuse('无法作为 Excel（.xlsx）读取', 'It cannot be read as an Excel (.xlsx) file')
    if any(n.endswith('vbaproject.bin') or n.startswith('xl/macrosheets/') for n in names):
        _refuse('模板里有宏：不收带宏的文件，请另存为不带宏的 .xlsx', 'The template carries macros: a file with macros is not taken; save it as an .xlsx without macros')
    try:
        company_sources._read_xlsx(data)   # the uploads' own caps: unpacked size and cells
    except company_sources.SourceFileError as exc:
        _refuse(f'无法读取模板：{exc}', f'The template cannot be read: {exc}')
    import openpyxl
    try:
        book = openpyxl.load_workbook(io.BytesIO(data), data_only=False)   # formulas as written: reported, never worked out
    except (zipfile.BadZipFile, KeyError, OSError, ValueError, TypeError):
        _refuse('无法作为 Excel（.xlsx）读取', 'It cannot be read as an Excel (.xlsx) file')
    if len(book.worksheets) > MAX_SHEETS:
        _refuse(f'模板最多 {MAX_SHEETS} 个工作表，这个有 {len(book.worksheets)} 个', f'A template has at most {MAX_SHEETS} sheets; this one has {len(book.worksheets)}')
    if sum(ws.max_row * ws.max_column for ws in book.worksheets) > MAX_CELLS:
        _refuse(f'模板最多 {MAX_CELLS:,} 个单元格：只留表头和几行示例', f'A template holds at most {MAX_CELLS:,} cells: keep the headers and a few example rows')
    taken = [ws.title for ws in book.worksheets if ws.title.casefold() in (NOTE_SHEET.casefold(), PROVENANCE_SHEET.casefold())]
    if taken:
        _refuse(f'模板里已经有叫“{taken[0]}”的工作表，导出要用这个名字', f'The template already has a sheet named "{taken[0]}", which the export adds')
    formulas = [{'sheet': ws.title, 'cell': c.coordinate, 'formula': company_sources._formula_text(c.value)}
                for ws in book.worksheets for r in ws.iter_rows() for c in r if c.data_type == 'f']
    with zipfile.ZipFile(io.BytesIO(data)) as archive:   # within the caps _read_xlsx checked
        formulas += _pivot_formulas(archive)
    links = [_link_target(link) for link in book._external_links]
    sheets = [_sheet(ws) for ws in book.worksheets]
    placed = [sum(bool(c['field']) for c in s['columns']) for s in sheets]
    if max(placed, default=0) >= 2:
        sheets[placed.index(max(placed))]['use'] = 'cases'
    return {'file': {'filename': PurePath(filename).name[:200], 'sha256': hashlib.sha256(data).hexdigest(), 'bytes': len(data)}, 'sheets': sheets,
            'formulas': formulas[:company_sources.FORMULA_LIST_LIMIT], 'formula_count': len(formulas), 'external_links': links,
            'left_out': left_out(names, book)}


# What the export does not carry, by kind: (Chinese, English) names, and the file's parts that hold one of each (counted by part).
LEFT_OUT = {'charts': ('图表', 'charts'), 'drawings': ('绘图', 'drawings'), 'images': ('图片', 'images'), 'pivot_tables': ('数据透视表', 'pivot tables'),
            'pivot_caches': ('数据透视缓存', 'pivot caches'), 'tables': ('表格', 'tables'), 'external_links': ('外部链接', 'external links'),
            'comments': ('批注', 'comments'), 'hyperlinks': ('超链接', 'hyperlinks'), 'data_validations': ('数据验证', 'data validations'),
            'conditional_formats': ('条件格式', 'conditional formats'), 'defined_names': ('定义名称', 'defined names'),
            'filters': ('筛选', 'filters'), 'hidden_sheets': ('隐藏工作表的设置', 'hidden sheet settings'), 'custom_xml': ('自定义 XML', 'custom XML'),
            'embedded_objects': ('嵌入对象', 'embedded objects'), 'controls': ('控件', 'controls'), 'slicers': ('切片器和日程表', 'slicers and timelines'),
            'connections': ('数据连接', 'data connections')}
_PARTS = {'charts': r'xl/charts/chart\d+\.xml', 'drawings': r'xl/drawings/drawing\d+\.xml', 'images': r'xl/media/.+',
          'pivot_tables': r'xl/pivottables/pivottable\d+\.xml', 'pivot_caches': r'xl/pivotcache/pivotcachedefinition\d+\.xml',
          'tables': r'xl/tables/table\d+\.xml', 'external_links': r'xl/externallinks/externallink\d+\.xml', 'custom_xml': r'customxml/item\d+\.xml',
          'embedded_objects': r'xl/embeddings/.+', 'controls': r'xl/(activex|ctrlprops)/[^/]+\.(xml|bin)', 'slicers': r'xl/(slicers|slicercaches|timelines|timelinecaches)/[^/]+\.xml',
          'connections': r'xl/(connections\.xml|querytables/[^/]+\.xml)'}


def left_out(names: list[str], book) -> list[dict]:
    """[{kind, count}] of what the template holds and the export leaves out: parts of the file (`names`, lower case), and what openpyxl read from it."""
    counts = {kind: sum(bool(re.fullmatch(pattern, n)) for n in names) for kind, pattern in _PARTS.items()}
    sheets = book.worksheets
    cells = [c for ws in sheets for line in ws.iter_rows() for c in line]
    counts.update(comments=sum(c.comment is not None for c in cells), hyperlinks=sum(c.hyperlink is not None for c in cells),
                  data_validations=sum(len(ws.data_validations.dataValidation) for ws in sheets),
                  conditional_formats=sum(len(cf.rules) for ws in sheets for cf in ws.conditional_formatting),
                  defined_names=len(book.defined_names) + sum(len(ws.defined_names) + bool(ws.print_area) + bool(ws.print_title_rows) + bool(ws.print_title_cols)
                                                              for ws in sheets),
                  filters=sum(bool(ws.auto_filter.ref) for ws in sheets), hidden_sheets=sum(ws.sheet_state != 'visible' for ws in sheets))
    return [{'kind': kind, 'count': counts[kind]} for kind in LEFT_OUT if counts.get(kind)]


def _left_out_said(found: list[dict]) -> list[str]:
    return [f'{tr(*LEFT_OUT[k["kind"]])}: {k["count"]}' for k in found if k['kind'] in LEFT_OUT]


def _pivot_formulas(archive) -> list[dict]:
    """A pivot's calculated fields and items: {sheet (the part), cell (the field's name), formula}."""
    out = []
    for item in archive.infolist():
        if re.fullmatch(r'xl/(pivotcache|pivottables)/[^/]+\.xml', item.filename.lower()):
            text = archive.read(item).decode('utf-8', 'replace')
            for tag in re.finditer(r'<(?:\w+:)?\w+\b[^>]*\bformula="([^"]*)"[^>]*>', text):
                named = re.search(r'\bname="([^"]*)"', tag.group(0))
                out.append({'sheet': PurePath(item.filename).stem, 'cell': html.unescape(named.group(1)) if named else '',
                            'formula': company_sources._formula_text(html.unescape(tag.group(1)))})
    return out


def _link_target(link) -> str:
    target = getattr(getattr(link, 'file_link', None), 'Target', None)
    return str(target)[:300] if target else tr('（目标不明）', '(no target given)')


# --- what a person reads ---------------------------------------------------------------------------------------------------------------------------------

def template_id(english: str) -> str:
    return f'{PREFIX}{english}'


def _cases_sheet(content: dict) -> dict | None:
    return next((s for s in content['sheets'] if s['use'] == 'cases'), None)


def problems(content: dict) -> list[str]:
    """What keeps it from being confirmed and from exporting: no sheet takes the cases, or a column of that sheet has no mapping and is not left empty."""
    sheet = _cases_sheet(content)
    if sheet is None:
        return [tr('没有工作表放用例：选一个', 'No sheet takes the cases: choose one')]
    return [tr(f'{sheet["name"]}：{c["header"]}（{c["letter"]} 列）没有对应', f'{sheet["name"]}: {c["header"]} ({c["letter"]}) has no mapping')
            for c in sheet['columns'] if c['field'] is None]


def _row(conn, given) -> dict:
    row = element_row(conn, template_id(given)) if isinstance(given, str) and ENGLISH_NAME.fullmatch(given) else None
    if row is None or not row['content_json'] or _content(row).get('kind') != KIND:
        _refuse('没有这个模板', 'There is no such template', 404)
    return row


def view(conn, user: dict | None, row: dict) -> dict:
    content = _content(row)
    held = problems(content)
    out = {'id': content['english_name'], 'name': content['name'], 'file': content['file'], 'sheets': content['sheets'], 'formulas': content['formulas'],
           'formula_count': content['formula_count'], 'external_links': content.get('external_links', []),
           'left_out': [{**k, 'label': tr(*LEFT_OUT[k['kind']])} for k in content.get('left_out', []) if k['kind'] in LEFT_OUT], 'state': row['state'], 'version': row['version'], 'proposed_by': row['proposed_by'],
           'confirmed_by': row['confirmed_by'] if row['state'] == 'confirmed' else None, 'confirmed_at': row['confirmed_at'] if row['state'] == 'confirmed' else None,
           'problems': held, 'may_export': row['state'] == 'confirmed' and not held}
    if row['state'] != 'confirmed':
        can, others = _confirmers(conn, row, user)
        out.update(may_confirm=bool(can and not held), who_can_confirm=others, held=held_note(conn, row, others))
    return out


def _rows(conn) -> list[dict]:
    rows = [element_row(conn, e) for e in sorted(element_ids(conn, PREFIX))]
    return [r for r in rows if r is not None and r['content_json'] and _content(r).get('kind') == KIND]


def _reading(conn):
    """One read of the file for a listing (a deferred read transaction), or the caller's transaction."""
    class _One:
        def __enter__(self):
            self.own = not conn.in_transaction
            if self.own:
                conn.execute('BEGIN')

        def __exit__(self, *exc):
            if self.own:
                conn.execute('COMMIT')
    return _One()


def listing(conn, user: dict | None) -> dict:
    """GET /api/workspace/case-templates: the templates and their mappings, with the fields a column may take."""
    _gate(conn, user)
    with _reading(conn):
        return {'templates': [view(conn, user, r) for r in _rows(conn)], 'fields': list(FIELDS), 'limits': {'bytes': MAX_BYTES, 'sheets': MAX_SHEETS}}


# --- what a person writes --------------------------------------------------------------------------------------------------------------------------------

def _line(value, most: int) -> str:
    text = value.strip() if isinstance(value, str) else ''
    if not text or len(text) > most or any(unicodedata.category(c) in ('Cc', 'Zl', 'Zp') for c in text):
        _refuse(f'名称要写 1 到 {most} 个字，不能换行', f'The name must be 1 to {most} characters, on one line')
    if (code := refused_in_name(text)):
        raise TemplateRefused(refusal(tr('名称', 'The name'), code), 400)
    return text


def _writing(conn):
    """A transaction that reads, then writes: the write lock from its first statement."""
    class _Write:
        def __enter__(self):
            conn.execute('BEGIN IMMEDIATE')

        def __exit__(self, kind, exc, trace):
            conn.execute('ROLLBACK' if kind else 'COMMIT')
    return _Write()


def _put_forward(conn, row: dict | None, content: dict, who: str | None) -> None:
    element_id = template_id(content['english_name'])
    try:
        with element_state_writes(conn, [(element_id, 'checked', None, who, content, None, who)], {element_id: row['version']} if row else None):
            pass
    except StaleElement:
        _refuse('它在你看过之后被改了，请刷新后重新看一遍', 'It was changed after you looked at it. Refresh and look again', 409)


def upload(conn, user: dict | None, payload: dict, who: str | None) -> dict:
    """POST /api/workspace/case-templates {english_name, name?, filename, content_base64}: the demo file read, the mapping proposed, put forward by `who`."""
    _gate(conn, user)
    extra = sorted(set(payload) - {'english_name', 'name', 'filename', 'content_base64', 'who'})
    if extra:
        _refuse(f'没有这些字段：{"、".join(extra)}', f'No field {", ".join(extra)}')
    english = payload.get('english_name')
    if not isinstance(english, str) or not ENGLISH_NAME.fullmatch(english):
        _refuse('english_name 写 1 到 40 个字母、数字或 _，以字母开头', 'english_name is 1 to 40 letters, digits or _, starting with a letter')
    name = _line(payload.get('name') or english, MAX_NAME)
    try:
        data = base64.b64decode(payload.get('content_base64') or '', validate=True)
    except (binascii.Error, TypeError, ValueError):
        _refuse('content_base64 不是 base64', 'content_base64 is not base64')
    read = read_template(payload.get('filename'), data)
    content = {'kind': KIND, 'english_name': english, 'name': name, **read}
    with _writing(conn):
        if element_row(conn, template_id(english)) is not None:
            _refuse(f'已经有叫“{english}”的模板', f'There is already a template named "{english}"', 409)
        if len(_rows(conn)) >= MAX_TEMPLATES:
            _refuse(f'一个工作区最多 {MAX_TEMPLATES} 个模板', f'A workspace holds at most {MAX_TEMPLATES} templates', 409)
        conn.execute(_TABLE)
        conn.execute('INSERT OR IGNORE INTO case_template_file(sha256, filename, data, at) VALUES (?, ?, ?, ?)', (read['file']['sha256'], read['file']['filename'], data, now_text()))
        _put_forward(conn, None, content, who)
        return view(conn, user, element_row(conn, template_id(english)))


def _version(row: dict, payload: dict) -> None:
    version = payload.get('version')
    if isinstance(version, bool) or not isinstance(version, int):
        _refuse('要写你看到的版本（version）', 'Give the version you read (version)')
    if version != row['version']:
        _refuse('它在你看过之后被改了，请刷新后重新看一遍', 'It was changed after you looked at it. Refresh and look again', 409)


def _changed(content: dict, given) -> dict:
    """The mapping with the changes asked for: {sheet: {use?, columns?: {header: field, '' (leave empty) or None (not mapped)}}}. One sheet takes the cases."""
    if not isinstance(given, dict) or not given:
        _refuse('sheets 写成 {工作表: {use, columns}}', 'sheets is {sheet: {use, columns}}')
    out = copy.deepcopy(content)
    by_name = {s['name']: s for s in out['sheets']}
    for name, change in given.items():
        sheet = by_name.get(name)
        if sheet is None:
            _refuse(f'模板里没有工作表“{name}”', f'The template has no sheet "{name}"')
        if not isinstance(change, dict) or set(change) - {'use', 'columns'}:
            _refuse('每个工作表写 use 和 columns', 'Each sheet takes use and columns')
        if 'use' in change:
            if change['use'] not in USES:
                _refuse(f'use 写 {" 或 ".join(USES)}', f'use is {" or ".join(USES)}')
            if change['use'] == 'cases':
                if sheet['header_row'] is None:
                    _refuse(f'工作表“{name}”没有表头，放不了用例', f'The sheet "{name}" has no header row, so it cannot take the cases')
                for other in out['sheets']:
                    other['use'] = 'keep'
            sheet['use'] = change['use']
        columns = change.get('columns', {})
        if not isinstance(columns, dict):
            _refuse('columns 写成 {表头: 字段}', 'columns is {header: field}')
        by_header = {c['header']: c for c in sheet['columns']}
        for header, field in columns.items():
            if header not in by_header:
                _refuse(f'工作表“{name}”没有“{header}”这一列', f'The sheet "{name}" has no column "{header}"')
            if field is not None and field != LEAVE_EMPTY and field not in FIELDS:
                _refuse(f'“{field}”不是用例的字段：写 {"、".join(FIELDS)}，空字符串表示留空', f'"{field}" is not a field of a case: one of {", ".join(FIELDS)}, or "" to leave it empty')
            if by_header[header]['field'] != field:
                by_header[header].update(field=field, how='person')
    if _cases_sheet(out) is None:
        _refuse('没有工作表放用例：选一个', 'No sheet takes the cases: choose one')
    return out


def update(conn, user: dict | None, payload: dict, who: str | None) -> dict:
    """POST /api/workspace/case-templates/update {id, version, sheets}: the mapping changed; any change puts it forward again as `who`'s. The same mapping
    changes nothing."""
    _gate(conn, user)
    with _writing(conn):
        row = _row(conn, payload.get('id'))
        _version(row, payload)
        content = _changed(_content(row), payload.get('sheets'))
        if content != _content(row):
            _put_forward(conn, row, content, who)
        return view(conn, user, element_row(conn, row['element_id']))


def confirm(conn, user: dict | None, payload: dict, who: str | None) -> dict:
    """POST /api/workspace/case-templates/confirm {id, version}: confirmed by `who`, unless they wrote or changed it since it was last confirmed (403), it moved
    since they read it (409) or a column has no mapping (409)."""
    _gate(conn, user)
    with _writing(conn):
        row = _row(conn, payload.get('id'))
        _version(row, payload)
        if row['state'] == 'confirmed':
            _refuse('已经确认过了', 'Already confirmed', 409)
        content = _content(row)
        held = problems(content)
        if held:
            _refuse(f'现在不能确认：{"；".join(held)}', f'It cannot be confirmed now: {"; ".join(held)}', 409)
        try:
            write_confirmation(conn, row['element_id'], content, f'file:{content["file"]["sha256"]}', who, None, {}, version=row['version'])
        except SelfConfirmation as exc:
            raise TemplateRefused(str(exc), 403) from None
        except TypeRefused as exc:
            raise TemplateRefused(str(exc), exc.status) from None
        return view(conn, user, element_row(conn, row['element_id']))


# --- the export ------------------------------------------------------------------------------------------------------------------------------------------

PROVENANCE = {'drafted': ('起草', 'drafted'), 'clause': ('引用条款', 'cited clause'), 'observed': ('执行记录', 'observed run'), 'default': ('默认值', 'default'),
              'code': ('代码', 'code'), 'empty': ('留空', 'left empty'), 'saved': ('公式，保留保存的值', 'formula, saved value kept'),
              'removed': ('公式，已去掉', 'formula, removed'), 'left_out': ('没有带上', 'left out'), 'claimed': ('列为验证、没有引用', 'claimed, not cited'),
              'needs_runs': ('要看一眼：没有运行证据', 'needs a look: no run evidence')}   # needs_runs: the case check's verdict without runs (case_check, the page's words)
DRAFTER = ('drafted', 'clause', 'observed', 'default')   # the provenance of a case cell the drafter wrote, checked by code or not; code's own and empty ones aside
MODEL_FIELDS = ('title', 'preconditions', 'steps', 'expected', 'clauses', 'sources', 'method', 'to_be_confirmed')   # the fields whose cells hold what the model wrote
# (workspace_store.DRAFTED_MODEL_COLUMNS: purpose, requirements, steps, expected; and the sources, method and open points it chose)


def model_columns(content: dict) -> list[str]:
    """The headers of the cases sheet's columns that hold what the model wrote (MODEL_FIELDS), in the template's order: the export names them in
    X-OntoPoc-Model-Written-Columns, as a download of a dataset names its marked columns (workspace_datasets.drafted_headers)."""
    sheet = _cases_sheet(content)
    return [c['header'] for c in (sheet or {}).get('columns', []) if c['field'] in MODEL_FIELDS]


def drafter_cells(book, columns: list[str]) -> set[tuple[str, str]]:
    """(sheet, cell) of each case cell an export's provenance sheet says the drafter wrote (DRAFTER, in either language) in a column `columns` names (the
    export's X-OntoPoc-Model-Written-Columns): where the model's words are, and are labelled so by both. Check D-1 reads the export with it
    (model_text.file_payload)."""
    said = {name for key in DRAFTER for name in PROVENANCE[key]}
    return {(line[0], line[1]) for line in book[PROVENANCE_SHEET].iter_rows(min_row=2, values_only=True)
            if len(line) >= 5 and line[0] and line[1] and line[2] and line[3] in columns and line[4] in said}


def _said(key: str) -> str:
    return tr(*PROVENANCE[key])


def _split(steps: list[str]) -> tuple[list[str], list[str]]:
    """(preconditions, steps): the values a case sets before its first change (an edge, a hold or a wait) are its preconditions; a case with no change has
    none."""
    for n, step in enumerate(steps):
        if step.startswith('wait ') or '->' in step or ' for ' in step:
            return steps[:n], steps[n:]
    return [], steps


def _defaults_of(case: dict, checked: bool) -> list[dict]:
    if checked:
        return [c for c in case['expected'] if c.get('label') == 'default']
    return [c for c in case['expected'] if 'default' in (c.get('claimed_value'), c.get('claimed_time'))]


def _expected(case: dict, checked: bool, runs: bool) -> tuple[str, str]:
    """(the provenance of an expected-result cell, its detail): the weakest of its values. Unchecked values are the model's claim: drafted. Without executed
    records (runs False) no value is an observed run; a case the check could only call "needs a look: no run evidence" says so first in the detail."""
    provenance, detail = _expected_source(case, checked, runs)
    if case.get('verdict') == 'needs_runs':
        detail = '; '.join(d for d in (_said('needs_runs'), detail) if d)
    return provenance, detail


def _expected_source(case: dict, checked: bool, runs: bool) -> tuple[str, str]:
    cells = case['expected']
    defaults = _defaults_of(case, checked)
    if defaults:
        return 'default', ', '.join(c['cell'] for c in defaults)
    if not checked or any(not c.get('label') for c in cells):
        return 'drafted', tr('没有核对', 'not checked')
    if any(c['label'] == 'evidence' for c in cells):
        return ('observed', ', '.join(c['cell'] for c in cells if c['label'] == 'evidence')) if runs else ('drafted', tr('没有执行记录', 'no executed records'))
    return 'clause', ', '.join(dict.fromkeys(b for c in cells for b in c.get('by') or []))


def _clauses(case: dict) -> tuple[str, str, str]:
    """The clauses cell: only those code accepted as cited, the ones coverage counts (case_drafter.cited_clauses); a clause the case lists but cites in no
    step or expected value is left out of it and named in the detail, claimed, not cited, with the citation errors, and each figure the case cites with its
    clause (case_drafter: a case citing a figure names it)."""
    from ontology_poc_generator import case_drafter   # it reads this module's neighbours; not at the top
    cited = case_drafter.cited_clauses(case)
    claimed = [c for c in case['clauses'] if c not in cited]
    errors = len(case.get('errors') or [])
    detail = [tr(f'{errors} 处引用错误', f'{errors} citation errors') if errors else '',
              tr(f'{_said("claimed")}：{"、".join(claimed)}', f'{_said("claimed")}: {", ".join(claimed)}') if claimed else '',
              *((tr(f'引用了图 {f["id"]}（在 {f["clause"]}）', f'cites figure {f["id"]} (in {f["clause"]})') if f.get('clause')
                 else tr(f'引用了图 {f["id"]}', f'cites figure {f["id"]}')) for f in case.get('figures') or [])]
    return ', '.join(cited), 'clause', '; '.join(d for d in detail if d)


def _parts(case: dict, the_set: dict, split: bool) -> dict[str, tuple]:
    """Each field of one case as a cell: (value, provenance, detail)."""
    checked = the_set['defaults'].get('basis') == 'checked'
    pre, steps = _split(case['steps']) if split else ([], case['steps'])
    document = f'{the_set.get("document_name") or the_set["document"]}' + (f' v{the_set["document_version"]}' if the_set.get('document_version') else '')
    return {'id': (case['id'], 'code', ''), 'title': (case['purpose'], 'drafted', ''), 'preconditions': ('\n'.join(pre), 'drafted', ''),
            'steps': ('\n'.join(steps), 'drafted', ''), 'expected': ('\n'.join(c['cell'] for c in case['expected']), *_expected(case, checked, bool(the_set.get('records')))),
            'clauses': _clauses(case),
            'sources': (', '.join(case.get('sources') or []), 'clause', ''), 'method': (case['method'], 'drafted', ''),
            'to_be_confirmed': ('\n'.join(case.get('to_be_confirmed') or []), 'drafted', ''),
            'defaults': (len(_defaults_of(case, checked)), 'code', tr('用例核对数的', 'counted by the case check') if checked else tr('AI 自己说的', "the AI's own claim")),
            'level': (tr('草稿', 'drafted'), 'code', ''), 'document': (document, 'code', '')}


def _put(cell, value) -> None:
    """A value into a cell; text always as text (a leading = is not a formula), without the characters a workbook cannot hold."""
    from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
    if isinstance(value, str):
        value = ILLEGAL_CHARACTERS_RE.sub('', value)
        cell.value = value or None
        if value:
            cell.data_type = 's'
            if value[:1] in ('=', '+', '-', '@'):
                cell.quotePrefix = True
        return
    cell.value = value


def _note(the_set: dict, set_id: int, content: dict, row: dict, formulas: int, found: list[dict], reader: str) -> list[tuple]:
    links = sum(k['count'] for k in found if k['kind'] == 'external_links')
    d = the_set['defaults']
    values = ', '.join(f'{v["value"]} × {v["count"]}' for v in d.get('by_value') or [])
    dataset = f' · {the_set["dataset"]} v{the_set["dataset_version"]}' if the_set.get('dataset') else ''
    unrun = sum(c.get('verdict') == 'needs_runs' for c in the_set['cases'])   # the case check's "needs a look: no run evidence" (no executed records)
    return [(tr('用例集', 'Case set'), f'#{set_id}{dataset}'),
            (tr('文档', 'Document'), f'{the_set.get("document_name") or the_set["document"]}' + (f' v{the_set["document_version"]}' if the_set.get('document_version') else '')),
            (tr('起草', 'Drafted'), tr(f'这些用例是 AI 起草的（模型 {the_set.get("model")}，提示词 {the_set.get("prompt_version")}），一条都没有确认。'
                                     f'由 {the_set.get("by") or ""} 于 {the_set.get("at")} 发起。',   # the words of the drafted download's page note
                                     f'These cases were drafted by AI (model {the_set.get("model")}, prompt {the_set.get("prompt_version")}); none is confirmed. '
                                     f'Requested by {the_set.get("by") or ""} at {the_set.get("at")}.')),
            (tr('级别', 'Level'), tr('草稿', 'drafted')),
            (tr('默认值', 'Defaults'), (tr(f'{d["of"]} 个预期值中的 {d["count"]} 个（{values}）', f'{d["count"]} of {d["of"]} expected values ({values})') if values
                                     else tr(f'{d["of"]} 个预期值中的 {d["count"]} 个', f'{d["count"]} of {d["of"]} expected values'))),
            (tr('用例', 'Cases'), len(the_set['cases'])),
            (tr('执行记录', 'Executed records'), f'{the_set["records"]} v{the_set.get("records_version")}' if the_set.get('records') else tr(
                f'没有：只依据确认过的条款起草，没有一个值是通过的运行里见过的；{unrun} 个用例{_said("needs_runs")}',
                f'none: drafted from the confirmed clauses alone, so no value was seen in a passed run; {unrun} of {len(the_set["cases"])} cases: {_said("needs_runs")}')),
            (tr('约定', 'Convention'), tr(f'{content["english_name"]}，第 {row["version"]} 版，{row["confirmed_by"]} 确认', f'{content["english_name"]}, version {row["version"]}, confirmed by {row["confirmed_by"]}')),
            (tr('公式', 'Formulas'), tr(f'{formulas} 个换成保存的值或去掉；去掉 {links} 个外部链接',
                                      f'{formulas} replaced by their saved value or removed; {links} external link{"" if links == 1 else "s"} removed')),
            (tr('没有带上', 'Left out'), '; '.join(_left_out_said(found)) or tr('没有', 'nothing')),
            (tr('读者', 'Reader'), reader)]   # who read it, as every download with provenance names them (downloads.reader_name)


# A number format a value cell may keep: digits, separators, percent, exponent and date or time parts only. One with literal text ("=x", \x), sections (;;;
# hides the value) or a text override (@) would show a reader something other than the value; such a cell gets General.
_PLAIN_FORMAT = re.compile(r'General|[0#?.,%Ee+\-/: ymdhsAMP]+')


def _look(source, target, header: bool = False) -> None:
    """A cell's look, from one workbook into another: font, fill, border, alignment and number format; nothing else. A header cell keeps its number format;
    a value cell keeps only a plain one (_PLAIN_FORMAT)."""
    target.font, target.fill, target.border = copy.copy(source.font), copy.copy(source.fill), copy.copy(source.border)
    target.alignment = copy.copy(source.alignment)
    fmt = source.number_format
    target.number_format = fmt if header or _PLAIN_FORMAT.fullmatch(fmt or '') else 'General'


def _saved(saved, sheet: str, cell):
    value = saved[sheet][cell.coordinate].value
    return None if isinstance(value, str) and value.startswith('#') else value   # an error Excel saved (#REF!, #NAME?) is no value


def _whitelisted(source, saved, out, last: int | None, header: int | None) -> list[list]:
    """One sheet into the new workbook: values and looks of its cells (up to row `last`, when given), column widths, row heights, frozen panes and merged
    ranges. A formula becomes its saved value or nothing; the provenance rows of the formulas replaced. Rows up to `header` are header rows."""
    from openpyxl.cell.cell import MergedCell
    replaced = []
    for line in source.iter_rows(max_row=last):
        for cell in line:
            value = None if isinstance(cell, MergedCell) else cell.value
            if cell.data_type == 'f' and not isinstance(cell, MergedCell):
                value = _saved(saved, source.title, cell)
                replaced.append([source.title, cell.coordinate, '', '', _said('saved' if value is not None else 'removed'), company_sources._formula_text(cell.value)])
            if value is None and not cell.has_style:
                continue
            target = out.cell(row=cell.row, column=cell.column)
            _put(target, value)
            if cell.has_style:
                _look(cell, target, header=header is not None and cell.row <= header)
    for key, dim in source.column_dimensions.items():
        if dim.customWidth and dim.width:
            kept = out.column_dimensions[key]
            kept.width, kept.min, kept.max = dim.width, dim.min, dim.max
    for at, dim in source.row_dimensions.items():
        if dim.ht is not None and (last is None or at <= last):
            out.row_dimensions[at].height = dim.ht
    out.freeze_panes = source.freeze_panes
    for merged in source.merged_cells.ranges:
        if last is None or merged.max_row <= last:
            out.merge_cells(merged.coord)
    return replaced


def without_names(part: bytes) -> bytes:
    """xl/workbook.xml without the empty <definedNames /> openpyxl always writes (_bare; a download's workbook: downloads)."""
    return part.replace(b'<definedNames />', b'').replace(b'<definedNames/>', b'')


def _bare(data: bytes) -> bytes:
    """The saved file without the empty <definedNames /> openpyxl always writes: the export carries no defined name, and holds no element for one."""
    packed = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as made, zipfile.ZipFile(packed, 'w', zipfile.ZIP_DEFLATED) as kept:
        for item in made.infolist():
            part = made.read(item)
            if item.filename == 'xl/workbook.xml':
                part = without_names(part)
            kept.writestr(item, part)
    return packed.getvalue()


def _workbook(data: bytes, content: dict, row: dict, the_set: dict, set_id: int, reader: str) -> bytes:
    """A new workbook from the whitelist (the module's note): nothing of the template is carried that is not named there."""
    import openpyxl
    source = openpyxl.load_workbook(io.BytesIO(data))   # read only: values, looks, sizes; nothing in it is run
    saved = openpyxl.load_workbook(io.BytesIO(data), data_only=True)   # the values Excel last saved for its formulas; nothing is worked out
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        found = left_out([i.filename.lower() for i in archive.infolist()], source)
    sheet = _cases_sheet(content)
    header = sheet['header_row']
    book = openpyxl.Workbook()
    book.remove(book.active)
    replaced = []
    headers = {s['name']: s['header_row'] for s in content['sheets']}
    for ws in source.worksheets:
        replaced += _whitelisted(ws, saved, book.create_sheet(ws.title), header if ws.title == sheet['name'] else None, headers.get(ws.title))
    examples, ws = source[sheet['name']], book[sheet['name']]
    split = any(c['field'] == 'preconditions' for c in sheet['columns'])
    provenance = [[tr('工作表', 'Sheet'), tr('单元格', 'Cell'), tr('用例', 'Case'), tr('列', 'Column'), tr('来源', 'Provenance'), tr('说明', 'Detail')]]
    for n, case in enumerate(the_set['cases']):
        parts = _parts(case, the_set, split)
        for column in sheet['columns']:
            cell = ws[f'{column["letter"]}{header + 1 + n}']
            _look(examples[f'{column["letter"]}{header + 1}'], cell)   # the first example row's look
            if column['field'] == LEAVE_EMPTY:
                provenance.append([sheet['name'], cell.coordinate, case['id'], column['header'], _said('empty'), ''])
                continue
            value, source_of, detail = parts[column['field']]
            _put(cell, value)
            provenance.append([sheet['name'], cell.coordinate, case['id'], column['header'], _said(source_of), detail])
    provenance += replaced + [[None, None, None, None, _said('left_out'), said] for said in _left_out_said(found)]
    for title, lines in ((NOTE_SHEET, _note(the_set, set_id, content, row, len(replaced), found, reader)), (PROVENANCE_SHEET, provenance)):
        added = book.create_sheet(title)
        for r, line in enumerate(lines, 1):
            for c, value in enumerate(line, 1):
                _put(added.cell(row=r, column=c), value)
    out = io.BytesIO()
    book.save(out)
    return _bare(out.getvalue())


def export(conn, user: dict | None, set_id, template) -> tuple[str, bytes, dict]:
    """GET /api/workspace/case-sets/export?set=<id>&template=<English name>: (file name, bytes, headers) of the drafted set in the template, its name and
    headers saying the AI drafted it as a download of its dataset does (workspace_datasets.drafted_file_name, drafted_headers); 404 for a set or a template
    that is not there, 409 naming every column with no mapping and an unconfirmed mapping. One read; nothing is written."""
    from ontology_poc_generator import case_drafter   # it reads this module's neighbours; not at the top
    _gate(conn, user)
    if not (isinstance(set_id, str) and set_id.isdigit() and len(set_id) < 10):   # as the reopen route: a longer number is no set (and no overflow)
        _refuse('没有这个用例集', 'There is no such case set', 404)
    with _reading(conn):
        the_set = case_drafter.kept(conn, user, int(set_id))
        if the_set is None:
            _refuse('没有这个用例集', 'There is no such case set', 404)
        row = _row(conn, template)
        content = _content(row)
        held = problems(content) + ([] if row['state'] == 'confirmed' else [tr('列的对应还没有确认', 'the column mapping is not confirmed')])
        if held:
            _refuse(f'没有导出：{"；".join(held)}', f'Not exported: {"; ".join(held)}', 409)
        found = conn.execute('SELECT data FROM case_template_file WHERE sha256 = ?', (content['file']['sha256'],)).fetchone() if _has_files(conn) else None
    if found is None or hashlib.sha256(found[0]).hexdigest() != content['file']['sha256']:
        _refuse('模板文件不在了，请重新上传', 'The template file is missing; upload it again', 409)
    name = re.sub(r'[^A-Za-z0-9_.-]+', '-', f'{content["english_name"]}-{the_set.get("dataset") or set_id}')
    model = model_columns(content)
    from ontology_poc_generator.downloads import reader_name   # downloads is built on this module's writer
    return (drafted_file_name(name, the_set.get('origin'), bool(model), 'xlsx'), _workbook(found[0], content, row, the_set, int(set_id), reader_name(user)),
            drafted_headers(the_set.get('origin'), model))


def _has_files(conn) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'case_template_file'").fetchone() is not None
