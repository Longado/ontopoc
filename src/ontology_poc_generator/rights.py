"""Who may author what: capabilities, custom roles that narrow a built-in role, and an edit list on each asset (card edit-rights-custom-roles).

Capabilities (CAPS) are what a person may author: edit types, confirm, decide actions... Each POST of the route table names the one it uses
(access.TABLE's fourth column). A built-in role holds every capability of the routes its rank allows (BUILTIN, derived from the table, so it cannot drift).

A custom role (role_def) is a named bundle that only narrows Viewer or Builder: its capabilities are checked against its base's at every write, there is no
custom admin role, and `user.role` keeps the base role. Everything about what a person reads (row rules, type lists, the admin bypass, "a viewer reads
numbers") reads `user.role` and is decided as before: this module decides authoring only, and row_rules, type_access and the readers never import it.
Its capabilities are loaded with the person on every request (accounts.session_user, token_user), so an edited role acts at the next request.

An edit list (asset_editors; an agent profile keeps its own in its content, changed as an edit another person confirms) names people and roles (a built-in
role, or role:<id>) who may edit a type, a function, a board or a profile. Its owner and the admins are always on it. No list means today's rule: every
builder for types, profiles and functions; the owner and admins for boards. Being on a list never adds a capability: a viewer on it edits nothing.

may() answers in this order: no sign-in or an admin, yes; a token never confirms; the base role lacks the capability, `base`; the custom role withdrew it,
`role`; no asset, yes; no list, the kind's default; the owner, or a person or role on the list, yes; else `list`. Each refusal carries the sentence the
page shows in place of the Edit button and a refused POST answers with (EN and ZH).

The rows behind a type follow its list too (may_write_dataset): writing a dataset (an upload, a pull or refresh, a pipeline's output, deleting it, a schedule
that does one later, and each scheduled run, as its maker) needs a place on the edit list of every type the dataset backs (the act's own capability gates the
act); one that backs no type keeps the builder's
rule. Every writer of a dataset version is listed in DATASET_WRITERS; groups on types and shared definitions have no list of their own yet (NOT_COVERED).

withheld() is the same question asked where a confirmation, an approval or a checked number is written (workspace_store.element_state_writes,
object_types.write_confirmation, object_actions._write_state...), of the person acting in this thread: a route that carries a confirmation in its body
(a view saved with `confirm`, code meanings) is refused there whatever path reached it. It refuses only what a custom role withdrew, so the built-in roles
decide as before; the reply of such a request says 403 and `role` whichever handler caught it (refusal_in)."""
from __future__ import annotations

import json
import re
from contextvars import ContextVar
from datetime import datetime, timezone
from typing import NamedTuple

from ontology_poc_generator.actor import current_actor
from ontology_poc_generator.lang import tr

CAPS = ('confirm', 'edit_types', 'edit_pipelines', 'edit_actions', 'decide_actions', 'edit_boards', 'edit_profiles', 'edit_functions', 'manage_sources',
        'manage_watches', 'edit_rules', 'ask', 'subscribe', 'admin')
BASES = ('viewer', 'builder')   # what a custom role may narrow: never an admin
KINDS = ('type', 'profile', 'function', 'board')
KIND_CAP = {'type': 'edit_types', 'profile': 'edit_profiles', 'function': 'edit_functions', 'board': 'edit_boards'}
MAX_NAME = 40
MAX_ROLES = 50
MAX_PEOPLE = 200   # people on one edit list
ROLE_KEY = re.compile(r'role:([1-9][0-9]{0,8})')

SCHEMA = '''
CREATE TABLE IF NOT EXISTS role_def (
    id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL UNIQUE COLLATE NOCASE, base TEXT NOT NULL CHECK (base IN ('viewer', 'builder')), caps_json TEXT NOT NULL,
    version INTEGER NOT NULL DEFAULT 1, created_by TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS asset_editors (
    kind TEXT NOT NULL, asset_id TEXT NOT NULL, owner_id INTEGER, people_json TEXT, roles_json TEXT, version INTEGER NOT NULL DEFAULT 1, updated_by TEXT, updated_at TEXT,
    PRIMARY KEY (kind, asset_id));
'''   # people_json NULL: no list (today's rule), only an owner an admin handed the asset to


def _derive() -> dict[str, frozenset]:
    from ontology_poc_generator.access import BELOW_RANK, TABLE, allows, caps_named
    out = {role: frozenset(c for _, pattern, needed, cap in TABLE if allows(role, needed) and allows(role, BELOW_RANK.get(pattern, needed)) for c in caps_named(cap))
           for role in ('viewer', 'builder', 'admin')}
    assert out['admin'] == frozenset(CAPS), sorted(out['admin'] ^ frozenset(CAPS))   # every capability is on some route, and the table names none but these
    return out


BUILTIN = _derive()


class Verdict(NamedTuple):
    ok: bool
    code: str | None = None   # base, role, list or token
    text: str | None = None


YES = Verdict(True)


class RightsRefused(ValueError):
    """A refusal said to the person: str() says why, `status` the HTTP status, `code` the reason (base, role, list, token) or None."""

    def __init__(self, message: str, status: int = 400, code: str | None = None):
        super().__init__(message)
        self.status, self.code = status, code


def _refuse(zh: str, en: str, status: int = 400, code: str | None = None):
    raise RightsRefused(tr(zh, en), status, code)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


# --- what a person holds ---------------------------------------------------------------------------------------------------------------------------------

def custom_key(user: dict | None) -> str | None:
    """role:<id> of the custom role this person holds, or None."""
    custom = (user or {}).get('custom_role')
    return f'role:{custom["id"]}' if isinstance(custom, dict) and custom.get('id') is not None else None


