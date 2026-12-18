"""The workspace audit page (V6): every line of the log a reader may read, filtered by person, token, element, kind and time, its CSV export, and the admin's
chain check. Lines are written by the one chained append (log_chain); this module only reads them, and erases old addresses.

Who reads which lines, the same rules as the element pages (object_types.line_view renders each line for them, so a line reads here as it reads there):
  - an admin at the page: every line, with its address and its row number;
  - a builder at the page: the lines about an element they may open (ELEMENT_READERS, by the element id's prefix; any other prefix is the admins'), and their
    own lines about no element (a sign-in, a password change);
  - a viewer: their own lines, under the same element rule;
  - a token: the lines written with it, under the same element rule, never an address.
Hidden means absent: a non-admin never gets a row number, a count, a gap or the chain's head; the cursor to the next page is (time, how many of this reader's
lines of that second were given), signed for this reader and this filter; filtering on an element they may not open answers as an element that is not there.

An address is shown to an admin and to the person whose own token or sign-in wrote the line. It is erased after ONTOPOC_AUDIT_IP_DAYS (180 by default) by the
daily pass (erase_addresses), which writes one chained line saying how many; the line keeps the address's salted digest, so the chain holds."""
from __future__ import annotations

import base64
from bisect import bisect_right
import csv
import hashlib
import hmac
import io
import json
import os
import re
import secrets
import sys
import threading
from datetime import datetime, timedelta, timezone

from ontology_poc_generator import downloads, heavy_work, log_chain
from ontology_poc_generator.lang import tr
from ontology_poc_generator.log_chain import AUDIT_ELEMENT, BODY, CHAIN_STARTED, GENESIS, address_digest, link

PAGE = 100   # lines one page of the listing holds
SCAN_BOUND = 2000   # lines a listing reads from SQL before it takes a heavy_work slot (an export takes one at once)
IPS_ERASED = 'ips_erased'
DEFAULT_IP_DAYS = 180
_CURSOR_KEY = secrets.token_bytes(32)   # this process's: a cursor from before a restart is refused (400), and the page starts again
_NUMBER = re.compile(r'[0-9]{1,18}')
_TIME = re.compile(r'[0-9]{4}-[0-9]{2}-[0-9]{2}([T ][0-9]{2}(:[0-9]{2}(:[0-9]{2})?)?([+-][0-9]{2}:[0-9]{2}|Z)?)?')
_SELECT = 'SELECT rowid, time, who, element_id, change, before_json, after_json, user_id, token_id, via_token, ip FROM log'


class AuditRefused(ValueError):
    """A filter or cursor that cannot be read: str() in the reader's language, `status` the HTTP status."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


# --- who may open which element ---------------------------------------------------------------------------------------------------------------------------

def _row_check(check):
    from ontology_poc_generator.object_types import element_row

    def opens(conn, element_id: str, user) -> bool:
        row = element_row(conn, element_id)
        return row is not None and row['content_json'] is not None and check(conn, row, user)
    return opens


def _type_opens(conn, element_id: str, user) -> bool:
    from ontology_poc_generator.object_types import _visible, element_row
    row = element_row(conn, element_id)
    return row is not None and _visible(conn, row, user)


def _meaning_opens(conn, element_id: str, user) -> bool:
    from ontology_poc_generator.object_types import TYPE_PREFIX
    return _type_opens(conn, TYPE_PREFIX + element_id.split(':')[1], user)


def _dataset_opens(conn, element_id: str, user) -> bool:
    from ontology_poc_generator.type_access import dataset_hidden
    name = element_id.split(':', 1)[1]
    return not dataset_hidden(conn, name.rpartition('@')[0] if element_id.startswith('deleted:') else name, user)


def _memory_opens(conn, element_id: str, user) -> bool:
    """A line about a memory item is the reader's only when they may be given the item (memory_items)."""
    from ontology_poc_generator import memory_items
    return memory_items.opens(conn, element_id, user)


