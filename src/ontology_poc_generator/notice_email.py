"""Notices by e-mail: the workspace's mail server (SMTP) and the sending of what notices.py queued.

E-mail is off until an admin sets the server up on the settings page: host, port, the address mail is sent from, how the connection is secured (STARTTLS,
TLS from the start, or none) and, when the server asks for one, an account and its password. The password is sealed like a data source's (source_vault: kept
out of a copied workspace file, a dump and any printed row) and leaves this module only on the wire to the mail server: no answer, log line, delivery reason or
service log carries it. A password over a connection that is not secured is refused unless the server is on this machine.

A person's address is their attribute `email` (the users page). A write that tells people by e-mail only queues the e-mail, in its own transaction (a write
that was rolled back queues nothing), and wakes the service's sender once it is committed: no request and no lock ever waits on a mail server. The sender is one
thread per service (Sender, started by the server); it sends each message once, on its own connection, within DEADLINE seconds in all however slowly the server
answers, and records it sent, or failed with a fixed reason code (REASONS) and the server's status number. The server's own words are never kept: a server may
say back what it was sent, the sign-in included.

A message that failed for a reason that may pass (the server not reached, a handshake or an answer that took too long, a try-again-later answer of 4xx) is tried
again: 3 tries in all, the second after BACKOFF[0] seconds and the third BACKOFF[1] seconds after that, each recorded as a line of notify_attempt (the number of
the try, its outcome, the reason code and the server's number). A refusal for good (5xx, a refused sign-in, a missing server or password) is final at the first
try. A message the sender stops in the middle of is not tried again. A message may carry an HTML part beside its plain text; its text is escaped there (html_of).
"""
from __future__ import annotations

from email.message import EmailMessage
from email.utils import parseaddr
import html
import ipaddress
import json
import os
import re
import smtplib
import socket
import ssl
import sys
import threading
import time

from ontology_poc_generator.actor import current_actor
from ontology_poc_generator.lang import tr
from ontology_poc_generator.source_vault import VaultError, seal, unseal
from ontology_poc_generator.workspace_sources import _directory
from ontology_poc_generator.workspace_store import log_line, now_text, open_workspace

EMAIL_ATTR = 'email'   # the person attribute that holds where their notices go
TLS_MODES = ('starttls', 'ssl', 'none')
TIMEOUT = 10     # seconds to wait for any one answer of the mail server
DEADLINE = 20.0  # seconds one message may take in all, connecting included
TRIES = 3         # tries of one message in all
BACKOFF = (60, 300)   # seconds waited after the first, and after the second, failed try
IDLE = 30.0      # seconds between the sender's looks for e-mail nobody woke it for
_HOST = re.compile(r'[A-Za-z0-9]([A-Za-z0-9.-]{0,251}[A-Za-z0-9])?|\[?[0-9A-Fa-f:.]{2,45}\]?')
_ADDRESS = re.compile(r'[^@\s<>"\'(),;:\\]{1,64}@[A-Za-z0-9.-]{1,253}\.[A-Za-z]{2,63}')
_LOOPBACK = ('localhost',)


class SettingRefused(ValueError):
    """What is wrong with the settings, in words for the admin (a 400)."""


def _stored(conn) -> dict | None:
    row = conn.execute("SELECT value FROM setting WHERE key = 'smtp'").fetchone()
    return json.loads(row[0]) if row else None


def public(conn) -> dict:
    """The settings as the page shows them: never the password, only whether one is kept."""
    s = _stored(conn)
    if s is None:
        return {'configured': False, 'host': None, 'port': None, 'from_address': None, 'tls': None, 'username': None, 'has_password': False, 'updated_at': None, 'updated_by': None}
    return {'configured': True, 'host': s['host'], 'port': s['port'], 'from_address': s['from_address'], 'tls': s['tls'], 'username': s.get('username') or None,
            'has_password': bool(s.get('secret')), 'updated_at': s.get('updated_at'), 'updated_by': s.get('updated_by')}


def ready(conn) -> bool:
    return _stored(conn) is not None


def _loopback(host: str) -> bool:
    if host.lower() in _LOOPBACK:
        return True
    try:
        return ipaddress.ip_address(host.strip('[]')).is_loopback
    except ValueError:
        return False


def address_of(value) -> str | None:
    """A plain address (name@domain.tld) or None: anything else is not an address mail goes to."""
    if not isinstance(value, str):
        return None
    value = value.strip()
    return value if _ADDRESS.fullmatch(value) and parseaddr(value)[1] == value else None