def caps_of(user: dict | None) -> frozenset:
    """The capabilities this person holds now: their base role's bundle, narrowed by their custom role. Never more than the base, whatever is stored."""
    if user is None:
        return BUILTIN['admin']   # no sign-in: the local service acts as the admin
    base = BUILTIN.get(user.get('role'), frozenset())
    custom = user.get('custom_role')
    if isinstance(custom, dict) and user.get('role') in BASES:
        return base & frozenset(c for c in custom.get('caps') or () if isinstance(c, str))
    return base


def _cap_words(cap: str) -> str:
    return {'confirm': tr('确认', 'confirming'), 'edit_types': tr('改类型', 'editing types'), 'edit_pipelines': tr('改数据管道', 'editing pipelines'),
            'edit_actions': tr('写动作', 'writing actions'), 'decide_actions': tr('批准动作', 'approving actions'), 'edit_boards': tr('改看板', 'editing boards'),
            'edit_profiles': tr('改智能体配置', 'editing agent profiles'), 'edit_functions': tr('改函数', 'editing functions'),
            'manage_sources': tr('管数据来源', 'managing data sources'), 'manage_watches': tr('管提醒', 'managing watches'),
            'edit_rules': tr('改规则和文档', 'editing rules and documents'), 'ask': tr('提问', 'asking questions'), 'subscribe': tr('订阅提醒', 'subscribing to watches'),
            'admin': tr('管理', 'administering')}.get(cap, cap)


def _kind_words(kind: str, plural: bool = False) -> str:
    zh = {'type': '类型', 'profile': '智能体配置', 'function': '函数', 'board': '看板'}.get(kind, kind)
    en = {'type': 'type', 'profile': 'agent profile', 'function': 'function', 'board': 'board'}.get(kind, kind)
    return tr(zh, en + 's' if plural else en)


_said: ContextVar[str | None] = ContextVar('withheld_said', default=None)


def withheld(cap: str) -> None:
    """Raises RightsRefused (403, `role`) when the person acting in this thread holds a custom role that withdrew `cap` from their base role. Called by the
    writers of a confirmation, an approval or a checked number, inside their transaction, so nothing of the write is kept. Work nobody asked for (no actor)
    and what the base role already lacks are decided where they always were."""
    user = current_actor()
    if not withdrawn(user, cap):
        return
    text = role_text(user, cap)
    _said.set(text)
    raise RightsRefused(text, 403, 'role')


def clear_said() -> None:
    """A new request on this thread: no refusal of the last one stays."""
    _said.set(None)


def refusal_in(status: int, payload) -> tuple[int, object]:
    """The reply of a request withheld() refused, whichever handler caught the refusal and with whatever status: 403 and code `role`."""
    text = _said.get()
    if text is None or status < 400 or not isinstance(payload, dict) or text not in str(payload.get('error') or ''):
        return status, payload
    return 403, {**payload, 'error': text, 'code': 'role'}   # the refusal's own sentence, not the handler's wrapping of it


def role_text(user: dict | None, cap: str) -> str:
    name = ((user or {}).get('custom_role') or {}).get('name') or ''
    return tr(f'你的角色「{name}」不含{_cap_words(cap)}。', f'Your role, {name}, does not include {_cap_words(cap)}.')


def base_text(kind: str | None) -> str:
    what = _kind_words(kind or 'board', plural=True)
    return tr(f'查看者只能看{what}，改要建设者。', f'Viewers read {what}; editing needs a builder.')


def token_text() -> str:
    from ontology_poc_generator.auth_http import person_only
    return person_only('')


# --- the edit list of an asset ---------------------------------------------------------------------------------------------------------------------------

def element_of(kind: str, asset_id) -> str:
    """The log's element id of an asset."""
    if kind == 'type':
        from ontology_poc_generator.object_types import type_id
        return type_id(str(asset_id))
    if kind == 'profile':
        from ontology_poc_generator.agent_profiles import profile_id
        return profile_id(str(asset_id))
    if kind == 'function':
        from ontology_poc_generator.published_functions import function_id
        return function_id(str(asset_id))
    return f'dashboard:{asset_id}'


def _clean(value) -> dict | None:
    """A stored list as {'people': [ids], 'roles': [keys]}, or None for no list (or one that cannot be read: today's rule)."""
    if not isinstance(value, dict) or not isinstance(value.get('people'), list) or not isinstance(value.get('roles'), list):
        return None
    return {'people': [p for p in value['people'] if isinstance(p, int) and not isinstance(p, bool)], 'roles': [r for r in value['roles'] if isinstance(r, str)]}


def _stored(conn, kind: str, asset_id) -> tuple | None:
    return conn.execute('SELECT owner_id, people_json, roles_json, version FROM asset_editors WHERE kind = ? AND asset_id = ?', (kind, str(asset_id))).fetchone()


def _profile_row(conn, asset_id):
    from ontology_poc_generator.agent_profiles import profile_id
    from ontology_poc_generator.object_types import element_row
    return element_row(conn, profile_id(str(asset_id)))


def edit_list(conn, kind: str, asset_id) -> dict | None:
    """The asset's edit list ({'people', 'roles'}), or None: today's rule."""
    if kind == 'profile':
        row = _profile_row(conn, asset_id)
        if row is None:
            return None
        from ontology_poc_generator.object_types import _content
        try:
            return _clean(_content(row).get('editors'))
        except (ValueError, TypeError, AttributeError):
            return None
    found = _stored(conn, kind, asset_id)
    if found is None or found[1] is None:
        return None
    try:
        return _clean({'people': json.loads(found[1]), 'roles': json.loads(found[2] or '[]')})
    except ValueError:
        return None


def owner_id(conn, kind: str, asset_id) -> int | None:
    """Who owns the asset: a board's owner, a profile's first proposer, or for a type or a function the one an admin handed it to, else its first proposer."""
    if kind == 'board':
        found = conn.execute('SELECT owner_id FROM dashboard WHERE id = ?', (asset_id,)).fetchone() if _board_table(conn) else None
        return found[0] if found and found[0] else None
    if kind != 'profile':
        found = _stored(conn, kind, asset_id)
        if found is not None and found[0] is not None:
            return found[0]
    from ontology_poc_generator.agent_profiles import owner_of
    return owner_of(conn, {'element_id': element_of(kind, asset_id)})


