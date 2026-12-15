"""The routes of the use layer, as plain functions of (connection, person, path, payload): the explorer, dashboards, low-code pages (app_pages), what an outside agent reads, the numbers the team
checked, the watches on confirmed numbers (watches.py), and what a change does to the boards before and after it is confirmed (change_preview, workspace_receipt: they read; the preview writes only on a copy). The service's
handler opens the connection, takes the write lock for the ones that write, and turns the refusals into answers. Who may call what is access.py's table."""
from __future__ import annotations

from ontology_poc_generator.lang import tr, unknown_endpoint
import re
from urllib.parse import unquote

from ontology_poc_generator import agent_access, app_pages, ask_schedules, change_preview, checked_numbers, dashboards, explorer, owl_export, report_templates, watches, workspace_receipt
from ontology_poc_generator.object_types import TypeRefused

PREFIXES = ('/api/workspace/explore', '/api/workspace/dashboards', '/api/workspace/agent', '/api/workspace/impact', '/api/workspace/receipt', '/api/workspace/checked',
            '/api/workspace/watches', '/api/workspace/pages', '/api/workspace/ask-schedules', '/api/workspace/report-templates')
WRITES = ('/api/workspace/dashboards', '/api/workspace/dashboards/update', '/api/workspace/dashboards/delete', '/api/workspace/checked',   # the POSTs that change what is stored
          '/api/workspace/watches', '/api/workspace/watches/update', '/api/workspace/watches/delete', '/api/workspace/watches/run', '/api/workspace/watches/subscribe',
          '/api/workspace/pages', '/api/workspace/pages/update', '/api/workspace/pages/delete', '/api/workspace/pages/submit',
          '/api/workspace/ask-schedules', '/api/workspace/ask-schedules/update', '/api/workspace/ask-schedules/delete', '/api/workspace/ask-schedules/pause', '/api/workspace/ask-schedules/resume',
          '/api/workspace/ask-schedules/subscribe',
          '/api/workspace/report-templates', '/api/workspace/report-templates/update', '/api/workspace/report-templates/delete')   # submit: an action record, under the lock actions take
SKILL_FILE = ('application/zip', 'ontopoc-definitions.zip')
LIVE_SKILL_FILE = ('application/zip', f'{agent_access.LIVE_SKILL_NAME}.zip')


def owns(path: str) -> bool:
    route = path.split('?')[0]
    return any(route == p or route.startswith(p + '/') for p in PREFIXES)


def writes(path: str) -> bool:
    return path.split('?')[0] in WRITES


def _whole(text: str, what: str) -> int:
    if not re.fullmatch(r'[0-9]{1,9}', text):
        raise TypeRefused(tr(f'{what}要写成数字', f'{what} must be a number'), 404)
    return int(text)


def get(conn, user: dict | None, path: str, query: dict[str, list[str]]):
    """The answer of a GET: a dict, or (content type, file name, bytes) for a download."""
    parts = [unquote(p) for p in path.split('?')[0].split('/') if p][2:]   # after /api/workspace
    first = lambda name: (query.get(name) or [None])[0]
    if parts[0] == 'explore':
        if len(parts) == 2:
            return explorer.explore_meta(conn, user, parts[1])
        if len(parts) == 4 and parts[2] == 'object':
            return explorer.explore_object(conn, user, parts[1], _whole(parts[3], tr('对象的行号', 'The object row number')))
    elif parts[0] == 'dashboards':
        if len(parts) == 1:
            return {'dashboards': dashboards.list_dashboards(conn, user), 'people': dashboards.people(conn, user), 'sign_in_note': dashboards.sign_in_note()}
        if len(parts) == 2:
            return dashboards.dashboard_detail(conn, user, _whole(parts[1], tr('看板的编号', 'The board id')))
        if len(parts) == 3 and parts[2] == 'sources':   # what each tile reads, for the person who may edit the board (a board made from the chat opens with it)
            return dashboards.board_sources(conn, user, _whole(parts[1], tr('看板的编号', 'The board id')))
    elif parts[0] == 'pages':
        if len(parts) == 1:
            return app_pages.list_pages(conn, user)
        if len(parts) == 2 and parts[1] == 'parts':
            return app_pages.parts(conn, user)
        if len(parts) == 2:
            return app_pages.page_data(conn, user, _whole(parts[1], tr('页面的编号', 'The page id')))
    elif parts[0] == 'receipt' and len(parts) == 1:
        if 'element' in query:   # the receipt of a change copies the workspace: a POST, which a read-only token cannot make
            raise TypeRefused(tr('变更回执要用 POST /api/workspace/receipt，elements 写在请求体里', 'Ask for the receipt of a change with POST /api/workspace/receipt, with elements in the request body'), 405)
        return workspace_receipt.summary(conn, user)
    elif parts[0] == 'agent':
        if len(parts) == 1:
            return agent_access.agent_info(conn, user)
        if parts[1] == 'definitions':
            return agent_access.definitions(conn, user)
        if parts[1] == 'unconfirmed':
            return agent_access.unconfirmed(conn, user)
        if parts[1] == 'standing' and len(parts) == 2:
            return agent_access.standing_sheet(conn, user) if first('format') == 'csv' else agent_access.standing(conn, user, first('id'))
        if parts[1] == 'schema' and len(parts) == 2:
            return owl_export.download(conn, user, first('file'))
        if parts[1] == 'derived':
            raise TypeRefused(tr('读派生属性要用 POST /api/workspace/agent/derived，type、name、key 写在请求体里', 'Read a derived property with POST /api/workspace/agent/derived, with type, name and key in the request body'), 405)
        if parts[1] == 'skill' and first('mode') == 'live':   # pins only, checked before every use (agent_access.live_check)
            return (*LIVE_SKILL_FILE, agent_access.live_zip(conn, user))
        if parts[1] == 'skill':   # the snapshot, as before (any other mode too)
            return (*SKILL_FILE, agent_access.skill_zip(conn, user))
    elif parts[0] == 'watches':
        if len(parts) == 1:
            return watches.listing(conn, user)
        if len(parts) == 2:
            return watches.detail(conn, user, _whole(parts[1], tr('提醒的编号', 'The watch id')))
    elif parts[0] == 'ask-schedules':
        if len(parts) == 1:
            return ask_schedules.listing(conn, user)
        if len(parts) == 2:
            return ask_schedules.detail(conn, user, _whole(parts[1], tr('定时问题的编号', 'The scheduled question id')))
    elif parts[0] == 'report-templates':
        if len(parts) == 1:
            return report_templates.listing(conn, user)
        if len(parts) == 2:
            return report_templates.detail(conn, user, _whole(parts[1], tr('报告模板的编号', 'The report template id')))
    elif parts[0] == 'checked' and len(parts) == 3 and parts[1] == 'question':
        return checked_numbers.question_check(conn, user, _whole(parts[2], tr('问题的编号', 'The question id')))
    raise TypeRefused(unknown_endpoint(), 404)