def set_smtp(conn, raw, by: str) -> dict:
    """{host, port, from_address, tls, username?, password?, clear_password?}, or None to switch e-mail off. A blank or missing password keeps the one kept."""
    before = _stored(conn)
    if raw is None:
        conn.execute("DELETE FROM setting WHERE key = 'smtp'")
        log_line(conn, by, 'setting:smtp', 'setting_changed', None, {'smtp': 'off'})
        return public(conn)
    if not isinstance(raw, dict):
        raise SettingRefused(tr('邮件服务器的设置要写成 {host, port, from_address, tls, …}', 'The mail server settings must be {host, port, from_address, tls, ...}'))
    host = raw.get('host').strip() if isinstance(raw.get('host'), str) else ''
    if not host or not _HOST.fullmatch(host):
        raise SettingRefused(tr('邮件服务器的地址要写主机名或 IP', 'The mail server address must be a host name or an IP'))
    port = raw.get('port')
    if not isinstance(port, int) or isinstance(port, bool) or not 1 <= port <= 65535:
        raise SettingRefused(tr('端口要写 1 到 65535 的整数', 'The port must be a whole number from 1 to 65535'))
    sender = address_of(raw.get('from_address'))
    if sender is None:
        raise SettingRefused(tr('发件地址要写成 name@example.com 这样的地址', 'The from address must look like name@example.com'))
    tls = raw.get('tls') or 'starttls'
    if tls not in TLS_MODES:
        raise SettingRefused(tr('加密方式只能是 starttls、ssl 或 none', 'The security must be starttls, ssl or none'))
    username = raw.get('username').strip() if isinstance(raw.get('username'), str) else ''
    if len(username) > 200 or not username.isprintable():
        raise SettingRefused(tr('账号最多 200 个字，不能换行', 'The account is at most 200 characters, on one line'))
    password = raw.get('password')
    if password is not None and (not isinstance(password, str) or len(password) > 500 or '\n' in password or '\r' in password):
        raise SettingRefused(tr('密码最多 500 个字，不能换行', 'The password is at most 500 characters, on one line'))
    if raw.get('clear_password') is True:
        secret, said = None, 'cleared'
    elif password:
        secret, said = seal(_directory(conn), password), 'changed'
    else:
        secret, said = (before or {}).get('secret'), 'kept'
    if secret and not username:
        raise SettingRefused(tr('有密码就要写账号', 'A password needs an account'))
    if secret and tls == 'none' and not _loopback(host):
        raise SettingRefused(tr('不加密的连接只能连本机的邮件服务器：密码会明文经过网络。请选 starttls 或 ssl', 'A connection without security may only reach a mail server on this machine: the password would cross the network in clear. Choose starttls or ssl'))
    stored = {'host': host, 'port': port, 'from_address': sender, 'tls': tls, 'username': username, 'secret': secret, 'updated_at': now_text(), 'updated_by': by}
    conn.execute("INSERT OR REPLACE INTO setting(key, value) VALUES ('smtp', ?)", (json.dumps(stored, ensure_ascii=False),))
    actor = current_actor()   # `by` is the account's username here, not the display name the log keeps an id for by default
    log_line(conn, by, 'setting:smtp', 'setting_changed', None, {'smtp': {k: stored[k] for k in ('host', 'port', 'from_address', 'tls', 'username')}, 'password': said},
             user_id=actor['id'] if actor and actor.get('username') == by else None)
    return public(conn)


def _password(conn, s: dict) -> str | None:
    return unseal(_directory(conn), s['secret']) if s.get('secret') else None


def _message(s: dict, to: str, subject: str, body: str, page: str | None = None) -> EmailMessage:
    message = EmailMessage()
    message['From'] = s['from_address']
    message['To'] = to
    message['Subject'] = ' '.join(subject.split())   # one line: a header never carries a line break the text brought
    message.set_content(body)
    if page:
        message.add_alternative(page, subtype='html')
    return message


def html_of(subject: str, body: str, link: str | None = None) -> str:
    """The HTML part of a notice: the subject and the body with every character that HTML reads escaped (what a data value or a person's text holds is text,
    never markup), line breaks kept, and the link's words (and where it goes) as text."""
    paragraphs = ''.join(f'<p>{html.escape(part, quote=True).replace(chr(10), "<br>")}</p>' for part in body.replace('\r\n', '\n').replace('\r', '\n').split('\n\n'))
    return f'<html><body><h3>{html.escape(subject, quote=True)}</h3>{paragraphs}{f"<p>{html.escape(link, quote=True)}</p>" if link else ""}</body></html>'