def _board_table(conn) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'dashboard'").fetchone() is not None


def _on_list(user: dict, listed: dict) -> bool:
    return user.get('id') in listed['people'] or user.get('role') in listed['roles'] or (custom_key(user) or '') in listed['roles']


def _names(conn) -> dict[int, str]:
    return {i: n for i, n in conn.execute('SELECT id, display_name FROM user')}


def _role_names(conn) -> dict[str, str]:
    from ontology_poc_generator.accounts import ROLE_LABEL
    out = {r: ROLE_LABEL[r] for r in ('viewer', 'builder', 'admin')}
    out.update({f'role:{i}': n for i, n in conn.execute('SELECT id, name FROM role_def')})
    return out


def list_text(conn, kind: str, asset_id, listed: dict | None) -> str:
    """"Only Ann (owner), Catalog desk and admins edit this type." Shown only on an asset the reader may already open."""
    names, roles = _names(conn), _role_names(conn)
    owner = owner_id(conn, kind, asset_id)
    people = [names[p] for p in (listed or {}).get('people', []) if p in names and p != owner]
    groups = [roles[r] for r in (listed or {}).get('roles', []) if r in roles and r != 'admin']
    zh = ([f'{names[owner]}（主人）'] if owner in names else []) + people + groups
    en = ([f'{names[owner]} (owner)'] if owner in names else []) + people + groups
    what = _kind_words(kind)
    return tr(f'只有 {"、".join(zh)} 和管理员能改这个{what}。' if zh else f'只有管理员能改这个{what}。',
              f'Only {", ".join(en)} and admins edit this {what}.' if en else f'Only admins edit this {what}.')


def may(conn, user: dict | None, cap: str, asset: tuple[str, object] | None = None) -> Verdict:
    """Whether this person may use `cap`, on `asset` (kind, id) when given. See the module's docstring for the order."""
    if user is None or user.get('role') == 'admin':
        return YES
    if cap == 'confirm' and user.get('token_id') is not None:
        return Verdict(False, 'token', token_text())
    kind = asset[0] if asset else None
    if cap not in BUILTIN.get(user.get('role'), frozenset()):
        return Verdict(False, 'base', base_text(kind))
    if cap not in caps_of(user):
        return Verdict(False, 'role', role_text(user, cap))
    if asset is None:
        return YES
    return on_list(conn, user, kind, asset[1])


def on_list(conn, user: dict | None, kind: str, asset_id) -> Verdict:
    """may()'s last steps alone: the edit list of the asset (no list: the kind's default; the owner, or a person or role on it), whatever the capability."""
    if user is None or user.get('role') == 'admin':
        return YES
    listed = edit_list(conn, kind, asset_id)
    if listed is None and kind != 'board':   # today's rule: every builder
        return YES
    owner = owner_id(conn, kind, asset_id)
    if listed is None:
        if user.get('id') != owner:
            return Verdict(False, 'list', tr('只有看板的主人或管理员能改它', 'Only the board owner or an admin can change it'))   # today's words
        return YES
    if (owner is not None and user.get('id') == owner) or _on_list(user, listed):
        return YES
    return Verdict(False, 'list', list_text(conn, kind, asset_id, listed))


# --- the rows behind a type -----------------------------------------------------------------------------------------------------------------------------

# What no edit list covers yet: any builder whose role holds the capability decides it, as before the lists. Named so the gap is not silent; covering one is a
# decision of its own (tests/test_dataset_rights.py names this set). A key with a dot is a writer of a dataset version the sweep there finds (DATASET_WRITERS).
NOT_COVERED = {
    'type_group': 'groups on object types (type_groups): a builder with edit_types sets a group and moves into it any type they may see',
    'shared_definition': 'value types and shared properties (shared_definitions): a builder with edit_types writes, edits and deletes one',
    'workspace_store.check_bundle': "the early screen's build stores its tables with keeps_current: a name that has a current version keeps it, so no type's rows "
                                    'change (a name with none gets one: no type reads it yet)',
    'workspace_datasets.own_words': "a version's request to own its model-written words (changes_json): its rows do not change; only the person who uploaded "
                                    'the version asks, and that upload was held to the lists',
    'workspace_datasets.confirm_own': "takes the model-written mark off columns of a version (column_mark, changes_json), confirmed by another builder or an "
                                      'admin: its rows do not change; whether a type\'s list holds for its marks too is not decided',
}

# Every place in the product that stores a dataset version and makes it current, or removes one (module.function), and what holds it to may_write_dataset.
# tests/test_dataset_rights.py finds each call of the writers and fails on one listed neither here nor in NOT_COVERED.
DATASET_WRITERS = {
    'workspace_datasets.upload': '_part_jobs: refuse_dataset for each name, before the file is planned (the preview runs the same upload on a copy)',
    'ontology_server.workspace_delete': 'may_write_dataset under runs_lock, after dataset_hidden and before the readers are named and delete_dataset removes it',
    'workspace_sources.refresh_table': 'pull_table (and refresh_dataset through it) before the database is read; again under the lock; a schedule: _run_source',
    'workspace_pipelines._write_outputs': 'run_now and fill_answers before the run; again after BEGIN IMMEDIATE; editing, confirming and making the pipeline too',
    'object_actions.decide': 'the approver, on every dataset the approval writes (_datasets_written), before any row is written',
    'action_batches._approve': 'the approver, on the dataset of the batch: in decide before the lock, again inside the write after BEGIN IMMEDIATE',
    'object_actions._write_step': "a chain's step, written inside decide after its approver was checked on every step's dataset",
    'case_drafter.draft': 'before the model is asked; again under the lock beside _name_free',
}