def _readers() -> dict:
    """Element-id prefix -> whether this person may open that element, as its own page decides. A prefix not here is the admins' (default deny)."""
    from ontology_poc_generator.derived_properties import derived_visible
    from ontology_poc_generator.object_actions import action_visible
    from ontology_poc_generator.object_relations import _relation_visible
    from ontology_poc_generator.object_types import ACTION_PREFIX, DERIVED_PREFIX, ENUM_PREFIX, PIPELINE_PREFIX, RELATION_PREFIX, TYPE_PREFIX, VIEW_PREFIX
    from ontology_poc_generator.object_views import view_visible
    from ontology_poc_generator.workspace_pipelines import pipeline_visible
    return {TYPE_PREFIX: _type_opens, ENUM_PREFIX: _meaning_opens, VIEW_PREFIX: _row_check(view_visible), RELATION_PREFIX: _row_check(_relation_visible),
            DERIVED_PREFIX: _row_check(derived_visible), ACTION_PREFIX: _row_check(action_visible), PIPELINE_PREFIX: _row_check(pipeline_visible),
            'dataset:': _dataset_opens, 'deleted:': _dataset_opens, 'memory:': _memory_opens}


_READERS: dict | None = None   # ELEMENT_READERS, made at first use (the modules it names read this one's neighbours)


def element_reader(element_id: str | None):
    """ELEMENT_READERS' check for this element id's prefix, None for a prefix it does not name."""
    global _READERS
    if _READERS is None:
        _READERS = _readers()
    if not element_id:
        return None
    return next((check for prefix, check in _READERS.items() if element_id.startswith(prefix)), None)


def _scope(user) -> str:
    if user is None or (user.get('role') == 'admin' and user.get('token_id') is None):
        return 'admin'
    if user.get('token_id') is not None:
        return 'token'
    return 'builder' if user.get('role') in ('builder', 'admin') else 'viewer'


# --- filters and the cursor -------------------------------------------------------------------------------------------------------------------------------

def read_filters(query: dict) -> dict:
    """The filter of a request's query ({key: [values]} as parse_qs gives it): who (an account id), token (a token id), element (an element id), kind (the
    line's change), from and to (a date or an ISO time; `to` takes the whole of a day it names). AuditRefused on a value that cannot be read."""
    first = lambda key: (query.get(key) or [''])[0].strip()
    out = {}
    for key in ('who', 'token'):
        if first(key):
            if not _NUMBER.fullmatch(first(key)):   # ASCII digits only: str.isdigit() also takes ² and other digits int() refuses
                raise AuditRefused(tr(f'{key} 要写成编号', f'{key} must be a number'))
            out[key] = int(first(key))
    for key in ('element', 'kind'):
        if first(key):
            out[key] = first(key)[:300]
    for key in ('from', 'to'):
        if first(key):
            if not _TIME.fullmatch(first(key)):
                raise AuditRefused(tr(f'{key} 要写成日期，例如 2026-12-01', f'{key} must be a date, for example 2026-12-01'))
            out[key] = first(key).replace(' ', 'T')
    return out


def _reader_key(user) -> str:
    return 'local' if user is None else f'{user.get("id")}:{user.get("token_id")}'


def _pad(nonce: bytes, n: int) -> bytes:
    out, i = b'', 0
    while len(out) < n:
        out += hmac.new(_CURSOR_KEY, b'pad' + nonce + i.to_bytes(4, 'big'), hashlib.sha256).digest()
        i += 1
    return out[:n]


def _sign(user, filters: dict, at: str, rowid: int) -> str:
    """The cursor to the lines after (at, rowid), newest first: sealed (a keystream of this process's key) so a non-admin does not read a row number in it,
    and signed for this reader and this filter."""
    nonce = secrets.token_bytes(12)
    plain = json.dumps([at, rowid], separators=(',', ':')).encode()
    sealed = bytes(a ^ b for a, b in zip(plain, _pad(nonce, len(plain))))
    mac = hmac.new(_CURSOR_KEY, json.dumps([_reader_key(user), sorted(filters.items())], separators=(',', ':')).encode() + nonce + sealed, hashlib.sha256).digest()[:16]
    return base64.urlsafe_b64encode(nonce + sealed + mac).decode().rstrip('=')


