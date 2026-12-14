"""The skill library (stage 4.1) and the scripts a skill may carry (stage 4.2).

A skill is the text of a SKILL.md folder (skill_import.read_folder checks it as it checks an imported one: outside text, no marker lines) with, optionally, one
Python script and a policy for it. It has two scopes:

  - a space skill, `skill:<name>`: a tracked definition (workspace_store.TRACKED). A builder at the page puts it forward, another person confirms it (a token does
    neither: access.SIGNED_IN_POSTS, PERSON_ONLY_POSTS), and callers always get the content of the last confirmation: an edit changes nothing until it is
    confirmed again. It has a use list (`use`: who may attach it to a profile and run its script; none: everyone) and an edit list (`editors`: who may edit it
    besides its owner and the admins; none: every builder), both set by an admin or its owner and both an edit like any other;
  - a personal skill, `skill:u<owner>:<name>`: its owner's alone. Nobody else sees, uses or edits it, not even an admin; no second person confirms it, because it
    goes into nobody's prompt but its owner's (`profiles`: the profiles the owner attached it to, for their own questions through them). Its owner's edit is in
    use at once.

A profile holds a space skill by reference (agent_profiles, content `library_skills`: names), checked when the reference is first written (published, and the
person on its use list). The prompt reads the skill's last confirmed content at every ask, so confirming a new version changes every profile that holds it, with
no edit to any of them. The text goes to the model in a marked block of its own after the team's instructions (prompt version '+library_skill.v1'), as an imported
skill's does. A profile imported skills keep working as they were (content `imported`): they stay on their profile, and the library lists them as profile-local.

A script is table-mode code, written as a published function's is (published_functions: up to three inputs, each a type, view, rule items or code meanings, and
declared output columns). It runs in the same Python sandbox under the same gate and limits (pipeline_python.run_table), over the inputs read as the person who
asked may read them (published_functions.read_input: their row rules, their hidden columns, confirmed definitions only). The skill's policy, part of what the
second person confirms, says what a request does:

  off      the script never runs (403 'off');
  ask      the request waits as a record (skill_run) until another person, a builder or admin who did not ask, approves it (decide); the approval is for that run, the
           script as it was then (a changed script is 409 'changed'), once. The run is made by the person who asked, with their own reading; the approver reads the
           script and the request, never the output;
  allowed  it runs at once.

Only a person at the page asks, approves or runs: never a token. What the script returns is outside text, labelled and never confirmed (`outside_text`: true,
`confirmed`: false): it is shown to the person who asked and goes into no prompt, no answer and no definition. No model is asked. Every request, decision and run
is a line of the log in the person's name and a record of its own (the script's hash, each input's version and row count, the time, the outcome and the SHA-256 of
the output); the output rows are kept with the record for the person who asked only."""
from __future__ import annotations

import hashlib
import json
import re
import time
import unicodedata

from ontology_poc_generator import agent_profiles, pipeline_python, published_functions, rights, skill_import
from ontology_poc_generator.agent_profiles import ProfileRefused
from ontology_poc_generator.lang import tr
from ontology_poc_generator.object_types import (
    ENGLISH_NAME, TypeRefused, _confirmers, _content, element_row, held_note, write_confirmation)
from ontology_poc_generator.workspace_store import SelfConfirmation, StaleElement, element_state_writes, log_line, now_text

PREFIX = 'skill:'
KIND = 'skill'
SCOPES = ('space', 'personal')
POLICIES = ('off', 'ask', 'allowed')
FIELDS = ('scope', 'files', 'script', 'policy', 'use', 'editors', 'profiles')
MAX_SPACE = 100            # space skills in a workspace
MAX_PERSONAL = 20          # personal skills of one person
MAX_LIBRARY_PER_PROFILE = 5
MAX_ATTACHED = 10          # profiles one personal skill is attached to
MAX_REASON = 200
RUNS_LISTED = 100
RUN_STATES = ('waiting', 'approved', 'rejected', 'running', 'ran', 'failed')
_TABLE = ('CREATE TABLE IF NOT EXISTS skill_run ('
          'id INTEGER PRIMARY KEY AUTOINCREMENT, element_id TEXT NOT NULL, skill TEXT NOT NULL, scope TEXT NOT NULL, skill_version INTEGER, policy TEXT NOT NULL, '
          'script_sha256 TEXT NOT NULL, script_json TEXT NOT NULL, state TEXT NOT NULL CHECK (state IN (\'waiting\', \'approved\', \'rejected\', \'running\', \'ran\', \'failed\')), '
          'requester TEXT, requester_user_id INTEGER, profile TEXT, requested_at TEXT NOT NULL, decided_by TEXT, decided_user_id INTEGER, decided_at TEXT, reason TEXT, '
          'ran_at TEXT, ms INTEGER, rows_out INTEGER, output_sha256 TEXT, inputs_json TEXT, output_json TEXT, error TEXT, sandbox_json TEXT)')
NAME = skill_import.NAME


class SkillRefused(ValueError):
    """A request about a skill that cannot be served: str() says why, in the asker's language; `status` the HTTP status; `code` a reason code or None."""

    def __init__(self, message: str, status: int = 400, code: str | None = None):
        super().__init__(message)
        self.status, self.code = status, code


def _refuse(zh: str, en: str, status: int = 400, code: str | None = None):
    raise SkillRefused(tr(zh, en), status, code)


def _builder(user: dict | None) -> bool:
    return user is None or user.get('role') in ('builder', 'admin')


def _token(user: dict | None) -> bool:
    return user is not None and user.get('token_id') is not None


def _me(user: dict | None) -> int | None:
    return None if user is None else user.get('id')


def _name_of(user: dict | None) -> str:
    return tr('未署名', 'unsigned') if user is None else (user.get('display_name') or user.get('username') or tr('未署名', 'unsigned'))


def _person(user: dict | None, zh: str, en: str) -> None:
    """Writing, approving and running a skill's script is a person's at the page: never a token."""
    if _token(user):
        _refuse(f'{zh}要由本人登录页面来做，令牌不能做', f'{en} is done by a person signed in to the page, not with a token', 403, 'token')


def _converted(call, *args):
    """call(*args), with the refusals of the modules this one is built on said as this one's."""
    try:
        return call(*args)
    except (published_functions.FunctionRefused, SkillRefused) as exc:
        raise SkillRefused(str(exc), exc.status, exc.code) from None
    except ProfileRefused as exc:
        raise SkillRefused(str(exc), exc.status, exc.code) from None
    except TypeRefused as exc:
        raise SkillRefused(str(exc), exc.status) from None