def types_backed(conn, name: str) -> list[str]:
    """The English names of the types that read the dataset `name` (any state)."""
    from ontology_poc_generator.object_types import TYPE_PREFIX
    return [e[len(TYPE_PREFIX):] for (e,) in conn.execute("SELECT element_id FROM element_state WHERE substr(element_id, 1, ?) = ? AND json_extract(content_json, '$.dataset') = ? "
                                                         'ORDER BY element_id', (len(TYPE_PREFIX), TYPE_PREFIX, name))]


def _dataset_text(conn, user: dict | None, name: str, english: str, verdict: Verdict) -> str:
    """The refusal of a write to a dataset: the type it holds the rows of and why this person may not edit it (a type they may see: may_write_dataset)."""
    from ontology_poc_generator.object_types import _content, element_row, type_id
    row = element_row(conn, type_id(english))
    if row is None:
        return tr(f'数据集“{name}”是一个你不能改的类型的数据。', f'The dataset "{name}" holds the rows of a type you may not edit.')
    shown = _content(row).get('name') or english
    return tr(f'数据集“{name}”是类型“{shown}”的数据。{verdict.text}', f'The dataset "{name}" holds the rows of the type "{shown}". {verdict.text}')


def may_write_dataset(conn, user: dict | None, name: str) -> Verdict:
    """Whether this person may write the dataset `name`: upload to it (a new version, overwrite, update by key), pull or refresh it, write it as a pipeline's
    output (or write, edit or confirm the pipeline that does), approve an action that writes it, draft a case set into it, delete it, or make a schedule that
    does one of these later. They must be on the edit list of every type that reads it (on_list, on each); the
    first refusal is the answer, with its code (list). The act that writes the rows is gated by its own capability (manage_sources to upload,
    decide_actions to approve, confirm to confirm...): the rows add the edit lists of their types (on_list), not edit_types on top. A dataset no type reads keeps the builder's rule: the route's capability decides. A type
    this person may not see is as one that is not there (its list would say it exists): a write that must not reach it is refused by dataset_hidden first."""
    if user is None or user.get('role') == 'admin':
        return YES
    from ontology_poc_generator.object_types import _visible, element_row, type_id
    for english in types_backed(conn, name):
        row = element_row(conn, type_id(english))
        if row is not None and not _visible(conn, row, user):
            continue
        verdict = on_list(conn, user, 'type', english)
        if not verdict.ok:
            return Verdict(False, verdict.code, _dataset_text(conn, user, name, english, verdict))
    return YES


def refuse_dataset(conn, user: dict | None, names, exc_type=None, **more) -> None:
    """Raise RightsRefused (403, with the code), or exc_type(text, 403, ...) as refuse_unless builds it, when this person may not write one of the datasets
    `names`."""
    for name in names:
        verdict = may_write_dataset(conn, user, name)
        if not verdict.ok:
            if exc_type is None:
                raise RightsRefused(verdict.text, 403, verdict.code)
            raise exc_type(verdict.text, 403, **{k: v(verdict.code) for k, v in more.items()})


def listed_editor(conn, user: dict | None, kind: str, asset_id) -> bool:
    """Whether a list names this person (by id or role) and their role lets them edit: what a board's own owner-or-admin checks add."""
    if user is None:
        return False
    listed = edit_list(conn, kind, asset_id)
    return listed is not None and _on_list(user, listed) and KIND_CAP[kind] in caps_of(user)


def ask_names(conn, kind: str, asset_id) -> list[str]:
    """Whom to ask about an asset: its owner, then the active admins, as names."""
    names = _names(conn)
    owner = owner_id(conn, kind, asset_id)
    admins = [n for (n,) in conn.execute("SELECT display_name FROM user WHERE role = 'admin' AND disabled = 0 ORDER BY id")]
    return ([names[owner]] if owner in names else []) + [a for a in admins if owner not in names or a != names[owner]]


def blocked(conn, user: dict | None, kind: str, asset_id) -> dict | None:
    """What an asset's detail answer carries when a builder may not edit it because of a custom role or an edit list: {code, text, ask}. None otherwise,
    so a workspace with no custom role and no list answers what it always did (a viewer is told nothing new either)."""
    if user is None or user.get('role') != 'builder' or user.get('token_id') is not None:
        return None
    verdict = may(conn, user, KIND_CAP[kind], (kind, asset_id))
    if verdict.ok or verdict.code not in ('role', 'list') or (verdict.code == 'list' and edit_list(conn, kind, asset_id) is None):
        return None
    return {'code': verdict.code, 'text': verdict.text, 'ask': ask_names(conn, kind, asset_id)}


def refuse_unless(conn, user: dict | None, kind: str, asset_id, exc_type, **more):
    """Raise exc_type(text, 403, ...) when this person may not edit the asset; the reason code goes where exc_type carries it (`more` builds the extra)."""
    verdict = may(conn, user, KIND_CAP[kind], (kind, asset_id))
    if not verdict.ok:
        raise exc_type(verdict.text, 403, **{k: v(verdict.code) for k, v in more.items()})


# --- seeing and setting an edit list --------------------------------------------------------------------------------------------------------------------

def visible(conn, user: dict | None, kind: str, asset_id) -> bool:
    """Whether this person may open the asset at all: the list is not shown on what they cannot see (the same 404 as a name that is not there)."""
    if not isinstance(asset_id, (str, int)) or isinstance(asset_id, bool):
        return False
    if kind == 'type':
        from ontology_poc_generator.object_types import _visible as type_visible, element_row, type_id
        row = element_row(conn, type_id(str(asset_id)))
        return row is not None and type_visible(conn, row, user)
    if kind == 'profile':
        from ontology_poc_generator import agent_profiles
        return agent_profiles.visible(_profile_row(conn, asset_id), user, conn)
    if kind == 'function':
        from ontology_poc_generator import published_functions
        from ontology_poc_generator.object_types import element_row
        return published_functions.visible(conn, element_row(conn, published_functions.function_id(str(asset_id))), user)
    from ontology_poc_generator import dashboards
    if not dashboards.has_schema(conn):   # no board was ever made: nothing to open, and a read never makes the tables
        return False
    try:
        dashboards._found(conn, user, asset_id)
    except dashboards.DashboardRefused:
        return False
    return True