def read_cursor(user, filters: dict, cursor: str | None) -> tuple[str, int] | None:
    if not cursor:
        return None
    refused = AuditRefused(tr('这一页的位置不对，请从第一页重新看', 'This page position is not valid. Start again from the first page'))
    try:
        raw = base64.urlsafe_b64decode(cursor + '=' * (-len(cursor) % 4))
    except (ValueError, TypeError):
        raise refused from None
    if len(raw) < 12 + 16 + 2:
        raise refused
    nonce, sealed, mac = raw[:12], raw[12:-16], raw[-16:]
    want = hmac.new(_CURSOR_KEY, json.dumps([_reader_key(user), sorted(filters.items())], separators=(',', ':')).encode() + nonce + sealed, hashlib.sha256).digest()[:16]
    if not hmac.compare_digest(want, mac):
        raise refused
    try:
        at, rowid = json.loads(bytes(a ^ b for a, b in zip(sealed, _pad(nonce, len(sealed)))))
    except (ValueError, TypeError):
        raise refused from None
    if not isinstance(at, str) or not isinstance(rowid, int):
        raise refused
    return at, rowid


# --- the lines --------------------------------------------------------------------------------------------------------------------------------------------

def _generic_text(change: str, before: str | None, after: str | None) -> str:
    """A line about no element (an account, a setting, a sign-in, the log itself) as words: what changed from what to what, or its details."""
    try:
        detail = json.loads(after) if after else {}
    except ValueError:
        detail = {}
    detail = detail if isinstance(detail, dict) else {'value': detail}
    if 'from' in detail and 'to' in detail:
        return f'{detail["from"]} → {detail["to"]}'
    return tr('；', '; ').join(f'{k}: {v}' for k, v in detail.items() if v is not None)


def _element_text(view: dict) -> str:
    if view.get('text'):
        return str(view['text'])
    if view.get('reason'):
        return str(view['reason'])
    if view.get('from') or view.get('to'):
        return f'{view.get("from") or ""} → {view.get("to") or ""}'
    return ''


def _accounts(conn) -> set[int]:
    return {i for (i,) in conn.execute('SELECT id FROM user')}


def _line(conn, row: tuple, user, scope: str, caches: dict) -> dict | None:
    """One stored line as this reader reads it, or None when it is not theirs."""
    from ontology_poc_generator.object_types import line_view
    rowid, at, who, element, change, before, after, user_id, token, via_token, ip = row
    me = None if user is None else user.get('id')
    check = element_reader(element)
    view = None
    if check is not None:
        opened = caches.setdefault('opens', {})
        if scope != 'admin' and not opened.setdefault(element, check(conn, element, user)):
            return None
        view = line_view(conn, (at, who, element, change, before, after, via_token), user, caches)
        if view is None:
            return None
    elif scope == 'builder' and user_id != me:   # about no element anyone opens: an admin's, or one's own
        return None
    if scope != 'admin' and element and element.startswith('memory:'):   # a line about a memory item is the reader's only when the item's own log line it was written with is
        from ontology_poc_generator import memory_items
        if not memory_items.line_opens(conn, element, after, user):
            return None
    own = me is not None and user_id == me
    accounts = caches.get('accounts')
    if accounts is None:
        accounts = caches['accounts'] = _accounts(conn)
    line = {'at': at, 'who': who, 'user_id': user_id, 'account_removed': user_id is not None and user_id not in accounts,
            'token': None if token is None and via_token is None else {'id': token if scope == 'admin' or own else None, 'label': via_token},
            'element_id': element, 'change': change, 'text': _element_text(view) if view is not None else _generic_text(change, before, after), 'view': view}
    if scope == 'admin':
        line['n'] = rowid
    if ip and (scope == 'admin' or (own and scope != 'token')):
        line['ip'] = ip
    return line


def _elements(conn, user, caches: dict) -> tuple[list[str], list[str]]:
    """(the element ids in the log this reader may open, every element id in the log a page decides on), each element judged once (log_element indexed)."""
    opened = caches.setdefault('opens', {})
    opens, decided = [], []
    from ontology_poc_generator import memory_items
    with memory_items.one_call():   # the named things of the workspace are read once for all the memory elements, not once for each
        for (element,) in conn.execute('SELECT DISTINCT element_id FROM log WHERE element_id IS NOT NULL'):
            check = element_reader(element)
            if check is None:
                continue
            decided.append(element)
            if opened.setdefault(element, check(conn, element, user)):
                opens.append(element)
    return opens, decided


