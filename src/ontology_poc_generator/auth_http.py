"""The sign-in gate in front of every route, and the routes for accounts (/api/auth/*, /api/users*).

A request is admitted when its Host and (for a POST) its Origin are ones this service was configured for, and the role of the person
behind its session cookie or API token is enough for the route (access.py). With no_auth the service keeps its old local-only behaviour
and every request is the built-in local admin: for trials and tests on one's own machine, never for a shared one.
"""
from __future__ import annotations

from ontology_poc_generator.lang import tr
import base64
import hashlib
import hmac
import json

import os
import re
import secrets
import threading
import time
from http.cookies import CookieError, SimpleCookie
from pathlib import Path
from urllib.parse import urlsplit

from ontology_poc_generator import accounts, rights
from ontology_poc_generator.accounts import transaction
from ontology_poc_generator.actor import set_actor
from ontology_poc_generator.reader_rows import act_as
from ontology_poc_generator.access import PUBLIC, UNLIMITED, allows, read_token_allows, required_role, route_cap, token_allows
from ontology_poc_generator.workspace_store import open_workspace

COOKIE = 'ontopoc_session'
LOCAL_USER = {'id': None, 'username': '本机', 'display_name': '本机', 'role': 'admin', 'disabled': False, 'must_change': False,
              'created_at': None, 'last_login_at': None, 'provider': 'local'}
LOOPBACK = ('127.0.0.1', 'localhost')
LOOPBACK_ADDRESSES = ('127.0.0.1', '::1')   # the peer a proxy on this machine connects from
PROXY_HEADERS = ('X-Forwarded-For', 'X-Forwarded-Host', 'X-Forwarded-Proto', 'Forwarded', 'X-Real-IP', 'Via')   # a client that reaches the service itself sends none of these
AUTH_BODY = 4096   # the biggest body any /api/auth/* or /api/users* request needs, read before anyone is signed in
STILL_NEEDED = ('/api/auth/me', '/api/auth/logout', '/api/auth/password')   # what a person who must change their password may still do
DEFAULT_FEEDBACK_URL = 'https://github.com/Longado/ontopoc/issues/new'
# The first admin from the page: a one-time setup code, made at start while no account exists, written to the log and to SETUP_FILE in the data folder (this account
# only) and never served. It ends when the first admin exists, when the service restarts (a new one is made) and after SETUP_TTL seconds.
SETUP_PATH = '/api/auth/setup'
SETUP_FILE = 'first-admin-code'
SETUP_TTL = 30 * 60
SETUP_BYTES = 20   # 160 random bits, written as 32 base32 letters in groups of four
SETUP_LIMIT_KEY = 'setup:first-admin'   # its tries are counted by the sign-in limiter under this key; a colon cannot be in an account name


def new_setup_code() -> str:
    letters = base64.b32encode(secrets.token_bytes(SETUP_BYTES)).decode()
    return '-'.join(letters[i:i + 4] for i in range(0, len(letters), 4))


def _setup_digest(code: str) -> bytes:
    """The code as typed, without spaces or dashes and in capitals, hashed: compared in constant time whatever its length."""
    return hashlib.sha256(re.sub(r'[\s-]', '', code).upper().encode()).digest()


def feedback_url() -> str:
    """Where the page's "Send feedback" link goes: ONTOPOC_FEEDBACK_URL when it is a plain http(s) address (no spaces, no name or password
    in it: the address is shown to everyone who signs in, and on a public demo to everyone), else the project's issue form."""
    value = os.environ.get('ONTOPOC_FEEDBACK_URL', '').strip()
    parts = urlsplit(value)
    usable = parts.scheme in ('http', 'https') and parts.netloc and '@' not in parts.netloc and not any(c.isspace() for c in value)
    return value if usable else DEFAULT_FEEDBACK_URL


def not_here() -> str:
    return tr('这个服务没有开登录（--no-auth），没有账号可管理', 'This service runs without sign-in (--no-auth), so there are no accounts to manage')
def no_token() -> str:
    return tr('这个操作要用登录后的页面做，不能用令牌', 'This needs the signed-in page; a token cannot do it')