def _asset(conn, user: dict | None, payload) -> tuple[str, object]:
    kind = payload.get('kind') if isinstance(payload, dict) else None
    if kind not in KINDS:
        _refuse(f'kind 要写 {"、".join(KINDS)} 之一', f'kind must be one of {", ".join(KINDS)}')
    asset_id = payload.get('id')
    if kind == 'board' and isinstance(asset_id, str) and asset_id.isdigit():
        asset_id = int(asset_id)
    if not visible(conn, user, kind, asset_id):
        _refuse(f'没有这个{_kind_words(kind)}', f'There is no such {_kind_words(kind)}', 404)
    return kind, asset_id


def withdrawn(user: dict | None, cap: str) -> bool:
    """Whether this person's custom role took `cap` from their base role (what their base role never held is decided where it always was)."""
    return user is not None and user.get('role') != 'admin' and cap in BUILTIN.get(user.get('role'), frozenset()) and cap not in caps_of(user)


def may_change(conn, user: dict | None, kind: str, asset_id) -> bool:
    """Who sets the list: its owner and admins (the local service too); not an owner whose custom role took the kind's edit capability away."""
    if user is None or user.get('role') == 'admin':
        return True
    return user.get('id') is not None and user.get('id') == owner_id(conn, kind, asset_id) and not withdrawn(user, KIND_CAP[kind])


def list_version(conn, kind: str, asset_id) -> int:
    """What a change of the list names as the version it read: a profile's own version (its list is part of it), else the list's (0 before it has one)."""
    if kind == 'profile':
        row = _profile_row(conn, asset_id)
        return row['version'] if row else 0
    found = _stored(conn, kind, asset_id)
    return found[3] if found else 0


def _person_entry(p: int, names: dict, disabled: set) -> dict:
    if p not in names:
        return {'id': p, 'name': tr('已删除的用户', 'Deleted user'), 'gone': True}
    return {'id': p, 'name': names[p], **({'disabled': True} if p in disabled else {})}


def view(conn, user: dict | None, kind: str, asset_id) -> dict:
    names, roles = _names(conn), _role_names(conn)
    disabled = {i for (i,) in conn.execute('SELECT id FROM user WHERE disabled = 1')}
    listed = edit_list(conn, kind, asset_id)
    owner = owner_id(conn, kind, asset_id)
    verdict = may(conn, user, KIND_CAP[kind], (kind, asset_id))
    out = {'kind': kind, 'id': asset_id, 'owner': {'id': owner, 'name': names[owner]} if owner in names else None, 'listed': listed is not None,
           'people': [_person_entry(p, names, disabled) for p in (listed or {}).get('people', [])],   # a disabled or deleted person too, marked: the owner takes them off
           'roles': [{'id': r, 'name': roles[r]} if r in roles else {'id': r, 'name': tr('已删除的角色', 'Deleted role'), 'gone': True} for r in (listed or {}).get('roles', [])],
           'version': list_version(conn, kind, asset_id),
           'default': tr('主人和管理员', 'The owner and admins') if kind == 'board' else tr('每位建设者', 'Every builder'),
           'may_change': may_change(conn, user, kind, asset_id), 'can_edit': verdict.ok, 'ask': ask_names(conn, kind, asset_id)}
    if not verdict.ok:
        out['edit_blocked'] = {'code': verdict.code, 'text': verdict.text}
    return out


def read(conn, user: dict | None, query: dict) -> dict:
    """GET /api/workspace/editors?kind=&id=: who may edit an asset this person may open, and whether they may."""
    first = {k: (v[0] if isinstance(v, list) and v else v) for k, v in query.items()}
    conn.execute('BEGIN')   # one read: the list, the owner and the names of the same moment
    try:
        kind, asset_id = _asset(conn, user, first)
        return view(conn, user, kind, asset_id)
    finally:
        conn.execute('COMMIT')


def _people(conn, value, kept=()) -> list[int]:
    """The people of a list as written. Someone newly named must be there and active; someone the list already named (`kept`) stays, disabled or gone,
    so a list is never stuck on a person who left: the page shows them marked, to be taken off."""
    if not isinstance(value, list) or len(value) > MAX_PEOPLE or any(isinstance(p, bool) or not isinstance(p, int) for p in value):
        _refuse(f'people 要写成用户编号的列表，最多 {MAX_PEOPLE} 人', f'people must be a list of user ids, at most {MAX_PEOPLE}')
    there = {i for (i,) in conn.execute('SELECT id FROM user WHERE disabled = 0')}
    if any(p not in there and p not in kept for p in value):
        _refuse('名单里有不在的用户', 'The list names a user who is not there')
    return sorted(set(value))


def _roles(conn, value, kept=()) -> list[str]:
    """The roles of a list as written. A role newly named must exist; one the list already named (`kept`) stays even when it is gone (a role deleted before
    deleting was refused while a list named it), so a save that keeps it is not refused."""
    if not isinstance(value, list) or any(not isinstance(r, str) for r in value):
        _refuse('roles 要写成角色的列表（builder、viewer 或 role:编号）', 'roles must be a list of roles (builder, viewer or role:<id>)')
    there = {f'role:{i}' for (i,) in conn.execute('SELECT id FROM role_def')} | {r for r in kept if isinstance(r, str) and ROLE_KEY.fullmatch(r)}
    if any(r not in ('viewer', 'builder', 'admin') and r not in there for r in value):
        _refuse('名单里有不存在的角色', 'The list names a role that does not exist')
    return [r for r in ('viewer', 'builder', 'admin') if r in value] + sorted({r for r in value if r in there}, key=lambda r: int(r[5:]))