# --- identity ------------------------------------------------------------------------------------------------------------------------------------------

def element_of(scope: str, name: str, owner: int | None) -> str:
    return f'{PREFIX}{name}' if scope == 'space' else f'{PREFIX}u{owner}:{name}'


def public_id(content: dict) -> str:
    """The id the API and the page use: the name of a space skill, '~' and the name of a personal one (its owner's own)."""
    return content['name'] if content['scope'] == 'space' else f'~{content["name"]}'


def _find(conn, user: dict | None, given) -> dict | None:
    """The row a request names (not yet checked to be visible): a name is a space skill, '~name' the asker's own personal one."""
    if not isinstance(given, str):
        return None
    personal = given.startswith('~')
    name = given[1:] if personal else given
    if not NAME.fullmatch(name) or (personal and user is not None and _me(user) is None):
        return None
    return element_row(conn, element_of('personal' if personal else 'space', name, _me(user) if personal else None))


def _listed(user: dict | None, listed: dict | None) -> bool:
    return user is not None and listed is not None and rights._on_list(user, rights._clean(listed) or {'people': [], 'roles': []})


def _owner(conn, row: dict) -> int | None:
    return agent_profiles.owner_of(conn, row)


def visible(conn, row: dict | None, user: dict | None) -> bool:
    """A personal skill is there for its owner alone. A space skill is there for a builder at the page (a draft too), and for anyone else only when it is confirmed
    and their use list lets them use it."""
    if row is None or not row['element_id'].startswith(PREFIX) or not row['content_json']:
        return False
    content = _content(row)
    if content['scope'] == 'personal':
        return _me(user) == content['owner']
    if _builder(user) and not _token(user):
        return True
    out = published_functions.published(conn, row['element_id'])
    return out is not None and may_use(conn, row, user, out['content'])


def may_use(conn, row: dict, user: dict | None, content: dict | None = None) -> bool:
    """Whether this person may attach the skill to a profile and run its script: its use list (none: everyone); the service itself, an admin and the skill's
    owner always; a personal skill, its owner only."""
    content = content or _content(row)
    if content['scope'] == 'personal':
        return _me(user) == content['owner']
    listed = content.get('use')
    if listed is None or user is None or user.get('role') == 'admin':
        return True
    return _listed(user, listed) or (_me(user) is not None and _me(user) == _owner(conn, row))


def _may_edit(conn, user: dict | None, row: dict) -> None:
    """Its owner for a personal skill; for a space skill the person's custom role (rights, the capability of editing profiles) and its edit list."""
    content = _content(row)
    if content['scope'] == 'personal':
        if _me(user) != content['owner']:
            _refuse('没有这个技能', 'There is no such skill', 404)
        return
    verdict = rights.may(conn, user, 'edit_profiles')
    if not verdict.ok:
        raise SkillRefused(verdict.text, 403, verdict.code)
    listed = content.get('editors')
    if listed is None or user is None or user.get('role') == 'admin' or _listed(user, listed) or (_me(user) is not None and _me(user) == _owner(conn, row)):
        return
    _refuse('只有这个技能的主人、编辑名单上的人和管理员能改它', 'Only the skill\'s owner, the people on its edit list and admins may edit it', 403, 'list')


def _may_set_lists(conn, user: dict | None, row: dict | None) -> bool:
    return agent_profiles.may_set_access(conn, row, user)


# --- what a person writes ----------------------------------------------------------------------------------------------------------------------------

def _folder(value) -> dict:
    """The skill's text as read_folder reads it: {name, description, files: [{path, text}]}, every rule of an imported skill's folder checked."""
    if not isinstance(value, list) or not value or not all(isinstance(f, dict) and set(f) == {'path', 'text'} and isinstance(f['path'], str) and isinstance(f['text'], str) for f in value):
        _refuse('files 写成 {path, text} 的列表，要有 SKILL.md', 'files is a list of {path, text}, with a SKILL.md')
    entries = []
    for f in value:
        _converted(skill_import._path, f['path'])
        entries.append((f['path'], f['text'].encode('utf-8')))
    if sum(len(b) for _, b in entries) > skill_import.MAX_ARCHIVE_BYTES:
        _refuse(f'技能最多 {skill_import.MAX_ARCHIVE_BYTES // 1024} KB', f'A skill may be at most {skill_import.MAX_ARCHIVE_BYTES // 1024} KB')
    return _converted(skill_import.read_folder, entries)


def _inputs_visible(conn, user: dict | None, script: dict | None) -> bool:
    """Whether this person may see everything the script reads (each input's type, view, document or meaning): only then are its code and inputs shown to them, or a
    run of it taken from or decided by them."""
    return script is None or all(published_functions._input_visible(conn, user, spec) for spec in script['inputs'])


def _may_confirm_cap(conn, user: dict | None) -> None:
    verdict = rights.may(conn, user, 'confirm')
    if not verdict.ok:
        raise SkillRefused(verdict.text, 403, verdict.code)


def _script(conn, user: dict | None, value) -> dict | None:
    """The script as written, checked as a published function's code is: table-mode code, 1 to three inputs this person may read, declared output columns."""
    if value is None:
        return None
    if not isinstance(value, dict) or set(value) - {'code', 'inputs', 'columns'}:
        _refuse('script 写成 {code, inputs, columns}，或 null 表示没有脚本', 'script is {code, inputs, columns}, or null for none')
    inputs = value.get('inputs')
    most = pipeline_python.TABLE_LIMITS['inputs']
    if not isinstance(inputs, list) or not 1 <= len(inputs) <= most:
        _refuse(f'脚本的输入（inputs）写 1 到 {most} 个', f'The script\'s inputs must be 1 to {most} inputs')
    seen: set = set()
    specs = []
    for item in inputs:
        spec = _converted(published_functions._input_spec, item, seen)
        seen.add(spec['name'])
        if not published_functions._input_visible(conn, user, spec):
            _converted(published_functions._no_input, spec)
        specs.append(spec)
    step = {'id': 'skill', 'mode': 'table', 'code': value.get('code'), 'inputs': [s['name'] for s in specs], 'columns': value.get('columns')}
    label = tr('技能的脚本', "The skill's script")
    try:
        pipeline_python._check_code(step, label, 'tables')
        pipeline_python._new_columns(step, label, [], {})
    except ValueError as exc:
        raise SkillRefused(str(exc)) from None
    return {'code': value['code'], 'inputs': specs, 'columns': [{'name': c['name'], 'type': c['type']} for c in value['columns']]}