def _where(conn, filters: dict, user, scope: str, caches: dict) -> tuple[str, list]:
    """The filter, and for a non-admin the per-line rules SQL can apply (the elements they may open; about no such element, for a builder only their own
    lines), so Python reads only lines it may show; line_view's redactions stay in Python."""
    clauses, params = [], []
    for key, column in (('who', 'user_id'), ('token', 'token_id'), ('element', 'element_id'), ('kind', 'change')):
        if key in filters:
            clauses.append(f'{column} = ?')
            params.append(filters[key])
    if 'from' in filters:
        clauses.append('time >= ?')
        params.append(filters['from'])
    if 'to' in filters:
        clauses.append('time <= ?')
        params.append(filters['to'] + '\uffff')   # a date names the whole of its day
    if scope == 'viewer':
        clauses.append('user_id = ?')
        params.append(user['id'])
    elif scope == 'token':
        clauses.append('token_id = ?')
        params.append(user['token_id'])
    if scope != 'admin':
        opens, decided = _elements(conn, user, caches)
        other = '(element_id IS NULL OR element_id NOT IN (SELECT value FROM json_each(?)))'
        if scope == 'builder':
            other += ' AND user_id = ?'
        clauses.append(f'(element_id IN (SELECT value FROM json_each(?)) OR ({other}))')
        params += [json.dumps(opens), json.dumps(decided)] + ([user['id']] if scope == 'builder' else [])
    return ' AND '.join(clauses) or '1 = 1', params


def lines_for(conn, user, filters: dict, start: tuple[str, int] | None = None):
    """Every line this reader may read under this filter, newest first (time, then the order written), after `start` (a cursor's (time, row number)):
    (the line, its row number). The listing's pages and the export both read this one generator, so the export is the pages joined. Past SCAN_BOUND lines
    read from SQL, the rest is read in a heavy_work slot."""
    scope = _scope(user)
    caches = {}
    where, params = _where(conn, filters, user, scope, caches)
    if start is not None:
        where += ' AND (time < ? OR (time = ? AND rowid < ?))'
        params += [start[0], start[0], start[1]]
    read = 0
    for row in conn.execute(f'{_SELECT} WHERE {where} ORDER BY time DESC, rowid DESC', params):
        read += 1
        if read == SCAN_BOUND + 1:
            heavy_work.need()
        line = _line(conn, row, user, scope, caches)
        if line is not None:
            yield line, row[0]


def listing(conn, user, query: dict) -> dict:
    """GET /api/workspace/audit: {lines, more}: at most PAGE lines, newest first, and the cursor to the next page (None at the end). One read transaction."""
    filters = read_filters(query)
    start = read_cursor(user, filters, (query.get('after') or [''])[0])

    def read():
        lines = []
        for line, rowid in lines_for(conn, user, filters, start):
            lines.append((line, rowid))
            if len(lines) > PAGE:
                break
        more = None
        if len(lines) > PAGE:
            lines = lines[:PAGE]
            more = _sign(user, filters, lines[-1][0]['at'], lines[-1][1])
        return {'lines': [line for line, _ in lines], 'more': more}
    return downloads.read_once(conn, read)


def csv_row(line: dict, admin: bool) -> list[str]:
    """A line as the export writes it: time, who, token, element, kind, text, and for an admin the address; each cell as the dataset CSV writes it."""
    from ontology_poc_generator.workspace_datasets import _csv_cell
    who = line['who'] + (tr('（已删除的账号）', ' (removed account)') if line.get('account_removed') else '')
    cells = [line['at'], who, (line['token'] or {}).get('label') or '', line['element_id'] or '', line['change'], line['text']]
    if admin:
        cells.append(line.get('ip') or '')
    return [str(_csv_cell(c)) for c in cells]


def csv_header(admin: bool) -> list[str]:
    """The export's header row, each cell as the dataset CSV writes it (a header is a cell too)."""
    from ontology_poc_generator.workspace_datasets import _csv_cell
    names = [tr('时间', 'time'), tr('谁', 'who'), tr('令牌', 'token'), tr('元素', 'element'), tr('类别', 'kind'), tr('内容', 'text')] + ([tr('地址', 'ip')] if admin else [])
    return [str(_csv_cell(n)) for n in names]