def check_roles(conn, value, kept=()) -> list[str]:
    """A list of roles as a use list may name them (agent_profiles.access, a board's named audience): built-in names and role:<id> of roles that exist, or
    that the list already named (`kept`)."""
    return _roles(conn, value, kept)


def _warnings(conn, people: list[int]) -> list[str]:
    out = []
    for p, name, role in conn.execute('SELECT id, display_name, role FROM user ORDER BY id'):
        if p in people and role == 'viewer':
            out.append(tr(f'{name} 是查看者：在名单上也改不了什么。', f'{name} is a viewer: being on this list lets them edit nothing.'))
    return out


def _named(conn, listed: dict | None) -> dict | None:
    if listed is None:
        return None
    names, roles = _names(conn), _role_names(conn)
    return {'people': [names.get(p, str(p)) for p in listed['people']], 'roles': [roles.get(r, r) for r in listed['roles']]}


def set_editors(conn, user: dict | None, payload: dict, who: str | None) -> dict:
    """POST /api/workspace/editors {kind, id, people, roles} (both null: back to today's rule) by the owner or an admin; {kind, id, owner} by an admin, handing
    the asset to another person. `version`: the list's as read (list_version), 409 when it changed since; a profile's list is an edit of the profile, at the
    profile's version: it waits for another person to confirm it. Only names newly put on the list are checked (_people, _roles). Logged."""
    from ontology_poc_generator.workspace_store import log_line
    if user is not None and user.get('token_id') is not None:
        _refuse('要由本人登录页面来改', 'This is done by a person signed in to the page', 403, 'token')
    if not isinstance(payload, dict):
        _refuse('请求要是一个 JSON 对象', 'The request must be a JSON object')
    conn.execute('BEGIN IMMEDIATE')
    try:
        kind, asset_id = _asset(conn, user, payload)
        element = element_of(kind, asset_id)
        if 'owner' in payload:
            _hand_over(conn, user, kind, asset_id, payload.get('owner'), who, element)
        else:
            if withdrawn(user, KIND_CAP[kind]):
                raise RightsRefused(role_text(user, KIND_CAP[kind]), 403, 'role')
            if not may_change(conn, user, kind, asset_id):
                _refuse('只有主人和管理员能改谁可以编辑', 'Only the owner and admins change who may edit', 403)
            version = payload.get('version')
            if isinstance(version, bool) or not isinstance(version, int):
                _refuse('要写你看到的版本（version）', 'Give the version you read (version)')
            if kind != 'profile' and version != list_version(conn, kind, asset_id):   # a profile's own version is checked by its edit (agent_profiles.update)
                _refuse('谁可以编辑在你看过之后被改了，请刷新后再改。', 'Who can edit it was changed after you looked. Refresh and change it again.', 409)
            before = edit_list(conn, kind, asset_id)
            clear = payload.get('people') is None and payload.get('roles') is None
            new = None if clear else {'people': _people(conn, payload.get('people', []), (before or {}).get('people', ())),
                                      'roles': _roles(conn, payload.get('roles', []), (before or {}).get('roles', ()))}
            if new != before:
                if kind == 'profile':
                    _profile_editors(conn, user, asset_id, payload.get('version'), new, who)
                else:
                    _store(conn, kind, asset_id, new, who)
                log_line(conn, who or tr('未署名', 'unsigned'), element, 'editors_changed', before=_named(conn, before), after=_named(conn, new))
        out = view(conn, user, kind, asset_id)
        out['warnings'] = _warnings(conn, (edit_list(conn, kind, asset_id) or {}).get('people', []))
        conn.execute('COMMIT')
    except BaseException:
        conn.execute('ROLLBACK')
        raise
    return out


def _store(conn, kind: str, asset_id, listed: dict | None, who: str | None, owner: int | None = None) -> None:
    found = _stored(conn, kind, asset_id)
    keep_owner = owner if owner is not None else (found[0] if found and found[0] is not None else owner_id(conn, kind, asset_id))   # taken once, when a list is first set
    if found is None:
        conn.execute('INSERT INTO asset_editors(kind, asset_id, owner_id, people_json, roles_json, version, updated_by, updated_at) VALUES (?, ?, ?, ?, ?, 1, ?, ?)',
                      (kind, str(asset_id), keep_owner, None if listed is None else json.dumps(listed['people']), None if listed is None else json.dumps(listed['roles']), who, _now()))
    else:
        conn.execute('UPDATE asset_editors SET owner_id = ?, people_json = ?, roles_json = ?, version = version + 1, updated_by = ?, updated_at = ? WHERE kind = ? AND asset_id = ?',
                     (keep_owner, None if listed is None else json.dumps(listed['people']), None if listed is None else json.dumps(listed['roles']), who, _now(), kind, str(asset_id)))


def _profile_editors(conn, user: dict | None, asset_id, version, listed: dict | None, who: str | None) -> None:
    from ontology_poc_generator import agent_profiles
    agent_profiles.update(conn, user, {'id': asset_id, 'version': version, 'editors': listed}, who)


def _hand_over(conn, user: dict | None, kind: str, asset_id, new_owner, who: str | None, element: str) -> None:
    from ontology_poc_generator.workspace_store import log_line
    if user is not None and user.get('role') != 'admin':
        _refuse('只有管理员能把它交给别人', 'Only an admin hands it to another person', 403)
    if kind == 'profile':
        _refuse('智能体配置的主人是最早提出它的人，不能转交', "An agent profile's owner is whoever first put it forward; it is not handed over")
    row = conn.execute("SELECT display_name, role FROM user WHERE id = ? AND disabled = 0", (new_owner,)).fetchone() \
        if isinstance(new_owner, int) and not isinstance(new_owner, bool) else None
    if row is None or row[1] == 'viewer':
        _refuse('新主人要是在用的建设者或管理员', 'The new owner must be an active builder or admin')
    names = _names(conn)
    before = owner_id(conn, kind, asset_id)
    if before == new_owner:
        return
    if kind == 'board':
        conn.execute('UPDATE dashboard SET owner_id = ?, owner = ?, version = version + 1 WHERE id = ?', (new_owner, row[0], asset_id))
    else:
        _store(conn, kind, asset_id, edit_list(conn, kind, asset_id), who, owner=new_owner)
    log_line(conn, who or tr('未署名', 'unsigned'), element, 'owner_changed', after={'from': names.get(before), 'to': row[0]})