def _lists(conn, content_given: dict, old: dict | None) -> dict:
    out = {}
    if content_given.get('use') is not None:
        out['use'] = _converted(agent_profiles._access, conn, content_given['use'], (old or {}).get('use'))
    if content_given.get('editors') is not None:
        out['editors'] = _converted(agent_profiles._editors, conn, content_given['editors'], (old or {}).get('editors'))
    return out


def _profiles(conn, user: dict | None, value, old=()) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list) or len(value) > MAX_ATTACHED or not all(isinstance(v, str) and ENGLISH_NAME.fullmatch(v) for v in value):
        _refuse(f'profiles 写成最多 {MAX_ATTACHED} 个智能体配置的英文名', f'profiles is a list of at most {MAX_ATTACHED} English names of agent profiles')
    out = list(dict.fromkeys(value))
    for name in out:
        if name not in old and not agent_profiles.visible(element_row(conn, agent_profiles.profile_id(name)), user, conn):
            _refuse(f'没有智能体配置 {name}', f'There is no agent profile {name}', 404)
    return out


def _check(conn, user: dict | None, payload: dict, old: dict | None = None) -> dict:
    """The skill as written (an edit: what it does not say is kept), checked. Unknown fields are refused; the scope and the name cannot change."""
    allowed = set(FIELDS) | {'who'} | ({'id', 'version'} if old is not None else set())
    extra = sorted(set(payload) - allowed)
    if extra:
        _refuse(f'技能没有这些字段：{"、".join(extra)}', f'A skill has no field {", ".join(extra)}')
    scope = payload.get('scope', (old or {}).get('scope', 'space'))
    if scope not in SCOPES or (old is not None and scope != old['scope']):
        _refuse(f'scope 写 {"、".join(SCOPES)}（建好之后不能改）', f'scope is one of {", ".join(SCOPES)} (it cannot be changed once made)')
    if scope == 'personal' and (payload.get('use') is not None or payload.get('editors') is not None):
        _refuse('个人技能只有主人能用、能改，没有使用名单和编辑名单', 'A personal skill is its owner\'s alone: it has no use list or edit list')
    if scope == 'space' and payload.get('profiles') is not None:
        _refuse('profiles 只用于个人技能；空间技能由智能体配置的 library_skills 引用', 'profiles is for personal skills; a space skill is held by a profile\'s library_skills')
    if scope == 'personal' and _me(user) is None and user is not None:
        _refuse('个人技能要有账号', 'A personal skill needs an account', 403)
    given = {**(old or {}), **{k: payload[k] for k in FIELDS if k in payload}}
    if old is not None and 'files' not in payload:
        folder = {'name': old['name'], 'description': old['description'], 'files': old['files']}
    else:
        folder = _folder(given.get('files'))
        if folder['name'] == 'runs':
            _refuse('技能不能叫 runs（是运行记录的地址）', 'A skill cannot be named runs (the address of the run records)')
        if old is not None and folder['name'] != old['name']:
            _refuse('技能的名字不能改', "The skill's name cannot be changed")
    script = _script(conn, user, given.get('script')) if ('script' in payload or old is None) else old.get('script')
    policy = given.get('policy', 'off')
    if policy not in POLICIES:
        _refuse(f'policy 写 {"、".join(POLICIES)} 之一', f'policy is one of {", ".join(POLICIES)}')
    if scope == 'personal' and policy == 'ask':
        _refuse('个人技能的脚本不能设为 ask：没有第二个人能看到它，要么 off，要么 allowed', 'A personal skill\'s script cannot be set to ask: no second person may see it, so it is off or allowed', 400, 'personal_ask')
    if script is None and policy != 'off':
        _refuse('这个技能没有脚本', 'This skill has no script', 400, 'no_script')
    out = {'kind': KIND, 'name': folder['name'], 'description': folder['description'], 'scope': scope, 'files': folder['files'], 'policy': policy}
    if scope == 'personal':
        out['owner'] = (old or {}).get('owner', _me(user))
        profiles = _profiles(conn, user, given.get('profiles'), (old or {}).get('profiles') or ())
        if profiles:
            out['profiles'] = profiles
    else:
        out.update(_lists(conn, {k: payload.get(k, (old or {}).get(k)) for k in ('use', 'editors')}, old))
    if script is not None:
        out['script'] = script
    return out


def _write(conn, row: dict | None, content: dict, who: str | None) -> None:
    element = element_of(content['scope'], content['name'], content.get('owner'))
    try:
        with element_state_writes(conn, [(element, 'checked', None, who, content, None, who)], {element: row['version']} if row else None):
            pass
    except StaleElement:
        _refuse('它在你看过之后被改了，请刷新后重新看一遍', 'It was changed after you looked at it. Refresh and look again', 409, 'stale')


def _count(conn, prefix: str) -> int:
    return conn.execute('SELECT COUNT(*) FROM element_state WHERE substr(element_id, 1, ?) = ?', (len(prefix), prefix)).fetchone()[0]


def propose(conn, user: dict | None, payload: dict, who: str | None) -> dict:
    """POST /api/workspace/skills {scope, files, script?, policy?, use?, editors?, profiles?}: a space skill is put forward by `who`, waiting for someone else to
    confirm it; a personal one is its owner's, in use at once."""
    _person(user, '写技能', 'Writing a skill')
    if not _builder(user):
        _refuse('写技能要搭建者', 'Writing a skill needs a builder', 403)
    if not isinstance(payload, dict):
        _refuse('要写成一个对象', 'Send an object')
    if payload.get('scope', 'space') == 'space':
        verdict = rights.may(conn, user, 'edit_profiles')   # as an edit of one: the person's custom role
        if not verdict.ok:
            raise SkillRefused(verdict.text, 403, verdict.code)
    with published_functions._writing(conn):
        content = _check(conn, user, payload)
        element = element_of(content['scope'], content['name'], content.get('owner'))
        if element_row(conn, element) is not None:
            _refuse(f'已经有叫 {content["name"]} 的技能', f'There is already a skill named {content["name"]}', 409)
        if content['scope'] == 'space' and conn.execute("SELECT COUNT(*) FROM element_state WHERE substr(element_id, 1, ?) = ? AND instr(substr(element_id, ?), ':') = 0",
                                                        (len(PREFIX), PREFIX, len(PREFIX) + 1)).fetchone()[0] >= MAX_SPACE:
            _refuse(f'一个工作区最多 {MAX_SPACE} 个空间技能', f'A workspace holds at most {MAX_SPACE} space skills', 409)
        if content['scope'] == 'personal' and _count(conn, f'{PREFIX}u{content["owner"]}:') >= MAX_PERSONAL:
            _refuse(f'一个人最多 {MAX_PERSONAL} 个个人技能', f'A person holds at most {MAX_PERSONAL} personal skills', 409)
        _write(conn, None, content, who)
        return view(conn, user, element_row(conn, element))


