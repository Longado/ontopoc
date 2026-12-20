"""What this server is set up for, as the person asking may know it (GET /api/workspace/readiness): for each optional capability, available or not, a reason code
and the kind of step an admin takes. An admin also reads the name of the setting to change; nobody reads a host list, a secret or a path.

Each answer is the very check the route that would refuse makes, in the module that owns it, so the page never offers what the service refuses and never hides
what it would take (tests/test_readiness.py calls both, set up and not):

    model             model_gateway.model_missing(gateway)                       every route that asks the model: 503 (no_key)
    rest_hosts        source_rest.hosts_missing(ONTOPOC_REST_HOSTS)              saving a REST source: not_set_up
    postgresql, mysql, sqlserver   source_connect.driver_missing(kind)          saving a database source: the package to install
    python_step       pipeline_python.gate_state(conn, user)                     a preview or run of a Python step: 409
    writeback_hosts   source_rest.hosts_missing(ONTOPOC_WRITEBACK_HOSTS)         saving an action's write-back: not_set_up
    mcp_hosts         source_rest.hosts_missing(ONTOPOC_MCP_HOSTS)               registering an outside MCP server: not_set_up
    email             notice_email.ready(conn)                                   an e-mail notice: skipped, no_mail_server

What it reads of the workspace (the Python switch, the mail server) is read in one read transaction; nothing is written.

An admin also reads `query_engine`: the SQLite version and whether it orders inside an aggregate (query_sql.ORDERED; before 3.44 the answers take another
form of the same SQL), how many answers were worked out in SQLite and how many went back to the Python engine and why, since the service started
(query_sql.status), and the bound on answers worked out at once with what is running and waiting now (heavy_work).

`limits`: how much one upload or pull may bring in (import_limits.said): the values for anyone signed in, so the page says the upload limit before a file is
sent; an admin also reads each one's default and setting."""
from __future__ import annotations

from ontology_poc_generator import heavy_work, import_limits, model_ledger, notice_email, outside_mcp, pipeline_python, query_sql, source_connect, source_rest, writeback
from ontology_poc_generator.model_gateway import model_missing
from ontology_poc_generator.needed_questions import _one_moment

CAPABILITIES = ('model', 'rest_hosts', 'postgresql', 'mysql', 'sqlserver', 'python_step', 'writeback_hosts', 'mcp_hosts', 'email')
SOURCES_EXTRA = 'ontopoc[sources]'
REASONS = ('no_model_key', 'no_hosts', 'no_driver', 'nobody', 'token', 'demo', 'no_wasmtime', 'no_runtime', 'self_test', 'switched_off', 'unavailable',
           'no_mail_server')   # every reason code an answer can carry; the page has words for each (readinessModel.js READINESS_REASONS, checked by tests)
PYTHON_STEP = {   # the gate's reason code -> (the admin's step, the setting it names); None: no step an admin of this server takes
    'no_wasmtime': ('install', 'requirements/python-step.txt'),
    'no_runtime': ('install_runtime', 'python -m ontology_poc_generator.pipeline_python install'),
    'self_test': ('check_sandbox', 'python -m ontology_poc_generator.pipeline_python check'),
    'switched_off': ('switch_on', pipeline_python.SETTING),
}


def _state(reason: str | None, action: str | None = None, setting: str | None = None) -> dict:
    return {'available': reason is None, 'reason': reason, 'action': None if reason is None else action, 'setting': setting}


def _python(conn, user: dict | None) -> dict:
    found = pipeline_python.gate_state(conn, user)
    if found['enabled']:
        return _state(None)
    action, setting = PYTHON_STEP.get(found['code'], (None, None))
    return _state(found['code'] or 'unavailable', action, setting)


def _model(conn, gateway) -> dict:
    """No key, else switched off by an admin (the setting model_off, read from the file), else ready."""
    missing = model_missing(gateway)
    if missing is not None:
        return _state(missing, 'set_env', 'DEEPSEEK_API_KEY, OPENROUTER_API_KEY')
    switched = conn.execute('SELECT value FROM setting WHERE key = ?', (model_ledger.OFF_SETTING,)).fetchone()
    return _state('switched_off', 'switch_on', model_ledger.OFF_SETTING) if switched and switched[0] == '1' else _state(None)


def report(conn, user: dict | None, gateway) -> dict:
    """{'capabilities': {name: {available, reason, action[, setting]}}, 'admin'}: `setting` (an environment variable, a package, a command or a settings key) only
    for an admin."""
    admin = bool(user) and user.get('role') == 'admin'
    with _one_moment(conn):
        python = _python(conn, user)
        email = _state(None if notice_email.ready(conn) else 'no_mail_server', 'set_up_email', 'smtp')
    found = {
        'model': _model(conn, gateway),
        'rest_hosts': _state(source_rest.hosts_missing(source_rest.ALLOW_ENV), 'set_env', source_rest.ALLOW_ENV),
        **{kind: _state(source_connect.driver_missing(kind), 'install', SOURCES_EXTRA) for kind in source_connect.KINDS},
        'python_step': python,
        'writeback_hosts': _state(source_rest.hosts_missing(writeback.ALLOW_ENV), 'set_env', writeback.ALLOW_ENV),
        'mcp_hosts': _state(source_rest.hosts_missing(outside_mcp.ALLOW_ENV), 'set_env', outside_mcp.ALLOW_ENV),
        'email': email,
    }
    return {'capabilities': {name: (found[name] if admin else {k: v for k, v in found[name].items() if k != 'setting'}) for name in CAPABILITIES}, 'admin': admin,
            'limits': import_limits.said(admin),
            **({'query_engine': {**query_sql.status(), 'heavy_work': heavy_work.gate().said()}} if admin else {})}
