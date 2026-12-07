"""Notices by e-mail: the workspace's mail server (SMTP) and the sending of what notices.py queued.

E-mail is off until an admin sets the server up on the settings page: host, port, the address mail is sent from, how the connection is secured (STARTTLS,
TLS from the start, or none) and, when the server asks for one, an account and its password. The password is sealed like a data source's (source_vault: kept
out of a copied workspace file, a dump and any printed row) and leaves this module only on the wire to the mail server: no answer, log line, delivery reason or
service log carries it. A password over a connection that is not secured is refused unless the server is on this machine.

A person's address is their attribute `email` (the users page). A notice queued for e-mail is sent after the write that made it is committed (a write that
was rolled back sends nothing); each one is claimed before it is sent, so two senders never send it twice, and ends sent, or failed with the server's reason.
Mail goes out from the request that made it, one connection per message, with a short timeout: this is not a mail queue with retries.
"""
from __future__ import annotations

from email.message import EmailMessage
from email.utils import parseaddr
import ipaddress
import json
import re
import smtplib
import ssl
import sys

from ontology_poc_generator.lang import tr
from ontology_poc_generator.source_vault import VaultError, seal, unseal
from ontology_poc_generator.workspace_sources import _directory
from ontology_poc_generator.workspace_store import log_line, now_text

EMAIL_ATTR = 'email'   # the person attribute that holds where their notices go
TLS_MODES = ('starttls', 'ssl', 'none')
TIMEOUT = 10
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
    log_line(conn, by, 'setting:smtp', 'setting_changed', None, {'smtp': {k: stored[k] for k in ('host', 'port', 'from_address', 'tls', 'username')}, 'password': said})
    return public(conn)


def _scrub(text: str, secret: str | None) -> str:
    """A reason as it may be kept and shown: without the password, on one line, short."""
    text = ' '.join(str(text).split())
    if secret:
        text = text.replace(secret, '***')
    return text[:300]


def _password(conn, s: dict) -> str | None:
    return unseal(_directory(conn), s['secret']) if s.get('secret') else None


def _message(s: dict, to: str, subject: str, body: str) -> EmailMessage:
    message = EmailMessage()
    message['From'] = s['from_address']
    message['To'] = to
    message['Subject'] = subject
    message.set_content(body)
    return message


def send_one(conn, to: str, subject: str, body: str) -> tuple[bool, str | None]:
    """(sent, the reason it failed). Never raises; the reason never holds the password."""
    s = _stored(conn)
    if s is None:
        return False, tr('邮件服务器没有设置', 'No mail server is set up')
    secret = None
    try:
        secret = _password(conn, s)
        if s['tls'] == 'ssl':
            server = smtplib.SMTP_SSL(s['host'], s['port'], timeout=TIMEOUT, context=ssl.create_default_context())
        else:
            server = smtplib.SMTP(s['host'], s['port'], timeout=TIMEOUT)
        try:
            server.ehlo()
            if s['tls'] == 'starttls':
                server.starttls(context=ssl.create_default_context())
                server.ehlo()
            if s.get('username') and secret:
                server.login(s['username'], secret)
            refused = server.send_message(_message(s, to, subject, body))
            if refused:
                return False, _scrub(json.dumps(refused, ensure_ascii=False, default=str), secret)
        finally:
            try:
                server.quit()
            except (smtplib.SMTPException, OSError):
                server.close()
        return True, None
    except VaultError as exc:
        return False, _scrub(exc, secret)
    except smtplib.SMTPRecipientsRefused as exc:
        return False, _scrub('; '.join(f'{code} {msg.decode("utf-8", "replace") if isinstance(msg, bytes) else msg}' for code, msg in exc.recipients.values()), secret)
    except smtplib.SMTPResponseException as exc:
        return False, _scrub(f'{exc.smtp_code} {exc.smtp_error.decode("utf-8", "replace") if isinstance(exc.smtp_error, bytes) else exc.smtp_error}', secret)
    except (smtplib.SMTPException, OSError, ValueError) as exc:
        return False, _scrub(f'{type(exc).__name__}: {exc}', secret)


def flush(conn) -> int:
    """Send every e-mail notices queued, outside any write: each claimed first, then sent and marked sent or failed. Returns how many were sent."""
    if conn.in_transaction:
        return 0
    sent = 0
    for delivery_id, address, subject, text in conn.execute("SELECT id, address, subject, text FROM notify_delivery WHERE outcome = 'queued' ORDER BY id").fetchall():
        claimed = conn.execute("UPDATE notify_delivery SET outcome = 'sending' WHERE id = ? AND outcome = 'queued'", (delivery_id,)).rowcount
        if not claimed:
            continue
        try:
            ok, reason = send_one(conn, address, subject, text)
        except Exception as exc:   # never a notice left half-sent: whatever it was is recorded, without detail that could hold a secret
            ok, reason = False, type(exc).__name__
            print(f'notice e-mail {delivery_id} failed: {type(exc).__name__}', file=sys.stderr, flush=True)
        conn.execute('UPDATE notify_delivery SET outcome = ?, reason = ?, at = ? WHERE id = ?', ('sent' if ok else 'failed', reason, now_text(), delivery_id))
        sent += ok
    return sent