# --- one message, within a deadline -------------------------------------------------------------------------------------------------------------------

class _Clock:
    """The whole time one message may take, connecting included. Waiting for each answer has its own limit (TIMEOUT), but a server that answers a byte at a
    time never trips that: when the deadline passes, the connection is shut under the sender, so whatever it waits on ends at once."""

    def __init__(self, seconds: float):
        self.end = time.monotonic() + seconds
        self.expired = False
        self._socks: list[socket.socket] = []
        self._lock = threading.Lock()
        self._timer = threading.Timer(seconds, self.expire)
        self._timer.daemon = True
        self._timer.start()

    def left(self) -> float:
        return max(0.05, self.end - time.monotonic())

    def over(self) -> bool:
        return self.expired or time.monotonic() >= self.end - 0.05

    def hold(self, sock: socket.socket) -> None:
        """Keep a second handle on the connection (it outlives the TLS layer wrapped around the first), to shut it at the deadline."""
        with self._lock:
            self._socks.append(sock.dup())
            if self.expired:
                self._shut()

    def expire(self) -> None:
        with self._lock:
            self.expired = True
            self._shut()

    def _shut(self) -> None:
        for sock in self._socks:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def done(self) -> None:
        self._timer.cancel()
        with self._lock:
            for sock in self._socks:
                sock.close()
            self._socks.clear()


class _Timed:
    """smtplib's connection, made so the clock can shut it, and that says which step it is in (`phase`): a failure is named by the step it broke, whatever error
    the platform raises for it (a TLS handshake cut off surfaces as an SSL error on one system and a reset or an EOF on another)."""
    clock: _Clock
    phase = 'connect'

    def _get_socket(self, host, port, timeout):
        sock = socket.create_connection((host, port), min(timeout, self.clock.left()), self.source_address)
        self.clock.hold(sock)
        if not isinstance(self, smtplib.SMTP_SSL):
            return sock
        self.phase = 'tls'   # TCP is up: from here until the handshake is done, any failure is the TLS one
        wrapped = self.context.wrap_socket(sock, server_hostname=self._host)
        self.phase = 'connect'   # the greeting that follows is the connection's
        return wrapped


class _SMTP(_Timed, smtplib.SMTP):
    pass


class _SMTPS(_Timed, smtplib.SMTP_SSL):
    pass


# Why a delivery failed: a fixed word and the server's number, never the server's own text (a server may say back what it was sent, the sign-in included).
REASONS = ('connect_failed', 'tls_failed', 'auth_failed', 'rejected_recipient', 'rejected_message', 'send_failed', 'timeout', 'password_unreadable',
           'no_mail_server', 'interrupted', 'error')
_PHASE_REASON = {'connect': 'connect_failed', 'tls': 'tls_failed', 'auth': 'auth_failed', 'send': 'send_failed'}


def _code(value) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and 100 <= value <= 599 else None


def send_one(conn, to: str, subject: str, body: str, clock: _Clock | None = None, page: str | None = None) -> tuple[bool, str | None, int | None]:
    """(sent, why it failed: one of REASONS, the server's status number). Never raises; takes at most DEADLINE seconds in all."""
    s = _stored(conn)
    if s is None:
        return False, 'no_mail_server', None
    own = clock is None
    clock = clock or _Clock(DEADLINE)
    server = None

    def phase() -> str:   # the step the connection is in when it failed
        return server.phase if server is not None else 'connect'
    try:
        secret = _password(conn, s)
        timeout = min(TIMEOUT, clock.left())
        server = _SMTPS(timeout=timeout, context=ssl.create_default_context()) if s['tls'] == 'ssl' else _SMTP(timeout=timeout)
        server.clock = clock
        if clock.expired:
            return False, 'timeout', None
        server.connect(s['host'], s['port'])
        server.ehlo()
        if s['tls'] == 'starttls':
            server.phase = 'tls'
            server.starttls(context=ssl.create_default_context())
            server.ehlo()
        if s.get('username') and secret:
            server.phase = 'auth'
            server.login(s['username'], secret)
        server.phase = 'send'
        refused = server.send_message(_message(s, to, subject, body, page))
        if refused:
            return False, 'rejected_recipient', _code(next(iter(refused.values()))[0])
        try:
            server.quit()
        except (smtplib.SMTPException, OSError):
            pass
        return True, None, None
    except VaultError:
        return False, 'password_unreadable', None
    except smtplib.SMTPRecipientsRefused as exc:
        return False, 'rejected_recipient', _code(next(iter(exc.recipients.values()), (None,))[0])
    except (smtplib.SMTPSenderRefused, smtplib.SMTPDataError) as exc:
        return False, 'rejected_message', _code(exc.smtp_code)
    except smtplib.SMTPAuthenticationError as exc:
        return False, 'auth_failed', _code(exc.smtp_code)
    except smtplib.SMTPResponseException as exc:
        return False, _PHASE_REASON[phase()], _code(exc.smtp_code)
    except (ssl.SSLError, ssl.CertificateError):
        return False, 'timeout' if clock.over() else 'tls_failed', None
    except (smtplib.SMTPException, OSError, ValueError) as exc:   # smtplib reports a wait that timed out as a closed connection
        timed_out = clock.over() or isinstance(exc, TimeoutError) or isinstance(exc.__context__, TimeoutError)
        return False, 'timeout' if timed_out else _PHASE_REASON[phase()], None
    finally:
        if server is not None:
            server.close()
        if own:
            clock.done()