def export(conn, user, query: dict) -> tuple[bytes, str, dict]:
    """GET /api/workspace/audit/export: (the CSV, its file name, its headers): every line the same filter gives this reader, in the same order, read in one
    transaction; past downloads.MAX_ROWS lines refused (413). An admin's carries the chain's head (lines:hash12), so a kept export can catch a later
    truncation."""
    filters = read_filters(query)
    admin = _scope(user) == 'admin'
    heavy_work.need()   # up to downloads.MAX_ROWS lines: in a slot, taken before the read transaction

    def read():
        rows = []
        for line, _ in lines_for(conn, user, filters):
            rows.append(csv_row(line, admin))
            if len(rows) > downloads.MAX_ROWS:
                downloads._bounded(len(rows))
        headers = {}
        if admin:
            count = conn.execute('SELECT COUNT(*) FROM log').fetchone()[0]
            headers['X-OntoPoc-Audit-Head'] = f'{count}:{log_chain.head(conn)[:12]}'
        return rows, headers
    rows, headers = downloads.read_once(conn, read)
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(csv_header(admin))
    writer.writerows(rows)
    stamp = datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')
    return out.getvalue().encode('utf-8-sig'), f'audit-{stamp}.csv', headers


# --- the chain check ------------------------------------------------------------------------------------------------------------------------------------

def verify(conn) -> dict:
    """GET /api/workspace/audit/verify (an admin's): every line walked once, in the order written, in one read transaction. {lines, head, first_break: the row
    number of the first line that does not follow, None when all do; breaks: how many do not; sealed_at_upgrade: how many lines were sealed at the upgrade,
    not when written}. A line does not follow when its hash is missing or is not the one its body and the line before give, when its address does not
    match its digest or its erased address no later erasure covers, when it is a start line after the first (or there is none), or when its element is not
    the one the removals imply. A dataset's removal renamed its lines (dataset:<name> to deleted:<name>@<time>): such a line is read under its old id when
    it came before that removal and after the one before it of the same name; a line still under the old id from before a later removal of it, or a
    renamed one outside that span, is a break, and so is the removal line itself when the lines it says it renamed (how many, first, last) are not those."""
    heavy_work.need()

    def walk():
        renames, removals, erased, sealed, starts = {}, {}, [], 0, []
        for element, change, after, rowid in conn.execute("SELECT element_id, change, after_json, rowid FROM log WHERE change IN ('deleted', ?, ?)", (IPS_ERASED, CHAIN_STARTED)):
            try:
                detail = json.loads(after) if after else {}
            except ValueError:
                detail = {}
            detail = detail if isinstance(detail, dict) else {}
            if change == 'deleted' and isinstance(detail.get('renamed_from'), str) and element and element.startswith('deleted:'):
                renames[rowid] = {'element': element, 'from': detail['renamed_from'], 'said': detail, 'seen': []}   # by the removal's row: removals of one
                removals.setdefault(detail['renamed_from'], []).append(rowid)   # name in one second share their id
            elif change == IPS_ERASED and element == AUDIT_ELEMENT:
                erased.append((rowid, str(detail.get('before') or '')))
            elif change == CHAIN_STARTED and element == AUDIT_ELEMENT:
                starts.append(rowid)
                if len(starts) == 1:
                    sealed = int(detail.get('sealed') or 0)
        for at in removals.values():
            at.sort()
        erased.sort()
        latest = []   # latest[i]: the latest cut-off of the erasures from erased[i] on
        for _, before in reversed(erased):
            latest.append(max(before, latest[-1]) if latest else before)
        latest.reverse()
        at_rows = [r for r, _ in erased]

        def covered(rowid: int, at: str) -> bool:
            later = bisect_right(at_rows, rowid)
            return later < len(erased) and at < latest[later]

        def next_removal(old: str, rowid: int) -> int | None:
            at = removals.get(old) or []
            i = bisect_right(at, rowid)
            return at[i] if i < len(at) else None
        renamed_to = {r['element']: r['from'] for r in renames.values()}   # a removal's id -> the id its lines had
        previous, lines, bad = GENESIS, 0, []
        for row in conn.execute(f'SELECT rowid, {", ".join(BODY)}, ip, ip_salt, hash FROM log ORDER BY rowid'):
            rowid, values, ip, salt, stored = row[0], list(row[1:11]), row[11], row[12], row[13]
            lines += 1
            element = values[2]
            placed = True
            if element in renamed_to and rowid not in renames:   # a renamed line: read under its old id, if the next removal of that name renamed it to this
                at = next_removal(renamed_to[element], rowid)
                placed = at is not None and renames[at]['element'] == element
                if placed:
                    values[2] = renames[at]['from']
                    renames[at]['seen'].append(rowid)
            elif element in removals:   # under a removed dataset's id: only after its last removal
                placed = next_removal(element, rowid) is None
            ok = stored is not None and placed
            if stored is not None:
                ok = ok and link(previous, values) == stored
                digest = values[9]
                if ip is not None or salt is not None:
                    ok = ok and None not in (ip, salt, digest) and address_digest(salt, ip) == digest
                elif digest is not None:
                    ok = ok and covered(rowid, values[0])
                previous = stored
            if values[3] == CHAIN_STARTED and values[2] == AUDIT_ELEMENT and starts and rowid != starts[0]:
                ok = False
            if not ok:
                bad.append(rowid)
        for at, rename in renames.items():
            said, seen = rename['said'], rename['seen']
            if 'lines' in said and (said['lines'], said.get('first'), said.get('last')) != (len(seen), seen[0] if seen else None, seen[-1] if seen else None):
                bad.append(at)
        if lines and not starts:
            bad.append(conn.execute('SELECT MIN(rowid) FROM log').fetchone()[0])
        bad = sorted(set(bad))
        return {'lines': lines, 'head': previous if previous != GENESIS else '', 'first_break': bad[0] if bad else None, 'breaks': len(bad), 'sealed_at_upgrade': sealed}
    if conn.in_transaction:
        return walk()
    return downloads.read_once(conn, walk)


