"""The limits on model use an admin sets (POST /api/workspace/model/limits {cap_tokens, off, share_pct}): the month's cap on tokens for the whole organisation (null: none),
the off switch, and the share of the cap one actor may use (1 to 100 percent). They are rows of `setting` that model_ledger reads from the file on every call. All three are
given each time and checked first; the changes are one transaction with one chained line each (before and after), and nothing is written when nothing changed."""
from __future__ import annotations

from ontology_poc_generator.accounts import transaction
from ontology_poc_generator.lang import tr
from ontology_poc_generator.model_ledger import CAP_SETTING, DEFAULT_SHARE, MAX_CAP, OFF_SETTING, SHARE_SETTING, _share, _whole
from ontology_poc_generator.workspace_store import log_line

class LimitsRefused(ValueError):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def _whole_number(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def current(conn) -> dict:
    """{'cap_tokens': int|None, 'off': bool, 'share_pct': int}, as the file says."""
    found = dict(conn.execute('SELECT key, value FROM setting WHERE key IN (?, ?, ?)', (CAP_SETTING, OFF_SETTING, SHARE_SETTING)).fetchall())
    return {'cap_tokens': _whole(found.get(CAP_SETTING)), 'off': found.get(OFF_SETTING) == '1', 'share_pct': _share(found.get(SHARE_SETTING)) or DEFAULT_SHARE,
            'unreadable': [k for k, s in (('cap_tokens', CAP_SETTING), ('share_pct', SHARE_SETTING)) if s in found and (_whole(found[s]) if k == 'cap_tokens' else _share(found[s])) is None]}


def check(payload) -> dict:
    """The three values, or a refusal that says which one is wrong. The cap is a positive whole number (not a bool) or null; off is true or false; the share is a whole number 1 to 100."""
    if not isinstance(payload, dict):
        raise LimitsRefused(tr('请求要是一个 JSON 对象', 'The request must be a JSON object'))
    wanted = {'cap_tokens', 'off', 'share_pct'}
    if set(payload) != wanted:
        raise LimitsRefused(tr('要写明 cap_tokens、off 和 share_pct，不多不少', 'Give cap_tokens, off and share_pct, and nothing else'))
    cap, off, share = payload['cap_tokens'], payload['off'], payload['share_pct']
    if cap is not None and (not _whole_number(cap) or not 0 < cap <= MAX_CAP):
        raise LimitsRefused(tr(f'cap_tokens 要是 1 到 {MAX_CAP} 的整数，或 null（不设上限）', f'cap_tokens is a whole number from 1 to {MAX_CAP}, or null (no cap)'))
    if not isinstance(off, bool):
        raise LimitsRefused(tr('off 要写 true 或 false', 'off is true or false'))
    if not _whole_number(share) or not 1 <= share <= 100:
        raise LimitsRefused(tr('share_pct 要是 1 到 100 的整数', 'share_pct is a whole number from 1 to 100'))
    return {'cap_tokens': cap, 'off': off, 'share_pct': share}


def change(conn, user: dict, payload) -> dict:
    """Sets the limits: one transaction, a chained `setting_changed` line for each one that changed, with its value before and after. Returns the limits now."""
    wanted = check(payload)
    keys = {'cap_tokens': CAP_SETTING, 'off': OFF_SETTING, 'share_pct': SHARE_SETTING}
    with transaction(conn):
        before = current(conn)
        for name, key in keys.items():
            if before[name] == wanted[name] and name not in before['unreadable']:   # a stored value that is not valid is written over even when the new one is the default
                continue
            value = wanted[name]
            if (name == 'cap_tokens' and value is None) or (name == 'off' and value is False):
                conn.execute('DELETE FROM setting WHERE key = ?', (key,))
            else:
                conn.execute('INSERT OR REPLACE INTO setting(key, value) VALUES (?, ?)', (key, '1' if value is True else str(value)))
            log_line(conn, user['username'], f'setting:{key}', 'setting_changed', {name: before[name] if name not in before['unreadable'] else 'unreadable'}, {name: value}, user.get('id'))
    return wanted