# --- custom roles --------------------------------------------------------------------------------------------------------------------------------------

def _role_row(conn, role_id) -> dict | None:
    if isinstance(role_id, bool) or not isinstance(role_id, int):
        return None
    row = conn.execute('SELECT id, name, base, caps_json, version FROM role_def WHERE id = ?', (role_id,)).fetchone()
    return {'id': row[0], 'name': row[1], 'base': row[2], 'caps': json.loads(row[3]), 'version': row[4]} if row else None


def _holders(conn, role_id: int) -> list[str]:
    return [u for (u,) in conn.execute('SELECT username FROM user WHERE custom_role_id = ? ORDER BY id', (role_id,))]


def list_roles(conn) -> dict:
    """GET /api/users/roles: the custom roles, each with how many people hold it, and the capabilities each base may give."""
    conn.execute('BEGIN')
    try:
        roles = [{'id': i, 'name': n, 'base': b, 'caps': [c for c in CAPS if c in json.loads(caps)], 'version': v,
                  'holders': conn.execute('SELECT COUNT(*) FROM user WHERE custom_role_id = ?', (i,)).fetchone()[0]}
                 for i, n, b, caps, v in conn.execute('SELECT id, name, base, caps_json, version FROM role_def ORDER BY id').fetchall()]
    finally:
        conn.execute('COMMIT')
    return {'roles': roles, 'caps': {b: [c for c in CAPS if c in BUILTIN[b]] for b in BASES}}


def _name(conn, value, role_id: int | None) -> str:
    name = value.strip() if isinstance(value, str) else ''
    if not name or len(name) > MAX_NAME or not name.isprintable():
        _refuse(f'角色名要写 1 到 {MAX_NAME} 个字，不能换行', f'A role name must be 1 to {MAX_NAME} characters, on one line')
    from ontology_poc_generator.accounts import ROLE_LABEL, fold
    from ontology_poc_generator.name_text import refusal, refused_in_name, stored_form, twin
    own = conn.execute('SELECT name FROM role_def WHERE id = ?', (role_id,)).fetchone() if role_id is not None else None
    if own is not None and own[0] == name:   # a name the role already has, sent back unchanged, is not asked again: not filtered, not compared with its twins
        return name
    if (code := refused_in_name(name)):
        said = refusal(tr('角色名', 'The role name'), code)
        _refuse(said, said)
    name = stored_form(name)
    others = [n for (n,) in conn.execute('SELECT name FROM role_def WHERE id IS NOT ?', (role_id,))]
    built_in = [*('viewer', 'builder', 'admin'), *(x for pair in dict.values(ROLE_LABEL) for x in pair)]
    taken = {fold(n) for n in others}
    taken |= {fold(r) for r in built_in}   # never a built-in role's name, in either language
    if fold(name) in taken or twin(name, [*others, *built_in]) is not None:
        _refuse(f'已经有叫“{name}”的角色', f'There is already a role named "{name}"', 409)
    return name


def _caps(base, value) -> list[str]:
    if base not in BASES:
        _refuse('自定义角色只能从查看者或建设者收窄，没有自定义的管理员', 'A custom role narrows Viewer or Builder only; there is no custom admin role')
    if not isinstance(value, list) or any(not isinstance(c, str) for c in value):
        _refuse('caps 要写成能力的列表', 'caps must be a list of capabilities')
    outside = sorted({c for c in value if c not in BUILTIN[base]})
    if outside:
        _refuse(f'{"、".join(outside)} 不在它的基础角色里：自定义角色只能收窄，不能多给',
                f'{", ".join(outside)} is not in its base role: a custom role only narrows, it never adds')
    return [c for c in CAPS if c in value]


def define_role(conn, actor: dict, payload: dict) -> dict:
    """POST /api/users/roles {name, base, caps}: a new custom role, by an admin."""
    from ontology_poc_generator.accounts import _log
    if not isinstance(payload, dict):
        _refuse('请求要是一个 JSON 对象', 'The request must be a JSON object')
    if conn.execute('SELECT COUNT(*) FROM role_def').fetchone()[0] >= MAX_ROLES:
        _refuse(f'一个工作区最多 {MAX_ROLES} 个自定义角色', f'A workspace holds at most {MAX_ROLES} custom roles', 409)
    base = payload.get('base')
    caps = _caps(base, payload.get('caps'))
    name = _name(conn, payload.get('name'), None)
    now = _now()
    made = conn.execute('INSERT INTO role_def(name, base, caps_json, version, created_by, created_at, updated_at) VALUES (?, ?, ?, 1, ?, ?, ?)',
                        (name, base, json.dumps(caps), actor['username'], now, now)).lastrowid
    _log(conn, actor['username'], f'role:{made}', 'role_defined', {'name': name, 'base': base, 'caps': caps})
    return _role_row(conn, made)


def _current(conn, payload) -> dict:
    if not isinstance(payload, dict):
        _refuse('请求要是一个 JSON 对象', 'The request must be a JSON object')
    row = _role_row(conn, payload.get('id'))
    if row is None:
        _refuse('没有这个角色', 'There is no such role', 404)
    if payload.get('version') != row['version']:
        _refuse('这个角色在你看过之后被改了，请刷新后再改', 'This role was changed after you looked at it. Refresh and try again', 409)
    return row