def post(conn, user: dict | None, path: str, payload: dict):
    route = path.split('?')[0]
    if route == '/api/workspace/explore/table':
        return explorer.explore_table(conn, user, payload.get('query'), payload.get('page') or 1)
    if route == '/api/workspace/explore/chart':
        return explorer.explore_chart(conn, user, payload.get('query'), payload.get('chart'))
    if route == '/api/workspace/dashboards':
        return dashboards.create_dashboard(conn, user, payload)
    if route == '/api/workspace/dashboards/update':
        return dashboards.update_dashboard(conn, user, payload)
    if route == '/api/workspace/dashboards/delete':
        return dashboards.delete_dashboard(conn, user, payload)
    if route == '/api/workspace/dashboards/data':
        return dashboards.dashboard_data(conn, user, payload.get('id'), payload.get('bar'), payload.get('params'))
    if route == '/api/workspace/dashboards/preview':
        return dashboards.preview(conn, user, payload)
    if route == '/api/workspace/pages':
        return app_pages.create_page(conn, user, payload)
    if route == '/api/workspace/pages/update':
        return app_pages.update_page(conn, user, payload)
    if route == '/api/workspace/pages/delete':
        return app_pages.delete_page(conn, user, payload)
    if route == '/api/workspace/pages/submit':   # signed by the person at the page: their display name, as every action submit is (a name in the request is ignored)
        return app_pages.press(conn, user, (user or {}).get('display_name'), payload)
    if route == '/api/workspace/impact':
        return change_preview.impact(conn, user, payload)
    if route == '/api/workspace/receipt':
        elements = payload.get('elements')
        if not isinstance(elements, list) or not all(isinstance(e, str) for e in elements):
            raise TypeRefused(tr('elements 要是定义编号的列表', 'elements must be a list of definition ids'))
        return workspace_receipt.change_receipt(conn, user, elements)
    if route == '/api/workspace/checked':
        return checked_numbers.record(conn, user, payload)
    if route == '/api/workspace/watches':
        return watches.create(conn, user, payload)
    if route == '/api/workspace/watches/update':
        return watches.update(conn, user, payload)
    if route == '/api/workspace/watches/delete':
        return watches.delete(conn, user, payload)
    if route == '/api/workspace/watches/run':
        return watches.run_now(conn, user, payload)
    if route == '/api/workspace/watches/subscribe':
        return watches.subscribe(conn, user, payload)
    if route == '/api/workspace/ask-schedules':
        return ask_schedules.create(conn, user, payload)
    if route == '/api/workspace/ask-schedules/update':
        return ask_schedules.update(conn, user, payload)
    if route == '/api/workspace/ask-schedules/delete':
        return ask_schedules.delete(conn, user, payload)
    if route == '/api/workspace/ask-schedules/pause':
        return ask_schedules.pause(conn, user, payload)
    if route == '/api/workspace/ask-schedules/resume':
        return ask_schedules.pause(conn, user, payload, resume=True)
    if route == '/api/workspace/ask-schedules/subscribe':
        return ask_schedules.subscribe(conn, user, payload)
    if route == '/api/workspace/report-templates':
        return report_templates.create(conn, user, payload)
    if route == '/api/workspace/report-templates/update':
        return report_templates.update(conn, user, payload)
    if route == '/api/workspace/report-templates/delete':
        return report_templates.delete(conn, user, payload)
    if route == '/api/workspace/agent/derived':
        return agent_access.read_derived(conn, user, payload.get('type'), payload.get('name'), payload.get('key'), payload.get('page') or 1)
    if route == agent_access.LIVE_PATH:
        return agent_access.live_check(conn, user, payload.get('pins'))
    raise TypeRefused(unknown_endpoint(), 404)