def _row(conn, user: dict | None, given) -> dict:
    row = _find(conn, user, given)
    if not visible(conn, row, user):
        _refuse('没有这个技能', 'There is no such skill', 404, 'no_skill')
    return row


def _version(row: dict, payload: dict) -> None:
    version = payload.get('version')
    if isinstance(version, bool) or not isinstance(version, int):
        _refuse('要写你看到的版本（version）', 'Give the version you read (version)')
    if version != row['version']:
        _refuse('它在你看过之后被改了，请刷新后重新看一遍', 'It was changed after you looked at it. Refresh and look again', 409, 'stale')


def update(conn, user: dict | None, payload: dict, who: str | None) -> dict:
    """POST /api/workspace/skills/update {id, version, ...the fields to change}: a change to a space skill puts it forward again as `who`'s, the confirmed version
    staying what profiles get until someone else confirms the change; a personal skill's change is in use at once. The same content changes nothing."""
    _person(user, '改技能', 'Editing a skill')
    if not _builder(user):
        _refuse('改技能要搭建者', 'Editing a skill needs a builder', 403)
    with published_functions._writing(conn):
        row = _row(conn, user, payload.get('id'))
        _may_edit(conn, user, row)
        _version(row, payload)
        old = _content(row)
        if 'script' in old and not _inputs_visible(conn, user, old['script']):
            # a script this editor may not see is, to them, no script: a policy that needs one is refused as for a skill without one, and neither the script nor its
            # policy is changed by what they send (a script or a policy of `off` they send is passed over)
            if payload.get('policy', 'off') != 'off':
                _refuse('这个技能没有脚本', 'This skill has no script', 400, 'no_script')
            payload = {k: v for k, v in payload.items() if k not in ('script', 'policy')}
        content = _check(conn, user, payload, old)
        if any(content.get(k) != old.get(k) for k in ('use', 'editors')) and not _may_set_lists(conn, user, row):
            _refuse('只有管理员和提出这个技能的人能改谁可以用它、谁可以编辑它', 'Only an admin or whoever first put this skill forward may change who can use it and who can edit it', 403)
        if content != old:
            _write(conn, row, content, who)
        return view(conn, user, element_row(conn, row['element_id']))


def confirm(conn, user: dict | None, payload: dict, who: str | None) -> dict:
    """POST /api/workspace/skills/confirm {id, version}: a space skill confirmed by `who` as its next version, unless they wrote or changed it since it was last
    confirmed (403), it moved since they read it (409), or a script input is not confirmed now or is kept from them (409). A personal skill is not confirmed (409)."""
    _person(user, '确认技能', 'Confirming a skill')
    _may_confirm_cap(conn, user)
    if not _builder(user):
        _refuse('确认技能要搭建者', 'Confirming a skill needs a builder', 403)
    with published_functions._writing(conn):
        row = _row(conn, user, payload.get('id'))
        content = _content(row)
        if content['scope'] == 'personal':
            _refuse('个人技能不用确认：它只用在主人自己的提问里', 'A personal skill is not confirmed: it is used only in its owner\'s own questions', 409, 'personal')
        _version(row, payload)
        if row['state'] == 'confirmed':
            _refuse('已经确认过了，没有新的改动', 'Already confirmed: there is no change to confirm', 409)
        if content.get('script'):
            held = _converted(published_functions._unconfirmed, conn, user, {'inputs': content['script']['inputs']})
            if held:
                _refuse(f'现在不能确认：{"；".join(held)}', f'It cannot be confirmed now: {"; ".join(held)}', 409, 'unconfirmed')
        try:
            write_confirmation(conn, row['element_id'], content, None, who, None, {}, version=row['version'])
        except SelfConfirmation as exc:
            raise SkillRefused(str(exc), 403, 'self') from None
        except TypeRefused as exc:
            raise SkillRefused(str(exc), exc.status) from None
        return view(conn, user, element_row(conn, row['element_id']))


# --- what a person reads -----------------------------------------------------------------------------------------------------------------------------

def _files_view(files: list[dict]) -> list[dict]:
    return [{'path': f['path'], 'text': f['text'], 'chars': len(f['text']), 'sha256': hashlib.sha256(f['text'].encode('utf-8')).hexdigest()} for f in files]


def _names(conn, listed: dict | None) -> dict | None:
    if listed is None:
        return None
    from ontology_poc_generator.accounts import list_users
    names = {u['id']: u['display_name'] for u in list_users(conn)}
    return {'people': [{'id': p, 'name': names[p]} for p in listed['people'] if p in names], 'roles': listed['roles']}


def used_by(conn, user: dict | None, name: str) -> list[str]:
    """The profiles (English names) this person may see that hold the space skill by reference."""
    out = []
    for (element,) in conn.execute('SELECT element_id FROM element_state WHERE substr(element_id, 1, ?) = ? ORDER BY element_id', (len(agent_profiles.PROFILE_PREFIX), agent_profiles.PROFILE_PREFIX)):
        row = element_row(conn, element)
        if row is not None and row['content_json'] and agent_profiles.visible(row, user, conn) and name in (_content(row).get('library_skills') or []):
            out.append(_content(row)['english_name'])
    return out