# --- addresses ------------------------------------------------------------------------------------------------------------------------------------------

def ip_days() -> int:
    try:
        return max(1, int(os.environ.get('ONTOPOC_AUDIT_IP_DAYS') or DEFAULT_IP_DAYS))
    except ValueError:
        return DEFAULT_IP_DAYS


def erase_addresses(conn, now: datetime | None = None, days: int | None = None) -> int:
    """Blanks the address and its salt on lines older than `days` (ip_days()), under the write lock, and writes one chained line {before, lines} saying so;
    the digest stays, so the chain holds. Returns how many lines lost their address."""
    now = now or datetime.now(timezone.utc)
    before = (now - timedelta(days=days or ip_days())).isoformat(timespec='seconds')
    conn.execute('BEGIN IMMEDIATE')
    try:
        erased = conn.execute('UPDATE log SET ip = NULL, ip_salt = NULL WHERE ip IS NOT NULL AND time < ?', (before,)).rowcount
        if erased:
            log_chain.append(conn, datetime.now(timezone.utc).isoformat(timespec='seconds'), 'OntoPoc', AUDIT_ELEMENT, IPS_ERASED, None,
                             json.dumps({'before': before, 'lines': erased}), None, via_token=None, token=None, ip=None)
        conn.execute('COMMIT')
    except BaseException:
        conn.execute('ROLLBACK')
        raise
    return erased


def daily(conn, now: datetime | None = None) -> None:
    """The daily pass: old addresses erased, then the chain's head printed to the service log, which the system journal keeps apart from the database."""
    erase_addresses(conn, now)
    count = conn.execute('SELECT COUNT(*) FROM log').fetchone()[0]
    print(f'audit head {count} {log_chain.head(conn)}', flush=True)


def daily_loop(open_conn, stop: threading.Event, every: float = 24 * 3600) -> None:
    """daily() now and then once a day until stop is set; an error is printed and the next day tries again."""
    while not stop.is_set():
        try:
            conn = open_conn()
            try:
                daily(conn)
            finally:
                conn.close()
        except Exception as exc:
            print(f'audit pass failed with {type(exc).__name__}: {exc}', file=sys.stderr, flush=True)
        stop.wait(every)