def person_only(path: str) -> str:
    """Why a token is refused one of access.PERSON_ONLY_POSTS or access.SIGNED_IN_POSTS, and where a person does it instead."""
    if path.startswith('/api/workspace/needed'):
        return tr('要回答的问题由本人登录页面来写、确认和运行，令牌不能做（不论令牌的范围）。请登录团队应用，打开“要回答的问题”。',
                  'Questions we need are written, confirmed and run by a person signed in to the page, not with a token (whatever its scope). Sign in to the team app and open Questions we need.')
    if path.startswith('/api/workspace/types/derived/ai'):
        return tr('AI 生成的派生属性由本人登录页面来定义、审核样本和计算，令牌不能做（不论令牌的范围）。请登录团队应用，在对象类型的“派生属性”页上做。',
                  'An AI-generated derived property is defined, sample-reviewed and computed by a person signed in to the page, not with a token (whatever its scope). Sign in to the team app and use the Derived tab of the object type.')
    if path.startswith('/api/workspace/dashboards/chat/'):
        return tr('从对话做看板要由本人登录页面来做，令牌不能做（不论令牌的范围）：它会调用模型，每条改动由提问的人看过再接受。请登录团队应用，在“问答”页上把回答做成看板。',
                  'Making a board from the chat is done by a person signed in to the page, not with a token (whatever its scope): it calls the model, and the person who asked reads each change before accepting it. Sign in to the team app and make a board from an answer on the Q&A page.')
    if path == '/api/workspace/dashboards/draft':
        return tr('用一句话起草看板要由本人登录页面来做，令牌不能做（不论令牌的范围）：它会调用模型，草稿由提问的人看过再应用。请登录团队应用，在“看板”页上描述想要的看板。',
                  'Drafting a board from a sentence is done by a person signed in to the page, not with a token (whatever its scope): it calls the model, and the person who asked reads the draft before applying it. Sign in to the team app and describe the board on the Boards page.')
    if path.startswith('/api/workspace/pages'):
        return tr('页面由本人登录页面来做、改和删，页面上的按钮也由本人来按，令牌不能做（不论令牌的范围）：按钮提交的改动要另一位批准。令牌可以按它的人读页面。请登录团队应用，打开“页面”。',
                  'Pages are made, changed and deleted by a person signed in to the page, and their buttons pressed by one, not with a token (whatever its scope): a button submits a change for another person to approve. A token may read a page as its person. Sign in to the team app and open Pages.')
    if path.startswith('/api/workspace/mcp-servers'):
        return tr('外部 MCP 服务器由管理员本人登录页面来登记、修改、测试和删除，令牌不能做（不论令牌的范围）：它要用保存的密钥向外连接，它列出的工具是智能体能调用的。请登录团队应用，打开“外部 MCP 服务器”。',
                  'Outside MCP servers are registered, changed, tested and deleted by an admin signed in to the page, not with a token (whatever its scope): each uses the saved secret to connect out, and the tools it lists are what an agent may call. Sign in to the team app and open Outside MCP servers.')
    if path.startswith('/api/workspace/sources'):
        return tr('数据源由本人登录页面来设置、测试和拉取，令牌不能做（不论令牌的范围）：它要用保存的密码或令牌向外连接，拉取会写新的数据版本。请登录团队应用，打开“数据源”。',
                  'Data sources are set up, tested and pulled by a person signed in to the page, not with a token (whatever its scope): each uses the saved password or token to connect out, and a pull writes a new data version. Sign in to the team app and open Sources.')
    if path == '/api/workspace/documents/remove':
        return tr('移除文档要由本人登录页面来做，令牌不能做（不论令牌的范围）：移除后段落不能恢复。请登录团队应用，在“文档”页上移除。',
                  'Removing a document is done by a person signed in to the page, not with a token (whatever its scope): its passages cannot come back. Sign in to the team app and remove it on the Documents page.')
    if path == '/api/workspace/questions-queue/rule':
        return tr('裁定要由本人登录页面来做，令牌不能做（不论令牌的范围）。请登录团队应用，打开“待裁定的问题”。',
                  'A ruling is made by a person signed in to the page, not with a token (whatever its scope). Sign in to the team app and open Questions to rule on.')
    if path.startswith('/api/workspace/watches') or path.startswith('/api/workspace/actions/notify'):
        return tr('提醒和通知设置要由本人登录页面来写，令牌不能写（不论令牌的范围）：它们会给具名的人发站内通知和邮件。请登录团队应用来设。',
                  'Watches and notice settings are written by a person signed in to the page, not with a token (whatever its scope): they send in-app notices and e-mail to named people. Sign in to the team app to set them.')
    if path == '/api/workspace/rule-items/draft':
        return tr('用 AI 起草规则条目要由本人登录页面来做，令牌不能做（不论令牌的范围）：起草的条目记在按按钮的人名下。请登录团队应用，在文档的“规则条目”页上点“用 AI 起草”。',
                  'Drafting rule items with AI is done by a person signed in to the page, not with a token (whatever its scope): the drafts are put forward in the name of who pressed the button. Sign in to the team app and choose Draft with AI on the document\'s Rule items tab.')
    if path in ('/api/workspace/profiles', '/api/workspace/profiles/update'):
        return tr('智能体配置由本人登录页面来写和改，令牌不能做（不论令牌的范围）：它的说明会进每个通过它提问的人的提示词。请登录团队应用，打开“智能体”。',
                  'An agent profile is written and edited by a person signed in to the page, not with a token (whatever its scope): its instructions go into the prompt of everyone who asks through it. Sign in to the team app and open Agents.')
    if path in ('/api/workspace/profiles/skills', '/api/workspace/profiles/skills/delete'):
        return tr('导入、替换和删除智能体的技能要由本人登录页面来做，令牌不能做（不论令牌的范围）：导入的文字会进每个通过这个智能体提问的人的提示词，要另一位读过再确认。请登录团队应用，打开“智能体”，在它的“导入的技能”里做。',
                  "Importing, replacing and deleting an agent's skills is done by a person signed in to the page, not with a token (whatever its scope): the imported text goes into the prompt of everyone who asks through the agent, and another person reads it before confirming. Sign in to the team app, open Agents and use Imported skills on the agent.")
    if path in ('/api/workspace/functions', '/api/workspace/functions/update', '/api/workspace/functions/debug'):
        return tr('函数的代码由搭建者本人登录页面来写、改和试运行，令牌不能做（不论令牌的范围）：令牌只能通过写明了它的智能体配置调用已发布的函数。请登录团队应用，打开“函数”。',
                  'A function\'s code is written, edited and tried by a builder signed in to the page, not with a token (whatever its scope): a token only calls a published function, through an agent profile that names it. Sign in to the team app and open Functions.')
    if path in ('/api/workspace/profile-links', '/api/workspace/profile-links/revoke'):
        return tr('把智能体分享给具名的人要由本人登录页面来做（发布、延长、撤回链接），令牌不能做（不论令牌的范围）：链接决定谁能通过这个智能体提问。请登录团队应用，打开“智能体”，在它的“分享”里做。',
                  'Sharing an agent with named people is done by a person signed in to the page (publishing, extending and revoking its links), not with a token (whatever its scope): a link decides who may ask through the agent. Sign in to the team app, open Agents and use Share on the agent.')
    if path == '/api/workspace/case-sets/draft':
        return tr('用 AI 起草用例要由本人登录页面来做，令牌不能做（不论令牌的范围）：起草的用例记在按按钮的人名下。请登录团队应用，在“用例核对”页上点“用 AI 起草用例”。',
                  'Drafting cases with AI is done by a person signed in to the page, not with a token (whatever its scope): the set is kept in the name of who pressed the button. Sign in to the team app and choose Draft cases with AI on the Case check page.')
    if path in ('/api/workspace/datasets/own', '/api/workspace/datasets/own/confirm'):
        return tr('认领 AI 写的内容要由本人登录页面来做（上传的人申请，另一位确认），令牌不能做（不论令牌的范围）：这会以他们的名义去掉 AI 写的标记。请登录团队应用，在数据集的“预览”页上做。',
                  'Owning AI-written content is done by people signed in to the page (the uploader asks, another person confirms), not with a token (whatever its scope): it takes the AI-written mark off in their names. Sign in to the team app and use the dataset\'s Preview tab.')
    if path == '/api/workspace/checked':
        return tr('核对过的数要由本人登录页面来记，令牌不能记（不论令牌的范围）。请登录团队应用，在看板卡片上或自己存下的回答上点“核对过”。',
                  'A checked number is recorded by a person signed in to the page, not with a token (whatever its scope). Sign in to the team app and choose Mark as checked on the board card or on your saved answer.')
    if path in ('/api/workspace/permissions', '/api/workspace/row-rules', '/api/workspace/column-access', '/api/workspace/types/privacy'):
        return tr('谁能看到什么（类型名单、行规则、列权限、取值是否发给模型）要由本人登录页面来改，令牌不能改（不论令牌的范围）：它决定别人能看到哪些数据。请登录团队应用，打开“权限”。',
                  'Who sees what (type lists, row rules, column access, whether values go to the model) is changed by a person signed in to the page, not with a token (whatever its scope): it decides what other people can see. Sign in to the team app and open Permissions.')
    if path.startswith('/api/users') or path == '/api/settings':
        return tr('账号、角色、令牌和设置要由管理员本人登录页面来改，令牌不能改（不论令牌的范围）。请登录团队应用，打开“用户”或“设置”。',
                  'Accounts, roles, tokens and settings are changed by an admin signed in to the page, not with a token (whatever its scope). Sign in to the team app and open Users or Settings.')
    if path.startswith('/api/workspace/writeback'):
        return tr('写回由本人登录页面来设置、试发和重发，令牌不能做（不论令牌的范围）：它会用保存的密钥把团队的数据发到外部系统。请登录团队应用，在行为页的“写回”里做。',
                  'Write-back is set up, test-sent and resent by a person signed in to the page, not with a token (whatever its scope): it sends the team\'s data to an outside system with the saved secret. Sign in to the team app and use Write-back on the action\'s page.')
    return tr('确认和批准要由本人登录页面来做，令牌不能做（不论令牌的范围）。请登录团队应用，在“待确认”里或这一项自己的页面上确认。',
              'Confirming and approving are done by a person signed in to the page, not with a token (whatever its scope). Sign in to the team app and confirm it in the Review queue or on the item\'s own page.')