def change_role(conn, actor: dict, payload: dict) -> dict:
    """POST /api/users/roles/update {id, version, name?, base?, caps?}. Its base is not changed while anyone holds it: make a new role instead."""
    from ontology_poc_generator.accounts import _log
    row = _current(conn, payload)
    holders = _holders(conn, row['id'])
    base = payload.get('base', row['base'])
    if base != row['base'] and holders:
        _refuse(f'还有 {len(holders)} 人用着这个角色，不能改它的基础角色：另建一个角色', f'{len(holders)} {"person holds" if len(holders) == 1 else "people hold"} this role, so its base cannot change: make a new role instead', 409)
    caps = _caps(base, payload.get('caps', row['caps'] if base == row['base'] else []))
    name = _name(conn, payload.get('name', row['name']), row['id'])
    if (name, base, caps) == (row['name'], row['base'], row['caps']):
        return row
    conn.execute('UPDATE role_def SET name = ?, base = ?, caps_json = ?, version = version + 1, updated_at = ? WHERE id = ?', (name, base, json.dumps(caps), _now(), row['id']))
    detail = {'caps': {'from': row['caps'], 'to': caps}, 'holders': holders}
    if name != row['name']:
        detail['name'] = {'from': row['name'], 'to': name}
    if base != row['base']:
        detail['base'] = {'from': row['base'], 'to': base}
    _log(conn, actor['username'], f'role:{row["id"]}', 'role_changed', detail)
    return _role_row(conn, row['id'])


def where_named(conn, key: str) -> list[str]:
    """Every list that names the role `key` (role:<id>), in words: an edit list (asset_editors, a profile's), a board's named audience, a profile's use list."""
    out = []
    boards = {i: n for i, n in conn.execute('SELECT id, name FROM dashboard')} if _board_table(conn) else {}
    for kind, asset_id, roles_json in conn.execute('SELECT kind, asset_id, roles_json FROM asset_editors WHERE roles_json IS NOT NULL ORDER BY kind, asset_id'):
        try:
            named = key in json.loads(roles_json)
        except ValueError:
            named = False
        if named:
            shown = boards.get(int(asset_id), asset_id) if kind == 'board' and asset_id.isdigit() else asset_id
            out.append(tr(f'谁可以编辑{_kind_words(kind)} {shown}', f'who can edit the {_kind_words(kind)} {shown}'))
    if boards:
        for name, visible_json in conn.execute("SELECT name, visible_to_json FROM dashboard WHERE scope = 'named' ORDER BY id"):
            if key in json.loads(visible_json or '[]'):
                out.append(tr(f'谁可以看看板 {name}', f'who can see the board {name}'))
    from ontology_poc_generator.object_types import PROFILE_PREFIX
    for element_id, content_json in conn.execute('SELECT element_id, content_json FROM element_state WHERE substr(element_id, 1, ?) = ? AND content_json IS NOT NULL '
                                                 'ORDER BY element_id', (len(PROFILE_PREFIX), PROFILE_PREFIX)):
        content = json.loads(content_json)
        english = element_id[len(PROFILE_PREFIX):]
        if key in ((content.get('editors') or {}).get('roles') or []):
            out.append(tr(f'谁可以编辑智能体配置 {english}', f'who can edit the agent profile {english}'))
        if key in ((content.get('access') or {}).get('roles') or []):
            out.append(tr(f'谁可以用智能体配置 {english}', f'who can use the agent profile {english}'))
    return out


def delete_role(conn, actor: dict, payload: dict) -> dict:
    """POST /api/users/roles/delete {id, version}: refused while anyone holds it, saying how many, and while any list names it, saying which (where_named)."""
    from ontology_poc_generator.accounts import _log
    row = _current(conn, payload)
    holders = _holders(conn, row['id'])
    if holders:
        _refuse(f'还有 {len(holders)} 人用着这个角色，先给他们换个角色再删', f'{len(holders)} {"person holds" if len(holders) == 1 else "people hold"} this role: give them another before deleting it', 409)
    named = where_named(conn, f'role:{row["id"]}')
    if named:
        said = tr('；', '; ').join(named)
        _refuse(f'还有名单用着这个角色：{said}。先把它从这些名单上拿掉。', f'Lists still name this role: {said}. Take it off them first.', 409)
    conn.execute('DELETE FROM role_def WHERE id = ?', (row['id'],))
    _log(conn, actor['username'], f'role:{row["id"]}', 'role_deleted', {'name': row['name'], 'base': row['base'], 'caps': row['caps']})
    return {'deleted': row['id']}


def assign(conn, actor: dict, user_id, role_id) -> dict:
    """/api/users/update {id, custom_role: <id> or null}. Holding a custom role sets the person's role to its base (an admin given one is demoted, which the last
    admin and one's own account refuse, as any demotion: accounts.set_role); null takes it away and keeps the base role."""
    from ontology_poc_generator import accounts
    target = accounts._target(conn, user_id)
    before = (target.get('custom_role') or {}).get('name')
    if role_id is None:
        if target.get('custom_role') is None:
            return target
        conn.execute('UPDATE user SET custom_role_id = NULL WHERE id = ?', (target['id'],))
        accounts._log(conn, actor['username'], f'user:{target["id"]}', 'custom_role_assigned', {'from': before, 'to': None})
        return accounts.get_user(conn, target['id'])
    role = _role_row(conn, role_id)
    if role is None:
        _refuse('没有这个角色', 'There is no such role', 404)
    if target['role'] != role['base']:
        target = accounts.set_role(conn, actor, target['id'], role['base'])
    if (target.get('custom_role') or {}).get('id') == role['id']:
        return target
    conn.execute('UPDATE user SET custom_role_id = ? WHERE id = ?', (role['id'], target['id']))
    accounts._log(conn, actor['username'], f'user:{target["id"]}', 'custom_role_assigned', {'from': before, 'to': role['name']})
    return accounts.get_user(conn, target['id'])