def view(conn, user: dict | None, row: dict) -> dict:
    content = _content(row)
    personal = content['scope'] == 'personal'
    person = _builder(user) and not _token(user)
    out_pub = None if personal else published_functions.published(conn, row['element_id'])
    shown = content if (person or personal) else out_pub['content']   # a viewer reads what is confirmed
    closed = lambda c: 'script' in c and not _inputs_visible(conn, user, c['script'])   # a script that reads what this reader may not see reads as no script at all, as run() answers
    pub = None if out_pub is None else {'version': out_pub['version'], 'confirmed_by': out_pub['confirmed_by'], 'confirmed_at': out_pub['confirmed_at'],
                                        'policy': 'off' if closed(out_pub['content']) else out_pub['content']['policy'], 'has_script': 'script' in out_pub['content'] and not closed(out_pub['content'])}
    out = {'id': public_id(content), 'name': content['name'], 'description': shown['description'], 'scope': content['scope'], 'outside': True,
           'state': 'personal' if personal else row['state'] if person else 'confirmed', 'version': row['version'] if (person or personal) else out_pub['version'], 'files': _files_view(shown['files']), 'policy': 'off' if closed(shown) else shown['policy'],
           'has_script': 'script' in shown and not closed(shown), 'published': pub, 'may_use': may_use(conn, row, user, out_pub['content'] if out_pub else shown),
           'proposed_by': row['proposed_by'] if (person or personal) else None}   # a viewer and a token read the confirmed version only: nothing of a draft after it
    if (person or personal) and 'script' in shown and _inputs_visible(conn, user, shown['script']):   # its code and inputs only for who may see all it reads
        out['script'] = shown['script']
    if personal:
        out['profiles'] = content.get('profiles') or []
        out['may_edit'] = True
        return out
    out['use'] = _names(conn, content.get('use')) if person else None
    out['editors'] = _names(conn, content.get('editors')) if person else None
    if person:
        try:
            _may_edit(conn, user, row)
            out['may_edit'] = True
        except SkillRefused as exc:
            out['may_edit'] = False
            out['edit_blocked'] = {'code': exc.code, 'text': str(exc)}
        out['may_set_lists'] = _may_set_lists(conn, user, row)
        out['used_by'] = used_by(conn, user, content['name'])
        if row['state'] != 'confirmed':
            can, others = _confirmers(conn, row, user)
            out.update(may_confirm=bool(can), who_can_confirm=others, held=held_note(conn, row, others))
    return out


def profile_local(conn, user: dict | None) -> list[dict]:
    """The skills imported onto profiles this person may see (skill_import): kept on their profile as they were, listed beside the library."""
    out = []
    for (element,) in conn.execute('SELECT element_id FROM element_state WHERE substr(element_id, 1, ?) = ? ORDER BY element_id', (len(agent_profiles.PROFILE_PREFIX), agent_profiles.PROFILE_PREFIX)):
        row = element_row(conn, element)
        if row is not None and row['content_json'] and agent_profiles.visible(row, user, conn):
            out += [{'profile': _content(row)['english_name'], 'name': s['name'], 'description': s['description'], 'outside': True, 'files': len(s['files'])}
                    for s in _content(row).get('imported') or []]
    return out


def limits() -> dict:
    return {'space': MAX_SPACE, 'personal': MAX_PERSONAL, 'per_profile': MAX_LIBRARY_PER_PROFILE, 'policies': list(POLICIES), 'scopes': list(SCOPES),
            'inputs': pipeline_python.TABLE_LIMITS['inputs'], 'files': skill_import.limits()}


def listing(conn, user: dict | None) -> dict:
    """GET /api/workspace/skills: the skills this person may see (space ones, then their own personal ones), the skills imported onto profiles they may see, the
    limits; for a builder what a script may read."""
    rows = [element_row(conn, e) for (e,) in conn.execute('SELECT element_id FROM element_state WHERE substr(element_id, 1, ?) = ? ORDER BY element_id', (len(PREFIX), PREFIX)).fetchall()]
    shown = [view(conn, user, r) for r in rows if visible(conn, r, user)]
    shown.sort(key=lambda s: (s['scope'] != 'space', s['name']))
    return {'skills': shown, 'profile_local': profile_local(conn, user) if _builder(user) and not _token(user) else [], 'limits': limits()}   # a profile draft's skills: at the page only


def read(conn, user: dict | None, given) -> dict:
    """GET /api/workspace/skills/<id>."""
    return view(conn, user, _row(conn, user, given))


# --- profiles hold skills ---------------------------------------------------------------------------------------------------------------------------

def profile_refs(conn, user: dict | None, value, old=None) -> list[str]:
    """A profile's `library_skills` as written: names of space skills. A name the profile already held is kept as it is; a new one must be there, confirmed, and
    this person on its use list (404, 409, 403)."""
    if value is None:
        return []
    if not isinstance(value, list) or len(value) > MAX_LIBRARY_PER_PROFILE or not all(isinstance(v, str) for v in value):
        _refuse(f'library_skills 写成最多 {MAX_LIBRARY_PER_PROFILE} 个技能名的列表', f'library_skills is a list of at most {MAX_LIBRARY_PER_PROFILE} skill names')
    out = list(dict.fromkeys(value))
    for name in out:
        if name in (old or ()):
            continue
        row = element_row(conn, element_of('space', name, None)) if NAME.fullmatch(name) else None
        if row is None or not row['content_json'] or _content(row)['scope'] != 'space' or not visible(conn, row, user):
            _refuse(f'资料库里没有技能 {name}', f'There is no library skill {name}', 404, 'no_skill')
        pub = published_functions.published(conn, row['element_id'])
        if pub is None:
            _refuse(f'技能 {name} 还没有确认，不能挂到智能体配置上', f'The skill {name} is not confirmed yet, so it cannot be attached to a profile', 409, 'not_published')
        if not may_use(conn, row, user, pub['content']):
            _refuse(f'你不在技能 {name} 的使用名单上', f'You are not on the use list of the skill {name}', 403, 'use')
    return out


def refs_view(conn, user: dict | None, content: dict) -> list[dict]:
    """What a profile's references say now: each skill's name, description and whether it is confirmed (it is used only when it is)."""
    out = []
    person = _builder(user) and not _token(user)
    for name in content.get('library_skills') or []:
        row = element_row(conn, element_of('space', name, None)) if NAME.fullmatch(name) else None
        pub = published_functions.published(conn, row['element_id']) if row is not None and row['content_json'] else None
        if not person and (pub is None or not may_use(conn, row, user, pub['content'])):
            continue   # a reader who is given nothing of it is told nothing of it: not that it is held, nor that it waits
        out.append({'name': name, 'description': pub['content']['description'] if pub else '', 'confirmed': pub is not None, 'version': pub['version'] if pub else None, 'outside': True})
    return out


def mine_for(conn, user: dict | None, profile: str) -> list[dict]:
    """The person's own personal skills attached to this profile, as {name, description}: only theirs."""
    if user is None or _me(user) is None:
        return []
    out = []
    for (element,) in conn.execute("SELECT element_id FROM element_state WHERE substr(element_id, 1, ?) = ? ORDER BY element_id", (len(f'{PREFIX}u{_me(user)}:'), f'{PREFIX}u{_me(user)}:')):
        row = element_row(conn, element)
        if row is not None and row['content_json'] and profile in (_content(row).get('profiles') or []):
            out.append({'name': _content(row)['name'], 'description': _content(row)['description'], 'outside': True})
    return out