# --- the sender: one thread per service, outside every lock and request -------------------------------------------------------------------------------

_senders: dict[str, 'Sender'] = {}
_senders_lock = threading.Lock()


def _path_of(conn) -> str | None:
    for _, name, file in conn.execute('PRAGMA database_list').fetchall():
        if name == 'main' and file:
            return os.path.realpath(file)
    return None


def wake(conn) -> None:
    """Tell the service's sender there is e-mail to send (after the write that queued it is committed). Sends nothing itself; with no sender running (a
    command line, not the service) the e-mail waits for the service's next look."""
    path = _path_of(conn)
    with _senders_lock:
        sender = _senders.get(path) if path else None
    if sender is not None:
        sender.wake()


def _has_table(conn) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'notify_delivery'").fetchall() != []


def _interrupted(conn) -> None:
    """E-mail a stopped service was sending when it stopped: it may or may not have gone, and is not sent again."""
    if _has_table(conn) and conn.execute("SELECT 1 FROM notify_delivery WHERE outcome = 'sending' LIMIT 1").fetchall():   # only then a write
        migrate(conn)
        for delivery_id, tries in conn.execute("SELECT id, tries FROM notify_delivery WHERE outcome = 'sending'").fetchall():   # the try it was in the middle of has its line too
            conn.execute("INSERT INTO notify_attempt(delivery_id, attempt, at, outcome, reason, smtp_status) VALUES (?, ?, ?, 'failed', 'interrupted', NULL)", (delivery_id, max(tries or 0, 1), now_text()))
        conn.execute("UPDATE notify_delivery SET outcome = 'failed', reason = 'interrupted', at = ? WHERE outcome = 'sending'", (now_text(),))


_FOR_GOOD = ('no_mail_server', 'password_unreadable', 'interrupted', 'auth_failed')


def retryable(reason: str | None, status: int | None) -> bool:
    """Whether a failure may pass by itself: the server not reached, a handshake or an answer that took too long, or a 4xx try-again-later. A refusal for good (5xx, a
    refused sign-in) never does."""
    if reason in _FOR_GOOD or (status is not None and status >= 500):   # a 5xx is for good, whatever step it came at
        return False
    if reason in ('rejected_recipient', 'rejected_message'):
        return status is not None and 400 <= status < 500
    return True


DELIVERY_COLUMNS = {'tries': 'INTEGER NOT NULL DEFAULT 0', 'next_at': 'REAL', 'resend_of': 'INTEGER', 'html': 'TEXT', 'columns_json': 'TEXT'}


def migrate(conn) -> None:
    """Give a workspace file made before retries the columns of a delivery they need (each added once); a no-op when the table is not there."""
    if not _has_table(conn):
        return
    have = {row[1] for row in conn.execute('PRAGMA table_info(notify_delivery)')}
    for column, declared in DELIVERY_COLUMNS.items():
        if column not in have:
            conn.execute(f'ALTER TABLE notify_delivery ADD COLUMN {column} {declared}')   # names of this module, never user text
    conn.execute('CREATE TABLE IF NOT EXISTS notify_attempt (id INTEGER PRIMARY KEY AUTOINCREMENT, delivery_id INTEGER NOT NULL, attempt INTEGER NOT NULL, at TEXT NOT NULL, '
                 'outcome TEXT NOT NULL, reason TEXT, smtp_status INTEGER)')
    conn.execute('CREATE INDEX IF NOT EXISTS notify_attempt_delivery ON notify_attempt(delivery_id)')


