"""Agent links (A11): a confirmed agent profile (agent_profiles) published by a builder to named people, until a time, through a link.

A link adds nobody's access to anything. Asking through it (POST /api/workspace/ask {question, link}) is the reader's own ask through the profile
(workspace_questions.ask with the profile, as agent_profiles.for_asking gives it): the reader's scope, row rules, the columns kept from them and their type
lists, cut to the profile's scope; every refusal before and after the model as before. What the link adds is who may use it, until when, and a record of each
answer (profile_link_use: the link, the reader, the profile version, the question).

  - The link is not a bearer credential. The reader must be signed in at the page and named in it; a token cannot use it (403). Anyone else who holds it, and
    anyone holding a link that is not there, a wrong secret or a malformed one, reads the same 404: the link does not say that the profile exists.
  - The token is '<link id>.<secret>': the secret is 32 random bytes (secrets.token_urlsafe), shown once, to the publisher, and kept only as its SHA-256. It is
    never written to the log, a record or the answer; the page puts it after the # of an address, which a browser does not send to the service.
  - A link lives at most MAX_LIFE_DAYS (365) from when it was published: extending past that is refused, and a new link is published instead.
  - A link is not an access boundary: a confirmed profile is open to everyone who may ask, by its name (agent_profiles.visible), so revoking a link or
    letting it run out stops that link only. A profile that is gone (no route deletes one today) makes its links refuse as gone (410) and list as deleted.
    A profile whose access list does not name a reader (agent_profiles.open_to) reads to that reader exactly as a profile that is gone: the same 410 and
    message, listed as deleted, with no profile id or name (a deleted one is listed without them too); it answers again if the list names them later.
    Publishing to someone the list does not name is refused (400).
  - Expired or revoked: refused (410) to the people it names. Revoked is final, and refused at once: the check is made again, under the write lock, as the
    answer is kept, so an answer the model was writing when the link was revoked is not returned or kept.
  - A profile edited after publishing (decided here): the link asks through the profile's current confirmed version. While an edit waits for confirmation it is
    refused (409), as asking through the profile is; once someone confirms the edit, it answers with the new version, and each answer records the version.

Publishing, extending and revoking are a person's at the page (access.SIGNED_IN_POSTS). A builder publishes a confirmed profile they may see; the publisher or an
admin extends a link; any builder revokes one (taking access away, as sending back is open to any builder). Each is a line of the log, without the secret."""
from __future__ import annotations

import contextlib
import hashlib
import hmac
import json
import re
import secrets
from datetime import datetime, timedelta, timezone

from ontology_poc_generator.accounts import list_users
from ontology_poc_generator.agent_profiles import ProfileRefused, open_to, profile_id, visible
from ontology_poc_generator.lang import tr
from ontology_poc_generator.object_types import ENGLISH_NAME, element_row
from ontology_poc_generator.workspace_store import log_line

MAX_DAYS = 90
MAX_LIFE_DAYS = 365   # a link's whole life, from when it was published: extending never goes past it, so a link is looked at again at least once a year
MAX_READERS = 50
MAX_OPEN = 50   # links of one profile that are not revoked
TOKEN = re.compile(r'([1-9][0-9]{0,11})\.([A-Za-z0-9_-]{40,64})')
# Made with the first link, not with the workspace: a workspace that never shares an agent keeps exactly the tables it had (the golden walks dump every table).
# Every answer through a link is kept in profile_link_use with the reader, the profile version it used and the question.
TABLES = ('''CREATE TABLE IF NOT EXISTS profile_link (
    id INTEGER PRIMARY KEY AUTOINCREMENT, profile TEXT NOT NULL, profile_name TEXT NOT NULL, secret_sha256 TEXT NOT NULL, readers_json TEXT NOT NULL,
    published_by TEXT NOT NULL, published_by_user_id INTEGER, published_at TEXT NOT NULL, expires_at TEXT NOT NULL,
    extended_by TEXT, extended_at TEXT, revoked_by TEXT, revoked_by_user_id INTEGER, revoked_at TEXT)''',
          '''CREATE TABLE IF NOT EXISTS profile_link_use (
    id INTEGER PRIMARY KEY AUTOINCREMENT, link_id INTEGER NOT NULL REFERENCES profile_link(id), question_id INTEGER, user_id INTEGER, asked_by TEXT,
    profile_version INTEGER NOT NULL, asked_at TEXT NOT NULL)''')