def attached(conn, user: dict | None, content: dict) -> list[dict]:
    """The skills a question through this profile carries, as skill_import keeps one ({name, description, files}): the space skills the profile holds, as last
    confirmed (one not confirmed, or gone, is left out), then the asker's own personal skills attached to it."""
    out = []
    for name in content.get('library_skills') or []:
        row = element_row(conn, element_of('space', name, None)) if NAME.fullmatch(name) else None
        pub = published_functions.published(conn, row['element_id']) if row is not None and row['content_json'] else None
        if pub is not None and may_use(conn, row, user, pub['content']):   # the asker's own use right, now: a skill they are not given is not in their prompt
            out.append({k: pub['content'][k] for k in ('name', 'description', 'files')})
    if _me(user) is not None:
        for (element,) in conn.execute("SELECT element_id FROM element_state WHERE substr(element_id, 1, ?) = ? ORDER BY element_id", (len(f'{PREFIX}u{_me(user)}:'), f'{PREFIX}u{_me(user)}:')):
            row = element_row(conn, element)
            if row is not None and row['content_json'] and content['english_name'] in (_content(row).get('profiles') or []):
                out.append({k: _content(row)[k] for k in ('name', 'description', 'files')})
    return out


# --- the script --------------------------------------------------------------------------------------------------------------------------------------

def _reading(conn):
    return published_functions._reading(conn)