def drain(conn, sender: 'Sender | None' = None) -> int:
    """Send every queued e-mail that is due, one at a time: each claimed (so it is never sent twice), sent within the deadline, then marked sent, or failed with a
    reason code, or (a failure that may pass, fewer than TRIES tries made) queued again for after the wait of BACKOFF; every try is a line of notify_attempt. Runs
    outside any write; the database is not held while a message goes out. Returns how many were sent."""
    if conn.in_transaction or not _has_table(conn):
        return 0
    migrate(conn)
    sent = 0
    while sender is None or not sender.stopping():
        found = conn.execute("SELECT id, address, subject, text, html, tries FROM notify_delivery WHERE outcome = 'queued' AND (next_at IS NULL OR next_at <= ?) ORDER BY id LIMIT 1",
                             (time.time(),)).fetchall()
        if not found:
            break
        (delivery_id, address, subject, text, page, tries), = found
        if not conn.execute("UPDATE notify_delivery SET outcome = 'sending', tries = tries + 1 WHERE id = ? AND outcome = 'queued'", (delivery_id,)).rowcount:
            continue
        attempt = tries + 1
        clock = _Clock(DEADLINE)
        if sender is not None:
            sender.sending(clock)
        try:
            ok, reason, status = send_one(conn, address, subject, text, clock, page)
        except Exception as exc:   # whatever it was is recorded, without detail that could hold a secret
            ok, reason, status = False, 'error', None
            print(f'notice e-mail {delivery_id} failed: {type(exc).__name__}', file=sys.stderr, flush=True)
        finally:
            clock.done()
            if sender is not None:
                sender.sending(None)
        if not ok and sender is not None and sender.stopping():
            reason = 'interrupted'
        conn.execute('INSERT INTO notify_attempt(delivery_id, attempt, at, outcome, reason, smtp_status) VALUES (?, ?, ?, ?, ?, ?)',
                     (delivery_id, attempt, now_text(), 'sent' if ok else 'failed', reason, status))
        if not ok and attempt < TRIES and retryable(reason, status):
            conn.execute("UPDATE notify_delivery SET outcome = 'queued', reason = ?, smtp_status = ?, at = ?, next_at = ? WHERE id = ?",
                         (reason, status, now_text(), time.time() + BACKOFF[attempt - 1], delivery_id))
            continue
        conn.execute('UPDATE notify_delivery SET outcome = ?, reason = ?, smtp_status = ?, at = ? WHERE id = ?', ('sent' if ok else 'failed', reason, status, now_text(), delivery_id))
        sent += ok
    return sent


class Sender:
    """The service's mail sender: a thread that wakes when a write queued e-mail (and every IDLE seconds anyway), opens the workspace itself and sends."""

    def __init__(self, path):
        self.path = os.path.realpath(path)
        self._wake, self._stop = threading.Event(), threading.Event()
        self._clock: _Clock | None = None
        self._thread: threading.Thread | None = None

    def start(self) -> 'Sender':
        with _senders_lock:
            _senders[self.path] = self
        self._thread = threading.Thread(target=self._loop, name='notice-mail', daemon=True)
        self._wake.set()   # a first look: e-mail queued while no service ran
        self._thread.start()
        return self

    def wake(self) -> None:
        self._wake.set()

    def stopping(self) -> bool:
        return self._stop.is_set()

    def sending(self, clock: _Clock | None) -> None:
        self._clock = clock

    def stop(self, wait: float = 5.0) -> None:
        self._stop.set()
        self._wake.set()
        clock = self._clock
        if clock is not None:   # a message on its way is cut off now, not at its deadline
            clock.expire()
        if self._thread is not None and self._thread is not threading.current_thread():
            self._thread.join(wait)
        with _senders_lock:
            if _senders.get(self.path) is self:
                del _senders[self.path]

    def _loop(self) -> None:
        first = True
        while True:
            self._wake.wait(IDLE)
            self._wake.clear()
            if self._stop.is_set():
                return
            if not os.path.exists(self.path):
                continue
            try:
                conn = open_workspace(self.path)
                try:
                    if first:
                        _interrupted(conn)
                        first = False
                    drain(conn, self)
                finally:
                    conn.close()
            except Exception as exc:   # never a reason for the service to stop; the next look tries again
                print(f'notice e-mails: {type(exc).__name__}', file=sys.stderr, flush=True)