def _refuse(zh: str, en: str, status: int = 400):
    raise ProfileRefused(tr(zh, en), status)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _stamp(moment: datetime) -> str:
    return moment.isoformat(timespec='seconds')


def _builder(user: dict | None) -> bool:
    return user is None or user.get('role') in ('builder', 'admin')


def _hash(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


@contextlib.contextmanager
def _writing(conn):
    """A transaction that reads, then writes: the write lock from its first statement (BEGIN IMMEDIATE)."""
    conn.execute('BEGIN IMMEDIATE')
    try:
        yield
        conn.execute('COMMIT')
    except BaseException:
        conn.execute('ROLLBACK')
        raise


@contextlib.contextmanager
def _one_moment(conn):
    """Reads of several things as one moment of the file (a deferred read transaction); inside a caller's transaction, that one."""
    if conn.in_transaction:
        yield
        return
    conn.execute('BEGIN')
    try:
        yield
    finally:
        conn.execute('COMMIT')


def _made(conn) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'profile_link'").fetchone() is not None


def _row(conn, link_id) -> dict | None:
    if not _made(conn):
        return None
    cursor = conn.execute('SELECT * FROM profile_link WHERE id = ?', (link_id,))
    found = cursor.fetchone()
    return dict(zip([c[0] for c in cursor.description], found)) if found else None


def _readers(row: dict) -> list[int]:
    return json.loads(row['readers_json'])


def _state(conn, row: dict, now: datetime, reader: dict | None = None) -> str:
    """revoked, expired, deleted, waiting or active; for a `reader` the profile's access list leaves out, deleted (as if it were not there)."""
    if row['revoked_at']:
        return 'revoked'
    if datetime.fromisoformat(row['expires_at']) <= now:
        return 'expired'
    profile = element_row(conn, profile_id(row['profile']))
    if profile is None:   # no route deletes a profile; should its row ever go, its links say so rather than wait for a confirmation that cannot come
        return 'deleted'
    if reader is not None and not open_to(conn, profile, reader):
        return 'deleted'
    return 'active' if profile['state'] == 'confirmed' else 'waiting'


# --- what a person writes ---------------------------------------------------------------------------------------------------------------------------------

def _days(value) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= MAX_DAYS:
        _refuse(f'days 写 1 到 {MAX_DAYS} 的整数：链接用多少天', f'days is a whole number from 1 to {MAX_DAYS}: how many days the link lasts')
    return value


def _link_id(value) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        _refuse('link 写链接的编号', 'link is the number of a link')
    return value


def _people(conn, value) -> list[int]:
    """The readers as written: 1 to MAX_READERS different people, each an account that is not disabled."""
    if not isinstance(value, list) or not value or len(value) > MAX_READERS or not all(isinstance(v, int) and not isinstance(v, bool) for v in value):
        _refuse(f'readers 写 1 到 {MAX_READERS} 个人的编号', f'readers is a list of 1 to {MAX_READERS} people\'s ids')
    if len(set(value)) != len(value):
        _refuse('readers 里有重复的人', 'readers names someone twice')
    active = {u['id'] for u in list_users(conn) if not u['disabled']}
    unknown = [v for v in value if v not in active]
    if unknown:
        _refuse(f'没有这些人，或他们的账号已停用：{"、".join(map(str, unknown))}', f'No such people, or their accounts are disabled: {", ".join(map(str, unknown))}')
    return value


def publish(conn, user: dict | None, payload: dict, who: str | None) -> dict:
    """POST /api/workspace/profile-links {profile, readers, days}: a new link to a confirmed profile, for the people named, for so many days. Returns the link and
    its token, the one time the token is shown. {link, days}: extends that link (extend)."""
    if not _builder(user):
        _refuse('分享智能体要搭建者', 'Sharing an agent needs a builder', 403)
    if not isinstance(payload, dict):
        _refuse('要写成一个对象', 'Send an object')
    if 'link' in payload:
        return extend(conn, user, payload, who)
    extra = sorted(set(payload) - {'profile', 'readers', 'days', 'who'})   # who: the name typed under --no-auth (the server's signer)
    if extra:
        _refuse(f'分享链接没有这些字段：{"、".join(extra)}', f'An agent link has no field {", ".join(extra)}')
    english = payload.get('profile')
    if not isinstance(english, str) or not ENGLISH_NAME.fullmatch(english):
        _refuse('profile 写智能体配置的英文名', 'profile is the English name of an agent profile')
    days = _days(payload.get('days'))
    secret = secrets.token_urlsafe(32)
    with _writing(conn):
        for statement in TABLES:   # inside the transaction: a refused publish takes them back, and a workspace that never shared keeps its tables
            conn.execute(statement)
        readers = _people(conn, payload.get('readers'))
        row = element_row(conn, profile_id(english))
        if not visible(row, user, conn):
            _refuse('没有这个智能体配置', 'There is no such agent profile', 404)
        if row['state'] != 'confirmed':
            _refuse('只能分享已确认的智能体配置：它在等人确认', 'Only a confirmed agent profile can be shared: this one waits for confirmation', 409)
        people = {u['id']: u for u in list_users(conn)}
        outside = [people[r]['display_name'] for r in readers if r in people and not open_to(conn, row, people[r])]
        if outside:   # a link adds nobody to the profile's access list
            _refuse(f'这些人不在这个智能体的使用名单上：{"、".join(outside)}', f'These people are not on the list of who may use this agent: {", ".join(outside)}')
        if conn.execute('SELECT COUNT(*) FROM profile_link WHERE profile = ? AND revoked_at IS NULL', (english,)).fetchone()[0] >= MAX_OPEN:
            _refuse(f'一个智能体最多 {MAX_OPEN} 个没撤回的链接：先撤回不用的', f'An agent has at most {MAX_OPEN} links that are not revoked: revoke the ones not in use first', 409)
        now = _now()
        name = json.loads(row['content_json'])['name']
        cursor = conn.execute('INSERT INTO profile_link(profile, profile_name, secret_sha256, readers_json, published_by, published_by_user_id, published_at, expires_at) '
                              'VALUES (?, ?, ?, ?, ?, ?, ?, ?)', (english, name, _hash(secret), json.dumps(readers), who or '', user and user.get('id'),
                                                                 _stamp(now), _stamp(now + timedelta(days=days))))
        link_id = cursor.lastrowid
        log_line(conn, who or '', row['element_id'], 'link_published', after={'link': link_id, 'readers': readers, 'expires_at': _stamp(now + timedelta(days=days))})
    return {'link': _view(conn, _row(conn, link_id), _names(conn), _now()), 'token': f'{link_id}.{secret}'}


def extend(conn, user: dict | None, payload: dict, who: str | None) -> dict:
    """{link, days}: the link lasts so many days from now. Its publisher or an admin; a revoked link stays revoked (publish a new one)."""
    extra = sorted(set(payload) - {'link', 'days', 'who'})
    if extra:
        _refuse(f'延长链接只写 link 和 days，没有：{"、".join(extra)}', f'Extending a link takes link and days only, not {", ".join(extra)}')
    link_id, days = _link_id(payload.get('link')), _days(payload.get('days'))
    with _writing(conn):
        row = _row(conn, link_id)
        if row is None:
            _refuse('没有这个链接', 'There is no such link', 404)
        if row['revoked_at']:
            _refuse('撤回的链接不能再延长：要分享，就发一个新的', 'A revoked link cannot be extended: to share again, publish a new one', 409)
        if element_row(conn, profile_id(row['profile'])) is None:
            _refuse('这个链接分享的智能体已经删除了，不能再延长', 'The agent this link shares was deleted, so the link cannot be extended', 409)
        if user is not None and user.get('role') != 'admin' and user.get('id') != row['published_by_user_id']:
            _refuse(f'只有发出它的人（{row["published_by"]}）或管理员能延长这个链接', f'Only who published it ({row["published_by"]}) or an admin can extend this link', 403)
        until = _stamp(_now() + timedelta(days=days))
        ceiling = datetime.fromisoformat(row['published_at']) + timedelta(days=MAX_LIFE_DAYS)
        if datetime.fromisoformat(until) > ceiling:
            _refuse(f'一个链接从发布起最多用 {MAX_LIFE_DAYS} 天：这个最晚到 {_stamp(ceiling)[:10]}。要用得更久，就发一个新的链接（会再看一遍分享给谁）',
                    f'A link lasts at most {MAX_LIFE_DAYS} days from when it was published: this one until {_stamp(ceiling)[:10]} at the latest. To share for longer, publish a new link (and look again at whom it names)')
        conn.execute('UPDATE profile_link SET expires_at = ?, extended_by = ?, extended_at = ? WHERE id = ?', (until, who or '', _stamp(_now()), link_id))
        log_line(conn, who or '', profile_id(row['profile']), 'link_extended', before={'link': link_id, 'expires_at': row['expires_at']}, after={'link': link_id, 'expires_at': until})
    return {'link': _view(conn, _row(conn, link_id), _names(conn), _now(), user)}


def revoke(conn, user: dict | None, payload: dict, who: str | None) -> dict:
    """POST /api/workspace/profile-links/revoke {link}: any builder; from then on the link is refused, at once."""
    if not _builder(user):
        _refuse('撤回链接要搭建者', 'Revoking a link needs a builder', 403)
    if not isinstance(payload, dict) or sorted(set(payload) - {'link', 'who'}):
        _refuse('撤回链接只写 link', 'Revoking a link takes link only')
    link_id = _link_id(payload.get('link'))
    with _writing(conn):
        row = _row(conn, link_id)
        if row is None:
            _refuse('没有这个链接', 'There is no such link', 404)
        if row['revoked_at']:
            _refuse('这个链接已经撤回了', 'This link is already revoked', 409)
        conn.execute('UPDATE profile_link SET revoked_at = ?, revoked_by = ?, revoked_by_user_id = ? WHERE id = ?', (_stamp(_now()), who or '', user and user.get('id'), link_id))
        log_line(conn, who or '', profile_id(row['profile']), 'link_revoked', after={'link': link_id})
    return {'link': _view(conn, _row(conn, link_id), _names(conn), _now(), user)}


# --- what a person reads ----------------------------------------------------------------------------------------------------------------------------------

def _names(conn) -> dict:
    return {u['id']: u['display_name'] for u in list_users(conn)}


def _named(link: dict) -> dict:
    """A link as listed: one whose profile is gone, or kept from the reader by its access list, names no profile."""
    return {**link, 'profile': None, 'profile_name': None} if link['state'] == 'deleted' else link


def _view(conn, row: dict, names: dict, now: datetime, reader: dict | None = None) -> dict:
    """A link as a builder reads it: never its secret or its hash; to a `reader` its profile's access list leaves out, as a link to a deleted profile."""
    uses = conn.execute('SELECT COUNT(*), MAX(asked_at) FROM profile_link_use WHERE link_id = ?', (row['id'],)).fetchone()
    state = _state(conn, row, now, reader)
    return _named({'id': row['id'], 'profile': row['profile'], 'profile_name': row['profile_name'],
            'readers': [{'id': r, 'name': names.get(r, '?')} for r in _readers(row)],
            'published_by': row['published_by'], 'published_at': row['published_at'], 'expires_at': row['expires_at'],
            'extended_by': row['extended_by'], 'extended_at': row['extended_at'], 'revoked_by': row['revoked_by'], 'revoked_at': row['revoked_at'],
            'state': state, 'uses': uses[0], 'last_used_at': uses[1]})


def listing(conn, user: dict | None) -> dict:
    """GET /api/workspace/profile-links: the links that name this person (shared_with_me: which agent, who published it, until when, its state); for a builder
    also every link with its readers and uses, the people one may name and the limits. Read as one moment."""
    with _one_moment(conn):
        now, me = _now(), (user or {}).get('id')
        rows = [_row(conn, i) for (i,) in conn.execute('SELECT id FROM profile_link ORDER BY id DESC').fetchall()] if _made(conn) else []
        mine = [_named({'id': r['id'], 'profile': r['profile'], 'profile_name': r['profile_name'], 'published_by': r['published_by'], 'expires_at': r['expires_at'],
                        'state': _state(conn, r, now, user)}) for r in rows if me is not None and me in _readers(r)]
        out = {'shared_with_me': mine}
        if _builder(user):
            names = _names(conn)
            out.update(links=[_view(conn, r, names, now, user) for r in rows],
                       people=[{'id': u['id'], 'name': u['display_name']} for u in list_users(conn) if not u['disabled']],
                       limits={'days': MAX_DAYS, 'readers': MAX_READERS})
    return out


# --- asking through one -------------------------------------------------------------------------------------------------------------------------------

def _not_there():
    _refuse('没有这个链接，或者它没有分享给你', 'There is no such link, or it is not shared with you', 404)


def _usable(conn, user: dict | None, given) -> dict:
    """The link row this person may ask through now, or the refusal: a token 403; not there, a wrong secret or not named 404 (all alike); revoked or expired
    410; its profile waiting for confirmation 409."""
    if user is not None and user.get('token_id') is not None:
        _refuse('分享的智能体链接要由被分享的人登录页面打开，令牌不能用（不论令牌的范围）。', 'A shared agent link is opened by the person it names, signed in to the page; a token cannot use it (whatever its scope).', 403)
    found = TOKEN.fullmatch(given) if isinstance(given, str) else None
    row = _row(conn, int(found.group(1))) if found else None
    if row is None or not hmac.compare_digest(row['secret_sha256'], _hash(found.group(2))) or user is None or user.get('id') not in _readers(row):
        _not_there()
    state = _state(conn, row, _now(), user)
    if state == 'revoked':
        _refuse(f'这个链接已经被{row["revoked_by"]}撤回', f'This link was revoked by {row["revoked_by"]}', 410)
    if state == 'expired':
        _refuse(f'这个链接已经过期（{row["expires_at"][:10]}）：可以请{row["published_by"]}延长', f'This link expired on {row["expires_at"][:10]}: {row["published_by"]} can extend it', 410)
    if state == 'deleted':
        _refuse('这个链接分享的智能体已经删除了', 'The agent this link shares was deleted', 410)
    if state == 'waiting':
        _refuse('这个链接分享的智能体改过了，在等人再确认；确认之后链接就按新版本回答', 'The agent this link shares was changed and waits to be confirmed again; once it is, the link answers with the new version', 409)
    return row


def for_asking(conn, user: dict | None, given, profile=None, test=None) -> dict:
    """{'id', 'profile'}: the link this person may ask through now (see _usable) and the English name of its profile. The link names the profile, and is never
    a test chat: an ask that also names a profile or test is refused (400)."""
    if profile is not None or test is not None:
        _refuse('link 不和 profile、test 一起用：链接已经说了是哪个智能体，而且只用已确认的', 'link goes without profile and test: the link says which agent, and only a confirmed one')
    row = _usable(conn, user, given)
    return {'id': row['id'], 'profile': row['profile']}


def kept(conn, user: dict | None, given, keep) -> object:
    """Keep an answer through a link: under the write lock, check the link again (revoked or expired since the ask began: refused, nothing kept), run `keep`
    (which writes the answer and returns its id) and record the use with the profile version the answer used. Returns what `keep` returned."""
    with _writing(conn):
        row = _usable(conn, user, given)
        question_id, version = keep()
        conn.execute('INSERT INTO profile_link_use(link_id, question_id, user_id, asked_by, profile_version, asked_at) VALUES (?, ?, ?, ?, ?, ?)',
                     (row['id'], question_id, user['id'], user.get('display_name'), version, _stamp(_now())))
    return question_id