def limited_anywhere(conn, user: dict | None) -> bool:
    """Whether any type list leaves this person off, any row rule keeps rows from them, or any column is kept from them. An admin and the local no-sign-in
    person never are."""
    if user is None or user['role'] == 'admin':
        return False
    from ontology_poc_generator.row_rules import restriction   # imported here: row_rules is not needed by the rest of the gate
    if any(user['id'] not in json.loads(ids) for (ids,) in conn.execute('SELECT user_ids_json FROM type_access').fetchall()):
        return True
    if any(user['id'] not in json.loads(ids) for (ids,) in conn.execute('SELECT user_ids_json FROM column_access').fetchall()):
        return True
    return any(restriction(conn, type_id, user) is not None for (type_id,) in conn.execute('SELECT DISTINCT type_id FROM row_rule').fetchall())

class Gate:
    def __init__(self, db_path, port: int, origins=(), no_auth: bool = False, trusted_proxies=None, demo: bool = False):
        """origins: the extra addresses people reach the service at, e.g. https://ontopoc.example.com (the proxy that terminates TLS) or a
        dev server; the service's own http://127.0.0.1:<port> and http://localhost:<port> are always allowed. trusted_proxies: the peer
        addresses whose X-Forwarded-For is believed (by default this machine, once an https origin is configured: the proxy in front).
        no_auth is refused unless ONTOPOC_DEV=1 and when any origin is configured: a service with a proxy in front is a shared one."""
        if no_auth and os.environ.get('ONTOPOC_DEV') != '1':
            raise ValueError('--no-auth 只用于开发：先设置环境变量 ONTOPOC_DEV=1，再用它。有人要登录的服务不能关登录')
        if no_auth and origins:
            raise ValueError('--no-auth 不能和 --origin 一起用：前面有代理的服务是给别人用的，不能关登录')
        if demo and no_auth:
            raise ValueError('--demo 不能和 --no-auth 一起用：演示要有访客账号，不能关登录')
        self.demo = demo
        self.db_path, self.no_auth, self.limiter = db_path, no_auth, accounts.LoginLimiter()
        extra = [o.rstrip('/') for o in origins]
        for origin in extra:
            parts = urlsplit(origin)
            if parts.scheme not in ('http', 'https') or not parts.hostname or parts.path or parts.query:
                raise ValueError(f'地址“{origin}”要写成 https://主机名 的样子')
            if parts.scheme == 'http' and parts.hostname not in LOOPBACK:
                raise ValueError(f'地址“{origin}”不是本机，必须用 https（密码和登录信息不能走明文）')
        self.origins = {f'http://{h}:{port}' for h in LOOPBACK} | set(extra)
        self.hosts = set(LOOPBACK) | {urlsplit(o).hostname for o in extra}
        # a cookie is Secure as soon as the service is reached over https; the proxy in front is then the one we trust to say who is calling
        self.secure = any(o.startswith('https://') for o in extra)
        self.proxies = set(trusted_proxies) if trusted_proxies is not None else set(LOOPBACK_ADDRESSES) if self.secure else set()
        self.cookie = ('__Host-' if self.secure else '') + COOKIE   # the prefix makes a browser refuse a cookie that is not Secure, for this exact host, at /
        if not no_auth:
            accounts.dummy_hash()   # made now, not by the first stranger who tries an unknown name
        self.clock = time.monotonic
        self._setup_lock = threading.Lock()
        self.setup_code, self.setup_until = None, 0.0
        if not no_auth and str(db_path) != ':memory:':
            self.issue_setup_code()

    # the first admin from the page

    def setup_file(self) -> Path:
        return Path(self.db_path).parent / SETUP_FILE

    def issue_setup_code(self) -> str | None:
        """At start: a new code while no account exists (written to SETUP_FILE, this account only), else none and no file left behind."""
        if not self.needs_first_admin():
            self.drop_setup_code()
            return None
        code = new_setup_code()
        path = self.setup_file()
        path.unlink(missing_ok=True)   # never written through a link someone left in its place
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_NOFOLLOW', 0), 0o600)
        with os.fdopen(fd, 'w', encoding='utf-8') as out:
            out.write(code + '\n')
        os.chmod(path, 0o600)
        with self._setup_lock:
            self.setup_code, self.setup_until = code, self.clock() + SETUP_TTL
        return code

    def drop_setup_code(self) -> None:
        with self._setup_lock:
            self.setup_code, self.setup_until = None, 0.0
        if str(self.db_path) != ':memory:':
            self.setup_file().unlink(missing_ok=True)

    def _setup(self, h, conn, method: str, payload: dict, me: dict) -> None:
        """POST /api/auth/setup {code, username, password}: the first admin, signed in at once. Before the code is looked at, an existing account makes this the
        same 404 as a route that is not there; a try is counted (and given back when the code was right) before the code is compared."""
        gone = accounts.AccountError(tr('没有这个接口', 'There is no such endpoint'), 404)
        if method != 'POST' or accounts.user_count(conn):
            raise gone
        client = self.client(h)[:64]
        seconds = self.limiter.begin(conn, SETUP_LIMIT_KEY, client)
        if seconds:
            raise accounts.AccountError(tr(f'试得太多了，请 {seconds} 秒后再试。次数记在工作区里，重启服务也不会解除（重启只换一个新的设置码）。'
                                           '在服务所在的机器上随时可以运行：python -m ontology_poc_generator.accounts create-admin',
                                           f'Too many tries. Try again in {seconds} seconds. The count is kept in the workspace, so a restart does not clear it '
                                           '(a restart only makes a new setup code). On the machine that runs the service, this works at any time: '
                                           'python -m ontology_poc_generator.accounts create-admin'), 429)
        with self._setup_lock:
            code, until = self.setup_code, self.setup_until
        if code is None or self.clock() >= until:
            if accounts.user_count(conn):   # another setup made the admin a moment ago
                raise gone
            self.drop_setup_code()
            raise accounts.AccountError(tr('设置码已经失效。请重启服务拿一个新的（写在服务日志和数据目录里的 first-admin-code 文件里），或在服务所在的机器上运行：python -m ontology_poc_generator.accounts create-admin',
                                           'The setup code is no longer valid. Restart the service for a new one (it is written to the service log and to the file first-admin-code in its data folder), or on the machine that runs the service run: python -m ontology_poc_generator.accounts create-admin'), 410)
        given = payload.get('code')
        if not isinstance(given, str) or not hmac.compare_digest(_setup_digest(given), _setup_digest(code)):
            raise accounts.AccountError(tr('设置码不对', 'The setup code is not right'), 403)
        self.limiter.refund(conn, SETUP_LIMIT_KEY, client)
        name = payload.get('username')
        with transaction(conn):
            if accounts.user_count(conn):   # checked again under the write lock: of two setups with the right code, one makes the admin
                raise gone
            user = accounts.create_user(conn, name, name, 'admin', payload.get('password'), '(setup code)', must_change=False)
        self.drop_setup_code()
        token = accounts.start_session(conn, user['id'])
        h.reply(200, {'user': user, **me}, self._cookie(token, int(accounts.ABSOLUTE.total_seconds())))

    def connect(self):
        return open_workspace(self.db_path)

    def needs_first_admin(self) -> bool:
        conn = self.connect()
        try:
            return accounts.user_count(conn) == 0
        finally:
            conn.close()

    # who is calling

    def client(self, h) -> str:
        """The caller's address: the peer, or, when the peer is a proxy we trust, the last address in the forwarded header. The proxy appends the
        address it saw (as a new header line or onto the last one); what came before is the caller's own claim."""
        peer = h.client_address[0]
        if peer in self.proxies:
            forwarded = [a.strip() for a in ','.join(h.headers.get_all('X-Forwarded-For') or []).split(',') if a.strip()]
            return forwarded[-1] if forwarded else peer
        return peer

    def _credentials(self, h) -> tuple[str | None, str | None]:
        """(bearer token, session cookie token)."""
        header = h.headers.get('Authorization', '')
        bearer = (header[7:].strip() if header[:7].lower() == 'bearer ' else '') or None   # an empty value is no credential: the cookie then needs the Origin check
        try:
            cookie = SimpleCookie(h.headers.get('Cookie', '')).get(self.cookie)
        except CookieError:
            cookie = None
        return bearer, cookie.value if cookie else None

    def admit(self, h, method: str) -> bool:
        """Sets h.user (None for a stranger on a public route) and h.session_token; replies and returns False when the request is refused."""
        h.user, h.session_token = None, None
        set_actor(None)   # this thread served another request before: nothing of that one stays
        act_as(None)   # a request nobody signed in to yet: a stranger reads no row (reader_rows)
        rights.clear_said()
        if self.no_auth:
            if any(h.headers.get(name) is not None for name in PROXY_HEADERS):   # a request that came through a proxy is not from this machine, whatever its Host says
                h.reply(403, {'error': tr('没开登录的服务不接受经过代理的请求。', 'A service without sign-in does not accept requests that came through a proxy.')})
                return False
            h.user = LOCAL_USER
            act_as(LOCAL_USER)
            return h.local_request()
        path = urlsplit(h.path).path
        host = urlsplit('http://' + h.headers.get('Host', '')).hostname
        if host not in self.hosts:
            h.reply(403, {'error': tr('这个地址不对，请用部署时给的地址访问。', 'This address is not right. Use the address given when it was deployed.')})
            return False
        bearer, cookie = self._credentials(h)
        if method == 'POST' and bearer is None and h.headers.get('Origin') not in self.origins:   # a cookie rides along with any page the browser has open
            h.reply(403, {'error': tr('请求不是从本站页面发出的。', 'The request did not come from this site\'s page.')})
            return False
        conn = self.connect()
        try:
            user = accounts.token_user(conn, bearer) if bearer else accounts.session_user(conn, cookie)
            empty = accounts.user_count(conn) == 0
        finally:
            conn.close()
        h.user, h.session_token = user, None if bearer else cookie
        address = self.client(h)[:64]
        set_actor(user, address)   # a line a token's request writes keeps the token's id and this address (log_chain); a read writes nothing
        act_as(user)   # what this request reads, and what runs after its response on this thread, is this person's work (reader_rows.acting)
        if empty and path != '/api/ontology/health' and not (method == 'POST' and path == SETUP_PATH):   # nothing to sign in to: the first admin is made with the setup code, or on the machine
            h.reply(503, {'error': tr('还没有账号。在页面上输入设置码创建第一个管理员：设置码写在服务日志和数据目录里的 first-admin-code 文件里（只有服务的账号能读）。也可以在服务所在的机器上运行：python -m ontology_poc_generator.accounts create-admin',
                                      'There are no accounts yet. Make the first admin on this page with the setup code: it is in the service log and in the file first-admin-code in its data folder (readable by the service account only). Or, on the machine that runs the service, run: python -m ontology_poc_generator.accounts create-admin'), 'setup': True})
            return False
        needed = required_role(method, path)
        if needed == PUBLIC:
            return True
        if user is None:
            h.reply(401, {'error': tr('请先登录', 'Sign in first'), 'login': True})
            return False
        if user['must_change'] and path not in STILL_NEEDED:
            h.reply(403, {'error': tr('请先把初始密码改掉', 'Change the initial password first'), 'must_change': True})
            return False
        if not allows(user['role'], needed):
            h.reply(403, {'error': tr('你的角色不能做这个', 'Your role cannot do this')})
            return False
        if needed == UNLIMITED:
            conn = self.connect()
            try:
                limited = limited_anywhere(conn, user)
            finally:
                conn.close()
            if limited:
                h.reply(403, {'error': tr('你受类型名单或行规则限制，早期界面的运行存的是整张表，不能看：请在团队应用里查看和提问', 'You are limited by a type list or row rules, and runs from the early screens hold whole tables, so you cannot see them. Look and ask in the team app')})
                return False
        if user.get('token_scope') == 'read' and not read_token_allows(method, path):
            h.reply(403, {'error': tr('这个令牌只能读和提问，不能做这个。需要别的权限请让管理员另发一个。', 'This token can only read and ask questions. For other rights, ask an admin to issue another.')})
            return False
        if user.get('token_id') is not None and not token_allows(method, path):   # before the body is read: the answer is the same whether or not the definition exists
            h.reply(403, {'error': person_only(path), 'needs_person': True})
            return False
        cap = route_cap(method, path)   # last: what a custom role withdrew from its base (rights); a built-in role holds every capability its rank lets it reach
        if cap is not None and cap not in rights.caps_of(user) and cap in rights.BUILTIN.get(user.get('role'), frozenset()):   # a lower rank on a BELOW_RANK route: its handler answers
            h.reply(403, {'error': rights.role_text(user, cap), 'code': 'role'})
            return False
        return True

    # accounts

    def handle(self, h, method: str) -> bool:
        """The account routes; True when the request was one of them (and has been answered)."""
        path = urlsplit(h.path).path
        if not (path.startswith('/api/auth/') or path == '/api/users' or path.startswith('/api/users/') or path == '/api/settings'):
            return False
        if self.no_auth:
            if path == '/api/auth/me':
                h.reply(200, {'user': LOCAL_USER, 'auth': False, 'feedback_url': feedback_url()})
            else:
                h.reply(400, {'error': not_here()})
            return True
        try:
            payload = h.read_json(AUTH_BODY) if method == 'POST' else {}
            if payload is None:
                return True
            if path not in ('/api/auth/login', '/api/auth/demo', '/api/auth/me', SETUP_PATH) and h.session_token is None:
                raise accounts.AccountError(no_token(), 403)
            conn = self.connect()
            try:
                self._route(h, conn, method, path, payload)
            finally:
                conn.close()
        except accounts.AccountError as exc:
            h.reply(exc.status, {'error': str(exc)}, {'Retry-After': '60'} if exc.status == 429 else None)
        except rights.RightsRefused as exc:
            h.reply(exc.status, {'error': str(exc), **({'code': exc.code} if exc.code else {})})
        except (ValueError, UnicodeError) as exc:
            h.reply(400, {'error': str(exc)})
        return True

    def _cookie(self, token: str, max_age: int) -> dict:
        return {'Set-Cookie': f'{self.cookie}={token}; HttpOnly; SameSite=Strict; Path=/; Max-Age={max_age}' + ('; Secure' if self.secure else '')}

    def _route(self, h, conn, method: str, path: str, payload: dict) -> None:
        user, me = h.user, {'auth': True}   # me: what every account answer carries, so a page can tell the service has sign-in
        if self.demo:
            me['demo'] = True
        if path == SETUP_PATH:
            self._setup(h, conn, method, payload, me)
            return
        if path == '/api/auth/demo':
            if not self.demo:
                raise accounts.AccountError(tr('这里没有开演示', 'The demo is not on here'), 404)
            from ontology_poc_generator import demo   # imported here: only a demo service needs it
            guest = demo.create_guest(conn, self.client(h))
            accounts.end_session(conn, h.session_token)
            token = accounts.start_session(conn, guest['id'])
            h.reply(200, {'user': guest, **me}, self._cookie(token, int(accounts.ABSOLUTE.total_seconds())))
            return
        if user is not None and user.get('provider') == 'demo' and path in ('/api/auth/password', '/api/auth/tokens', '/api/auth/tokens/revoke'):
            raise accounts.AccountError(tr('演示里不能做这个', 'Not in the demo'), 403)
        if path == '/api/auth/login':
            found = accounts.authenticate(conn, self.limiter, payload.get('username'), payload.get('password'), self.client(h))   # not in a transaction: a failure's log line must stay
            accounts.end_session(conn, h.session_token)   # signing in again ends the session this browser already had
            token = accounts.start_session(conn, found['id'])
            h.reply(200, {'user': found, **me}, self._cookie(token, int(accounts.ABSOLUTE.total_seconds())))
        elif path == '/api/auth/me':
            h.reply(200, {'user': user, **me, 'feedback_url': feedback_url(), 'limited': limited_anywhere(conn, user)})   # limited: a page leaves out what is worked out over every row
        elif path == '/api/auth/logout':
            accounts.end_session(conn, h.session_token)
            h.reply(200, {'ok': True}, self._cookie('', 0))
        elif path == '/api/auth/password':
            accounts.change_password(conn, user, payload.get('current'), payload.get('new'), keep_token=h.session_token,
                                     limiter=self.limiter, client=self.client(h))
            h.reply(200, {'user': accounts.get_user(conn, user['id']), **me})
        elif path == '/api/auth/tokens' and method == 'GET':
            h.reply(200, {'tokens': accounts.list_tokens(conn, user['id'])})
        elif path == '/api/auth/tokens':
            with transaction(conn):
                record, token = accounts.create_token(conn, user, payload.get('label'), scope=payload.get('scope', 'all'))   # the person's own pass: all unless they ask for less
            h.reply(200, {**record, 'token': token})   # the only time the token itself is shown
        elif path == '/api/auth/tokens/revoke':
            accounts.revoke_token(conn, user, payload.get('id'))
            h.reply(200, {'ok': True})
        elif path == '/api/users/tokens' and method == 'GET':   # the agent page: every token with whose it is
            h.reply(200, {'tokens': accounts.list_all_tokens(conn)})
        elif path == '/api/users/tokens':   # an admin makes a token that acts as a named person; shown once
            with transaction(conn):
                record, token = accounts.issue_token(conn, user, payload.get('user_id'), payload.get('label'), payload.get('scope', 'read'), payload.get('days', 90))
            h.reply(200, {**record, 'token': token})
        elif path == '/api/users/tokens/revoke':
            with transaction(conn):
                accounts.revoke_any_token(conn, user, payload.get('id'))
            h.reply(200, {'ok': True})
        elif path == '/api/users' and method == 'GET':
            h.reply(200, {'users': accounts.list_users(conn)})
        elif path == '/api/users':
            with transaction(conn):
                made = accounts.create_user(conn, payload.get('username'), payload.get('display_name'), payload.get('role'), payload.get('password'), user['username'])
            h.reply(200, {'user': made})
        elif path == '/api/settings' and method == 'GET':
            from ontology_poc_generator import notice_email   # the mail server for notices: never its password (notice_email.public)
            from ontology_poc_generator import agent_requests   # how many requests of one agent token may wait at once
            from ontology_poc_generator import pipeline_python   # whether Python steps may run here, and why not
            h.reply(200, {'two_person': accounts.two_person(conn), 'smtp': notice_email.public(conn), 'agent_requests_waiting': agent_requests.waiting_limit(conn),
                          'python_steps': pipeline_python.gate(conn, user)})
        elif path == '/api/settings':
            from ontology_poc_generator import agent_requests, notice_email, pipeline_python
            if 'two_person' not in payload and 'smtp' not in payload and agent_requests.SETTING not in payload and pipeline_python.SETTING not in payload:
                raise accounts.AccountError(tr('要写明改什么（two_person、smtp、agent_requests_waiting 或 python_steps）', 'Say what to change (two_person, smtp, agent_requests_waiting or python_steps)'))
            if pipeline_python.SETTING in payload and user.get('token_id') is not None:   # running builders' code is switched on by an admin at the page only
                h.reply(403, {'error': person_only(path), 'needs_person': True})
                return
            with transaction(conn):
                said = {}
                if 'two_person' in payload:
                    said['two_person'] = accounts.set_two_person(conn, payload['two_person'], user['username'])
                if 'smtp' in payload:
                    said['smtp'] = notice_email.set_smtp(conn, payload['smtp'], user['username'])
                if agent_requests.SETTING in payload:
                    said[agent_requests.SETTING] = agent_requests.set_waiting_limit(conn, payload[agent_requests.SETTING], user['username'])
                if pipeline_python.SETTING in payload:
                    said[pipeline_python.SETTING] = pipeline_python.set_enabled(conn, payload[pipeline_python.SETTING], user)
            h.reply(200, said)
        elif path == '/api/users/roles' and method == 'GET':   # custom roles (rights): each with its base, its capabilities and how many hold it
            h.reply(200, rights.list_roles(conn))
        elif path in ('/api/users/roles', '/api/users/roles/update', '/api/users/roles/delete'):
            act = {'/api/users/roles': rights.define_role, '/api/users/roles/update': rights.change_role, '/api/users/roles/delete': rights.delete_role}[path]
            with transaction(conn):
                done = act(conn, user, payload)
            h.reply(200, done if path.endswith('/delete') else {'role': done})
        elif path in ('/api/users/update', '/api/users/disable', '/api/users/reset-password'):
            with transaction(conn):
                changed = self._change(conn, user, path, payload)
            h.reply(200, {'user': changed})   # after COMMIT: the client's next request, on any connection, sees the change
        else:
            h.reply(404, {'error': tr('没有这个接口', 'There is no such endpoint')})

    @staticmethod
    def _change(conn, actor: dict, path: str, payload: dict) -> dict:
        target = payload.get('id')
        if path == '/api/users/disable':
            return accounts.set_disabled(conn, actor, target, payload.get('disabled'))
        if path == '/api/users/reset-password':
            if target == actor['id']:
                raise accounts.AccountError(tr('自己的密码要在“我的账号”里改，那里要输入现在的密码', 'Change your own password under My account, where you enter the current password'), 403)
            return accounts.reset_password(conn, actor['username'], target, payload.get('password'))
        if 'role' not in payload and 'display_name' not in payload and 'attrs' not in payload and 'custom_role' not in payload:
            raise accounts.AccountError(tr('要写明改什么（role、display_name、attrs 或 custom_role）', 'Say what to change (role, display_name, attrs or custom_role)'))
        if 'attrs' in payload:
            accounts.set_attrs(conn, actor, target, payload['attrs'])
        if 'display_name' in payload:
            accounts.set_display_name(conn, actor, target, payload['display_name'])
        changed = accounts.set_role(conn, actor, target, payload['role']) if 'role' in payload else accounts.get_user(conn, target)
        if 'custom_role' in payload:   # a custom role (rights): it sets the person's role to its base; null takes it away
            changed = rights.assign(conn, actor, target, payload['custom_role'])
        return changed