def _script_sha256(script: dict) -> str:
    return hashlib.sha256(json.dumps(script, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode('utf-8')).hexdigest()


def _usable(conn, user: dict | None, row: dict) -> tuple[dict, int | None]:
    """(the content a run uses, its version): a personal skill's own; a space skill's last confirmed (409 when never confirmed, 403 when the use list leaves the
    person out)."""
    content = _content(row)
    if content['scope'] == 'personal':
        return content, row['version']
    out = published_functions.published(conn, row['element_id'])
    if out is None:
        _refuse('这个技能还没有确认，它的脚本不能运行', 'This skill is not confirmed, so its script cannot run', 409, 'not_published')
    if not may_use(conn, row, user, out['content']):
        _refuse('你不在这个技能的使用名单上', 'You are not on this skill\'s use list', 403, 'use')
    return out['content'], out['version']


def _record(conn, given) -> dict | None:
    if isinstance(given, bool) or not isinstance(given, int) or conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'skill_run'").fetchone() is None:
        return None
    found = conn.execute('SELECT * FROM skill_run WHERE id = ?', (given,))
    row = found.fetchone()
    return dict(zip([c[0] for c in found.description], row)) if row else None


def _output_view(rec: dict) -> dict | None:
    if not rec.get('output_json'):
        return None
    from ontology_poc_generator import outside_mcp
    out = json.loads(rec['output_json'])
    return {'outside_text': True, 'confirmed': False, 'label': outside_mcp.label(), 'columns': out['columns'], 'rows': out['rows'], 'rows_sha256': rec['output_sha256']}


def _record_view(conn, rec: dict, user: dict | None, with_output: bool = False) -> dict:
    """A run record as this person reads it: the output only for the person who asked (it was read with their rights), the script only while it waits for a decision
    (what the approver reads)."""
    mine = _me(user) is not None and _me(user) == rec['requester_user_id']
    out = {'id': rec['id'], 'skill': rec['skill'], 'scope': rec['scope'], 'skill_version': rec['skill_version'], 'policy': rec['policy'], 'state': rec['state'],
           'requester': rec['requester'], 'mine': mine, 'profile': rec['profile'], 'requested_at': rec['requested_at'], 'decided_by': rec['decided_by'],
           'decided_at': rec['decided_at'], 'reason': rec['reason'], 'ran_at': rec['ran_at'], 'ms': rec['ms'], 'rows_out': rec['rows_out'], 'output_sha256': rec['output_sha256'],
           'script_sha256': rec['script_sha256'], 'error': rec['error'], 'model_calls': 0, 'outside_text': True, 'inputs': json.loads(rec['inputs_json']) if rec['inputs_json'] else []}
    if rec['state'] in ('waiting', 'approved') and _inputs_visible(conn, user, json.loads(rec['script_json'])):
        out['script'] = json.loads(rec['script_json'])
    seen = _inputs_visible(conn, user, json.loads(rec['script_json']))
    if not seen:
        out['inputs'] = []   # the requester's own run, after they lost sight of an input: no inputs, no output
    if with_output and mine and seen:
        out['output'] = _output_view(rec)
    return out


def _new_record(conn, user: dict | None, row: dict, content: dict, version, state: str, profile, who: str | None) -> dict:
    script = content['script']
    values = {'element_id': row['element_id'], 'skill': public_id(content), 'scope': content['scope'], 'skill_version': version, 'policy': content['policy'],
              'script_sha256': _script_sha256(script), 'script_json': json.dumps(script, ensure_ascii=False, sort_keys=True), 'state': state, 'requester': _name_of(user),
              'requester_user_id': _me(user), 'profile': profile, 'requested_at': now_text()}
    conn.execute(_TABLE)
    cursor = conn.execute(f'INSERT INTO skill_run ({", ".join(values)}) VALUES ({", ".join("?" * len(values))})', tuple(values.values()))
    log_line(conn, who or _name_of(user), row['element_id'], 'skill_run_requested' if state == 'waiting' else 'skill_run_started',
             after={'run': cursor.lastrowid, 'policy': content['policy'], 'script_sha256': values['script_sha256'], 'state': state}, user_id=_me(user))
    return _record(conn, cursor.lastrowid)


def _sample(columns, rows) -> list:
    return [[v[:200] if isinstance(v, str) else v for v in r] for r in rows[:5]]


def _execute(conn, user: dict | None, rec: dict, content: dict, who: str | None) -> dict:
    """Read the inputs as this person may, run the script in the sandbox, keep the outcome in the record (which is `running`): the finished record."""
    script = content['script']
    started = time.monotonic()
    tables, reads = {}, []
    try:
        with _reading(conn):
            for spec in script['inputs']:
                rows, said = _converted(published_functions.read_input, conn, user, spec)
                tables[spec['name']] = rows
                reads.append(said)
    except SkillRefused:
        _finish(conn, rec, 'failed', who, user, error=tr('输入读不了', 'An input could not be read'))
        _refuse('脚本的一个输入现在读不了', 'An input of the script cannot be read now', 409, 'input')   # the input's own refusal may name what it reads: not passed on
    names = [c['name'] for c in script['columns']]
    try:
        got = pipeline_python.run_table(conn, user, tables, script['code'], script['columns'])
    except pipeline_python.PythonStepFailed as exc:
        return _finish(conn, rec, 'failed', who, user, error=str(exc), inputs=reads, ms=_ms(started), sandbox=exc.detail or {})
    except ValueError as exc:   # refused before anything ran: the switch, the runtime, the self-test, the caps
        _finish(conn, rec, 'failed', who, user, error=str(exc), inputs=reads, ms=_ms(started))
        raise SkillRefused(str(exc), 409, 'sandbox') from None
    rows = [[r[n] for n in names] for r in got['rows']]
    output = {'columns': names, 'rows': rows}
    digest = hashlib.sha256(json.dumps(output, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode('utf-8')).hexdigest()
    return _finish(conn, rec, 'ran', who, user, inputs=reads, ms=_ms(started), output=output, digest=digest, sandbox=got['record'])


def _ms(since: float) -> int:
    return round((time.monotonic() - since) * 1000)


def _finish(conn, rec: dict, state: str, who: str | None, user: dict | None, error=None, inputs=None, ms=None, output=None, digest=None, sandbox=None) -> dict:
    with published_functions._writing(conn):
        conn.execute('UPDATE skill_run SET state = ?, ran_at = ?, ms = ?, rows_out = ?, output_sha256 = ?, inputs_json = ?, output_json = ?, error = ?, sandbox_json = ? WHERE id = ?',
                     (state, now_text(), ms, None if output is None else len(output['rows']), digest, json.dumps(inputs or [], ensure_ascii=False),
                      None if output is None else json.dumps(output, ensure_ascii=False), error,
                      json.dumps({k: (sandbox or {}).get(k) for k in ('outcome', 'wall_ms', 'fuel_used', 'stderr_tail')}, ensure_ascii=False) if sandbox else None, rec['id']))
        log_line(conn, who or _name_of(user), rec['element_id'], 'skill_ran' if state == 'ran' else 'skill_run_failed',
                 after={'run': rec['id'], 'state': state, 'rows': None if output is None else len(output['rows']), 'output_sha256': digest}, user_id=_me(user))
        return _record(conn, rec['id'])


def run(conn, user: dict | None, payload: dict, who: str | None) -> dict:
    """POST /api/workspace/skills/run {skill, profile?, request?}: by the skill's policy. off: 403 'off'. allowed: runs, {'record', 'output'}. ask: a request that
    waits, {'record'}; with `request` (the number of a record of this person's own that another person approved) it runs that, once."""
    extra = sorted(set(payload) - {'skill', 'profile', 'request', 'who'})
    if extra:
        _refuse(f'没有这些字段：{"、".join(extra)}', f'No such field: {", ".join(extra)}')
    _person(user, '运行技能的脚本', "Running a skill's script")
    profile = payload.get('profile')
    if profile is not None and not (isinstance(profile, str) and ENGLISH_NAME.fullmatch(profile)):
        _refuse('profile 写智能体配置的英文名', 'profile is the English name of an agent profile')
    with published_functions._writing(conn):
        row = _row(conn, user, payload.get('skill'))
        content, version = _usable(conn, user, row)
        if not content.get('script') or not _inputs_visible(conn, user, content['script']):   # a script this person may not see is, to them, no script
            _refuse('这个技能没有脚本', 'This skill has no script', 409, 'no_script')
        if content['policy'] == 'off':
            _refuse('这个技能的脚本被设为不运行（off）', "This skill's script is set never to run (off)", 403, 'off')
        if payload.get('request') is not None:
            rec = _claim(conn, user, row, content, payload['request'])
        elif content['policy'] == 'ask':
            waiting = conn.execute("SELECT id FROM skill_run WHERE element_id = ? AND requester_user_id IS ? AND state = 'waiting' AND script_sha256 = ?",
                                   (row['element_id'], _me(user), _script_sha256(content['script']))).fetchone() if _table(conn) else None
            rec = _record(conn, waiting[0]) if waiting else _new_record(conn, user, row, content, version, 'waiting', profile, who)
            return {'record': _record_view(conn, rec, user), 'waiting': True}
        else:
            rec = _new_record(conn, user, row, content, version, 'running', profile, who)
    done = _execute(conn, user, rec, content, who)
    return {'record': _record_view(conn, done, user), **({'output': _output_view(done)} if done['state'] == 'ran' else {})}


def _table(conn) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'skill_run'").fetchone() is not None


def _claim(conn, user: dict | None, row: dict, content: dict, given) -> dict:
    """The approved record this person asked, taken for its one run (state running): 404, 403 for another person's, 409 when it is not approved (or was used), or
    when the script is not the one that was approved."""
    rec = _record(conn, given)
    if rec is None or rec['element_id'] != row['element_id']:
        _refuse('没有这个申请', 'There is no such request', 404, 'no_request')
    if rec['requester_user_id'] != _me(user):
        _refuse('这个申请是别人的：批准只对提出的人有效', 'This request is somebody else\'s: an approval is for the person who asked', 403, 'not_yours')
    if rec['state'] != 'approved':
        _refuse(f'这个申请现在是“{rec["state"]}”，不能运行：要先等另一位批准，且一次批准只运行一次', f'This request is {rec["state"]}, so it cannot run: another person must approve it first, and one approval is for one run', 409, 'not_approved')
    if rec['script_sha256'] != _script_sha256(content['script']):
        _refuse('技能的脚本在批准之后改过了，批准只对当时的脚本有效，请重新申请', 'The skill\'s script changed after the approval, which was for the script as it was: ask again', 409, 'changed')
    if conn.execute("UPDATE skill_run SET state = 'running' WHERE id = ? AND state = 'approved'", (rec['id'],)).rowcount != 1:   # the one claim: a second run of the same approval finds it gone
        _refuse('这次批准已经被用过了', 'This approval was already used', 409, 'not_approved')
    return _record(conn, rec['id'])


def decide(conn, user: dict | None, payload: dict, who: str | None) -> dict:
    """POST /api/workspace/skills/decide {request, decision: approve|reject, reason?}: by a builder or admin who is not the person who asked. The approval is for that
    run: the script as it was, once. Neither a token nor the one who asked decides."""
    extra = sorted(set(payload) - {'request', 'decision', 'reason', 'who'})
    if extra:
        _refuse(f'没有这些字段：{"、".join(extra)}', f'No such field: {", ".join(extra)}')
    _person(user, '批准技能的脚本运行', "Approving a skill's script run")
    rights.withheld('confirm')   # a custom role that withdrew confirming approves nothing, whichever route reached here
    _may_confirm_cap(conn, user)
    if not _builder(user):
        _refuse('批准运行要搭建者', 'Approving a run needs a builder', 403)
    decision, reason = payload.get('decision'), payload.get('reason')
    if decision not in ('approve', 'reject'):
        _refuse('decision 写 approve 或 reject', 'decision is approve or reject')
    if reason is not None and (not isinstance(reason, str) or len(reason) > MAX_REASON or any(unicodedata.category(c) in ('Cc', 'Zl', 'Zp') for c in reason)):
        _refuse(f'理由最多 {MAX_REASON} 个字，不能换行', f'The reason is at most {MAX_REASON} characters, on one line')
    with published_functions._writing(conn):
        rec = _record(conn, payload.get('request'))
        if rec is None:
            _refuse('没有这个申请', 'There is no such request', 404, 'no_request')
        if rec['scope'] == 'personal' or not _inputs_visible(conn, user, json.loads(rec['script_json'])):   # a personal skill's runs are its owner's: nobody else decides on them or sees them
            _refuse('没有这个申请', 'There is no such request', 404, 'no_request')
        if rec['state'] != 'waiting':
            _refuse(f'这个申请已经是“{rec["state"]}”', f'This request is already {rec["state"]}', 409, 'decided')
        if rec['requester_user_id'] is not None and rec['requester_user_id'] == _me(user):
            _refuse('自己申请的运行要另一位来批准', 'A run you asked for is approved by someone else', 403, 'self')
        state = 'approved' if decision == 'approve' else 'rejected'
        conn.execute('UPDATE skill_run SET state = ?, decided_by = ?, decided_user_id = ?, decided_at = ?, reason = ? WHERE id = ? AND state = ?',
                     (state, _name_of(user), _me(user), now_text(), reason.strip() if reason else None, rec['id'], 'waiting'))
        log_line(conn, who or _name_of(user), rec['element_id'], f'skill_run_{state}', after={'run': rec['id'], 'requester': rec['requester'], 'reason': reason}, user_id=_me(user))
        return {'record': _record_view(conn, _record(conn, rec['id']), user)}


def _seen_record(conn, rec: dict, user: dict | None) -> bool:
    """A run record is its requester's. A builder at the page also reads one of a space skill that waits for a decision, an admin every one of a space skill: but only
    someone who may see everything the script reads, so that, as with a type that is not there, no run and no reason of it shows. A personal skill's runs are its
    owner's alone, an admin's too."""
    if rec['scope'] == 'personal':
        return rec['requester_user_id'] == _me(user)
    if rec['requester_user_id'] is not None and rec['requester_user_id'] == _me(user):
        return True
    if not _inputs_visible(conn, user, json.loads(rec['script_json'])):
        return False
    if user is None or (user.get('role') == 'admin' and not _token(user)):
        return True
    return _builder(user) and not _token(user) and rec['state'] in ('waiting', 'approved', 'rejected')


def runs(conn, user: dict | None) -> dict:
    """GET /api/workspace/skills/runs: this person's run records, newest first, and for a builder those waiting for a decision."""
    if not _table(conn):
        return {'runs': []}
    found = conn.execute('SELECT * FROM skill_run ORDER BY id DESC')
    names = [c[0] for c in found.description]
    out = []
    for r in found:
        rec = dict(zip(names, r))
        if _seen_record(conn, rec, user):
            out.append(_record_view(conn, rec, user))
        if len(out) >= RUNS_LISTED:
            break
    return {'runs': out}


def run_record(conn, user: dict | None, given) -> dict:
    """GET /api/workspace/skills/runs/<n>: one record; its output only for the person who asked."""
    try:
        number = int(given)
    except (TypeError, ValueError):
        number = None
    rec = _record(conn, number)
    if rec is None or not _seen_record(conn, rec, user):
        _refuse('没有这条运行记录', 'There is no such run record', 404)
    return {**_record_view(conn, rec, user, with_output=True)}


def waiting_cards(conn, user: dict | None) -> list[dict]:
    """The requests waiting for a decision, as cards of the review queue (review_queue): for a builder at the page; the one who asked sees theirs without a button."""
    if not _table(conn) or not _builder(user) or _token(user):
        return []
    out = []
    found = conn.execute("SELECT * FROM skill_run WHERE state = 'waiting' AND scope = 'space' ORDER BY id")
    names = [c[0] for c in found.description]
    for r in found.fetchall():
        rec = dict(zip(names, r))
        mine = rec['requester_user_id'] is not None and rec['requester_user_id'] == _me(user)
        script = json.loads(rec['script_json'])
        seen = _inputs_visible(conn, user, script)
        if not seen and not mine:
            continue   # a request for what this person may not see is not theirs to read or decide
        may = rights.may(conn, user, 'confirm').ok
        out.append({'element': f'skillrun:{rec["id"]}', 'kind': 'skill_run', 'record': rec['id'], 'skill': rec['skill'], 'scope': rec['scope'], 'policy': rec['policy'],
                    'title': tr(f'运行技能 {rec["skill"]} 的脚本', f'Run the script of the skill {rec["skill"]}'), 'id': rec['skill'], 'version': 0, 'state': 'pending',
                    'lines': [{'ok': True, 'text': tr(f'{rec["requester"]} 想运行这个技能的脚本：读的是 {rec["requester"]} 自己能读的数据，输出是外部文字，不算确认',
                                                      f'{rec["requester"]} wants to run this skill\'s script: it reads what {rec["requester"]} may read, and its output is outside text, never confirmed')},
                              {'ok': True, 'text': tr(f'脚本哈希 {rec["script_sha256"][:12]}；批准只对这一次、这份脚本有效', f'Script hash {rec["script_sha256"][:12]}; the approval is for this one run of this script')}],
                    **({'script': script} if seen else {}), 'can_confirm': bool(not mine and seen and may), 'can_withdraw': False, 'confirmers': [], 'proposed_by': rec['requester'],
                    'written_at': rec['requested_at'], 'reason': None, 'model_draft': False, 'meanings_blocking': [], 'waiting_on': []})
    return out
