"""OntoPoc's features as standard MCP tools, over stdio.

Each tool calls the local modelling service (ontology_server, the one the page calls), so there is one set of checks,
counts and records whichever way a person or an agent comes in. The protocol part is the few JSON-RPC methods a tool
server needs — initialize, ping, tools/list, tools/call — written out here rather than adding a dependency.

Run: PYTHONPATH=src python -m ontology_poc_generator.mcp_server   (ONTOPOC_URL defaults to http://127.0.0.1:8767;
ONTOPOC_TOKEN is a personal token from the account page: the service then signs what this server does with the token owner's name;
the server offers the six read tools unless ONTOPOC_TOOLSET=all, and with a token only what the token's scope allows)
"""
from __future__ import annotations

import base64
import json
import os
import re
from pathlib import Path
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from ontology_poc_generator import __version__, lang, model_text
from ontology_poc_generator.ontology_card import SAYS
from ontology_poc_generator.ontology_confirm import without_wrong

PROTOCOL_VERSIONS = ('2025-06-18', '2025-03-26', '2024-11-05')
KEPT = ('question', 'query', 'note', 'snapshot', 'answer', 'status', 'path', 'reason')   # what an acceptance question carries
UNMET = ('query_limit', 'ontology_gap')
CARDINALITY = {'one_to_one': '一对一', 'one_to_many': '一对多', 'many_to_one': '多对一', 'many_to_many': '多对多'}
OLD_SERVICE = '本机建模服务是旧版本，还没有“要确认的事”这一项；更新代码并重启服务后再看。'
NO_SUCH_ROUTE = 'Unknown ontology endpoint'   # what an older service's router says for a path it does not have (a newer one also sends code no_such_route, in either language)
EXPORT_MANIFEST = '.ontopoc-export.json'   # in the export folder: the names each kind of export last wrote there
INSTRUCTIONS = """本机 OntoPoc：上传业务表或文档建本体，让人判断它对不对、能不能拿去用。
模型只提议，代码核验，判断只归人。
调用顺序
1. health 看服务和模型凭据；list_runs 看已有的运行，没有就 build_ontology 上传文件新建。
2. run_overview，先看 open_items：那是要带给人的事，逐条讲给人听，别自己替他定。
3. 再按需看细节：list_objects、list_relations、data_check、list_questions、object_rows 等。
花钱的工具
- build_ontology、ask_question、draft_form、find_name_variants 会调模型，慢且花钱；其余工具都是本机代码在算，不花钱。
- build_ontology 要等模型跑完，常常半分钟到几分钟，先跟人说一声。
- 导出（export_forms、export_ttl、export_mermaid、export_pipeline_spec）写成文件，只返回路径；export_pipeline_spec 的编排需求单交给搭管道的人，只描述要做什么，不执行加工。
每种答案怎么办
- answered：先看 evidence.filters。有 not_in_question 的条件，是模型自己加的、题目里没提：
  告诉人模型加了什么、筛掉多少（before、after 是筛前筛后的个数）；人要去掉就用 drop_filter 去掉重算（不调模型）；
  人定之前不要 fix_question。
- open_items 里 model_filter 项带 requeried: true：已经去掉条件重算过，验收题里存的还是旧答案；
  要问人的是“要不要用新答案替换验收题”（同意了用 fix_question），不要再 drop_filter。
- answered 且 evidence.merged：告诉人哪几个对象被算成了一个。
- no_data 且 evidence.found_elsewhere：这个值在别的对象里，建议人换那个对象再问。
- query_limit、ontology_gap：看 reason_from_model。为 true 是模型的判断，换个说法最多再问一次；否则是代码查出来的原因，照 reason 告诉人。人要的话用 fix_question 记成必答题。
- needs_derived：把公式和试算给人看，人同意后才 confirm_derived。
- refused_by_card：是口径卡上的规则拒答，照 reason 告诉人，别换问法绕过。
- evidence.card 里有 incomplete：对象在数据里只有一部分，转告人；lines 是答案按哪几条口径算的。
- open_items 里除 model_filter、unjudged、card_blank 外的事都能记客户的答复（answered_items 是已记下的）：
  问人客户怎么答的，人说了再用 save_card 记；card_blank 用 get_card 看哪几格没说清。
  unlinked 答“数据没导全”，服务会把另一端对象在卡上自动记成“只有一部分”，改答复时撤回，不用另发那一格。
判断只归人
- confirm_ontology、fix_question、set_rules、confirm_derived、save_form、save_card、confirm_proposed_view 只在人明确说了之后调用，不替人编判断。
- confirm_proposed_view 确认的是另一个人提出的视图，要带上 list_proposed_views 里那条的 version；提出的人自己确认会被拒绝（403），定义在你看过之后被改了会被拒绝（409）。
- save_card 只记人说的客户答复：by、basis 都来自人，不替客户填格、不替他答。
- 拿不准的事写成问题交给人，不要当成结论。request_action（团队工作区）只把行为请求交进待批准队列，人在页面上批准才写入，令牌和它的主人都不能批准；被拒绝就把 code 和 reason 原样转告人，不要绕过；状态用 action_request_status 看。"""
READ_INSTRUCTIONS = """本机 OntoPoc 的只读入口：团队已经确认的业务定义，和用它们回答问题。你以令牌主人的身份看，只看得到他看得到的。
1. describe_definitions 看定义（对象、代码含义、关系、视图、派生属性）和拒答规则。没写在里面的东西没有定义，不要猜。定义多时用 types 只取要用的类型。
2. 要一个数：先用 ontopoc_query 写本体查询（像 SQL），代码直接算，不调用模型。写错了错误里会说能写什么，照着改。
3. 只有写不出查询时（问题里的说法对不上任何定义）才用 ask 问一句话：它调用模型，慢、花钱，每问一次都记进问答历史。回答里的 query_text 可以拿去 ontopoc_query 改条件再跑。
4. 被拒绝（status 不是 answered）就把 reason 原样转告人，不要换写法、换问法绕过，也不要自己编一个答案。
   ask 的回答带 reason_from_model: true 时，reason 是模型自己的说法、代码没有核对过，转告时说明这是模型的判断（refusal 里带 reason_from_model: true 时，refusal.reason 也是这样）；带 quotes_model: true 时，reason（和 refusal.said、refusal.action）是代码的句子，
   里面引的行为名、列名、主键或值是模型写的，不一定是人问的那个，转告时说明这一点；两个都没有时 reason 是代码查出来的原因。
5. list_unconfirmed 看现在不是已确认的定义：不要用它们回答。read_derived_property 读一个已确认的派生属性的值；没确认就不给值。definition_standing 看某条定义现在是不是已确认、谁确认的、在哪个数据版本上。
6. 用实时技能包（ontopoc-definitions-live）时，每次回答前先用 use_live_skill 把包里 pins.json 的内容传进去核对；被拒绝就把原因转告人，不要回答。
除了 ask，这些工具只是读，可以重试，结果不变（除非数据或定义变了）。"""


class ToolError(Exception):
    """What a tool reports back to the client as its error text; status is the service's HTTP status when it refused."""

    def __init__(self, text: str, status: int | None = None, code: str | None = None, body: dict | None = None):
        super().__init__(text)
        self.status, self.code, self.body = status, code, body


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None   # a redirect would carry the token to wherever it points


class LocalService:
    def __init__(self, base: str, poll_seconds: float = 2.0, token: str | None = None):
        self.base, self.poll_seconds, self.token = base.rstrip('/'), poll_seconds, token
        where = urlsplit(self.base)
        if token and where.scheme != 'https' and where.hostname not in ('127.0.0.1', 'localhost', '::1'):
            raise ValueError(f'{self.base} 不是本机，也不是 https：令牌不能走明文')
        self._open = build_opener(ProxyHandler({}), _NoRedirect).open   # a system proxy must not carry calls to this machine

    def request(self, path: str, payload: dict | None = None):
        data = None if payload is None else json.dumps(payload).encode()
        headers = {'Content-Type': 'application/json'} if data else {}
        if self.token:
            headers['Authorization'] = f'Bearer {self.token}'   # the service signs what this server does with its owner's name
        req = Request(self.base + path, data=data, headers=headers)
        try:
            with self._open(req, timeout=600) as response:
                return json.load(response)
        except HTTPError as exc:
            try:
                body = json.load(exc)
            except ValueError:
                body = None
            if isinstance(body, dict):
                raise ToolError(body.get('error') or f'服务返回 {exc.code}', exc.code, body.get('code'), body) from None
            else:
                raise ToolError(f'服务返回 {exc.code}', exc.code) from None
        except URLError as exc:
            raise ToolError(f'连不上本机建模服务 {self.base}（{exc.reason}）。先启动 ontology_server。') from None

    def run(self, saved_as: str) -> dict:
        return self.request(f'/api/ontology/runs/{quote(_text(saved_as, "saved_as"))}')


def _text(value, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ToolError(f'缺少参数 {name}')
    return value.strip()


def _upload(files, purpose, previous=None, mode=None) -> dict:
    if not isinstance(files, list) or not files:
        raise ToolError('files 要写一个或几个本机文件路径')
    parts = []
    for f in files:
        path = Path(_text(f, 'files')).expanduser()
        if not path.is_file():
            raise ToolError(f'找不到文件 {path}')
        parts.append({'filename': path.name, 'content_base64': base64.b64encode(path.read_bytes()).decode()})
    extra = {'purpose': purpose.strip()} if isinstance(purpose, str) and purpose.strip() else {}
    if previous is not None:
        extra['previous'] = _text(previous, 'previous')
    if mode is not None:
        extra['mode'] = _text(mode, 'mode')
    return {**parts[0], **extra} if len(parts) == 1 else {'files': parts, **extra}


def _overview(run: dict) -> dict:
    ontology, ev = run['ontology'], run['evaluation']
    fit = ev.get('data_fit') or ev.get('document_fit') or {}
    asks = [*(ev.get('questions') or {}).get('items', []), *(i for r in ev.get('asked', []) for i in r.get('items', []))]
    latest = {i['question']: i for i in asks if i.get('question')}   # each question once, at its latest ask: a rerun without a condition is the same question
    items = [*latest.values(), *(i for i in asks if not i.get('question'))]
    return {'saved_as': run.get('saved_as'), 'file': run['file']['name'], 'kind': run['file'].get('kind'), 'purpose': run.get('purpose'),
            'status': ontology['status'], 'objects': len(ontology['object_types']), 'relations': len(ontology['relations']),
            'checks_passed': f"{sum(c['passed'] for c in fit.get('checks', []))} / {len(fit.get('checks', []))}",
            'questions_answered': f"{sum(i.get('status') == 'answered' for i in items)} / {len(items)}",
            'stability': ev.get('stability') and {'runs': ev['stability']['runs'], 'types': ev['stability']['types']},
            'confirmed': bool(run.get('confirmation')), 'acceptance': bool(ev.get('acceptance'))}


def _route(s, path: str):
    """What the service answers for a path, or None when it predates the route (404 from its router)."""
    try:
        return s.request(path)
    except ToolError as exc:
        if exc.status != 404 or (exc.code != lang.NO_SUCH_ROUTE and str(exc) != NO_SUCH_ROUTE):   # any other 404 is about the run, not the route
            raise
        return None


def _with_open_items(s, overview: dict) -> dict:
    """The overview and, from the service's own lists, what has to be settled with the client, what the client has
    already answered, and how many cells of the data-meaning card are still blank. A service that predates a route gives
    null for it; without the open-items route there is also a note saying why. A document has no rows, so no card and
    nothing to settle: it is not asked, since an older service answers a document's card or list with a 400 or 404,
    which would fail the whole overview."""
    if overview['kind'] == 'document':
        return {**overview, 'card': {'cells': 0, 'blank': 0}, 'open_items': [], 'answered_items': []}
    base = f"/api/ontology/runs/{quote(overview['saved_as'])}"
    listed = _route(s, base + '/open-items')
    card = _route(s, base + '/card')
    shown = {**overview, 'card': None if card is None else {'cells': card['cells'], 'blank': card['blank']}}
    if listed is None:
        return {**shown, 'open_items': None, 'answered_items': None, 'note': OLD_SERVICE}
    return {**shown, 'open_items': listed['items'], 'answered_items': listed.get('answered', [])}   # the first shape of the list has no answered


def _question(item: dict) -> dict:
    return {**{k: item.get(k) for k in ('question', 'status', 'answer', 'path', 'reason', 'query')},
            **{k: item[k] for k in ('derive', 'evidence', 'edited', 'reason_from_model', 'refused_by_card') if k in item}}


def _added_conditions(item: dict) -> list[dict]:
    """The conditions the model put on the query that the question never names and that took objects out."""
    return [f for f in (item.get('evidence') or {}).get('filters') or [] if f.get('not_in_question') and f['after'] < f['before']]


def _cardinality(labels: dict, r: dict, card: dict) -> dict:
    """The page's reading: most_from is how many "to" objects one "from" object has, most_to how many "from" objects one
    "to" object has, so many "from" objects on one "to" object is 多对一."""
    most_from, most_to = card.get('most_from'), card.get('most_to')
    if most_from is None or most_to is None:
        return {'cardinality': None, 'reads': None}
    if not most_from and not most_to:
        return {'cardinality': None, 'reads': '没有连上'}
    kind = 'many_to_many' if most_from > 1 and most_to > 1 else 'many_to_one' if most_to > 1 else 'one_to_many' if most_from > 1 else 'one_to_one'
    a, b = labels[r['from']], labels[r['to']]
    side = lambda x, y, n: f'一个{x}最多对应 {n} 个{y}' if n > 1 else f'一个{x}只对应一个{y}'
    first, second = (side(b, a, most_to), side(a, b, most_from)) if kind == 'many_to_one' else (side(a, b, most_from), side(b, a, most_to))
    return {'cardinality': kind, 'reads': f'{CARDINALITY[kind]}：{first}，{second}'}


def _plain(name) -> bool:
    """A file name and nothing more: no folder part, not empty, not . or .."""
    return isinstance(name, str) and name not in ('', '.', '..') and Path(name).name == name and '\\' not in name


def _manifest(out: Path) -> dict:
    try:
        listed = json.loads((out / EXPORT_MANIFEST).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}
    return listed if isinstance(listed, dict) else {}


def _export(s, a, kind: str, query: str = '') -> dict:
    """Write an export the service hands over as {'files': {name: text}} into a folder, and return where it went: a
    Turtle export of a real run is millions of characters. The names come from the service (for a form, from the run's
    own keys), so every one is checked before anything is written. A manifest in the folder lists what this kind of
    export wrote, and the next one clears what it listed and no longer has; nothing else in the folder is touched."""
    saved_as, chosen = _text(a.get('saved_as'), 'saved_as'), a.get('out_dir')
    out = Path(_text(chosen, 'out_dir')) if chosen is not None else None
    if out is not None and not out.is_absolute():
        raise ToolError('out_dir 要写绝对路径')
    files = s.request(f'/api/ontology/runs/{quote(saved_as)}/export/{kind}?format=json{query}')['files']
    bad = [name for name in files if not _plain(name)]
    if bad:
        raise ToolError(f'导出的文件名不是单纯的文件名（不能带文件夹、不能是空的或 . ..），整次导出没有写任何文件：{"、".join(map(repr, bad))}')
    out = out or Path('~/Downloads/OntoPoc').expanduser() / saved_as.removesuffix('.json') / kind
    out.mkdir(parents=True, exist_ok=True)
    before = _manifest(out)
    last = before.get(kind) if isinstance(before.get(kind), list) else []
    written = []
    for name, text in files.items():
        data = text.encode('utf-8')
        (out / name).write_bytes(data)
        written.append({'name': name, 'path': str(out / name), 'bytes': len(data)})
    removed = sorted(name for name in last if _plain(name) and name not in files and (out / name).is_file())
    for name in removed:
        (out / name).unlink()
    (out / EXPORT_MANIFEST).write_text(json.dumps({**before, kind: list(files)}, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
    return {'dir': str(out), 'files': written, 'total_bytes': sum(w['bytes'] for w in written), 'removed': removed}


# ---- the tools: one per feature ----

def health(s, a):
    return s.request('/api/ontology/health')


def list_runs(s, a):
    runs = s.request('/api/ontology/runs')['runs']
    return {'runs': runs[: a.get('limit') or 20], 'total': len(runs)}


def preview_upload(s, a):
    return s.request('/api/ontology/preview', _upload(a.get('files'), a.get('purpose')))


def build_ontology(s, a):
    job = s.request('/api/ontology/jobs', _upload(a.get('files'), a.get('purpose'), a.get('previous'), a.get('mode')))['job_id']
    while True:   # the job always ends as done, failed or interrupted; a dead service raises in request()
        state = s.request(f'/api/ontology/jobs/{job}')
        if state['state'] == 'done':
            return _with_open_items(s, _overview(state['result']))
        if state['state'] != 'running':
            raise ToolError(state.get('error') or '建模失败')
        time.sleep(s.poll_seconds)


def run_overview(s, a):
    return _with_open_items(s, _overview(s.run(a.get('saved_as'))))


def _kept(run: dict, a: dict) -> tuple[dict, dict]:
    """The ontology an agent reads: what the person judged wrong is out, as on the page and in the exports, unless the
    caller asks for everything."""
    decisions = (run.get('confirmation') or {}).get('decisions') or {}
    return (run['ontology'] if a.get('include_wrong') else without_wrong(run['ontology'], decisions)), decisions


def list_objects(s, a):
    run = s.run(a.get('saved_as'))
    ontology, decisions = _kept(run, a)
    last = ((run['evaluation'].get('reference') or {}).get('suggested') or {})   # how the person judged this file last time
    counts = (run['ontology'].get('verification') or {}).get('metrics', {}).get('instances', {})
    verdicts = decisions.get('types', {})
    shown = {t['key'] for t in ontology['object_types']}
    return {'objects': [{'key': t['key'], 'label': t.get('label') or t['key'], 'definition': t.get('definition') or t.get('rationale'),
                         'sources': sorted({p['source'] for p in t['populated_from']}),
                         'identity': sorted({f for p in t['populated_from'] for f in p['identity'].values()}),
                         'count': counts.get(t['key']), 'relations': sum(t['key'] in (r['from'], r['to']) for r in ontology['relations']),
                         'verdict': verdicts.get(t['key'], {}).get('verdict'),
                         'last_time': last.get('types', {}).get(t['key'], {}).get('verdict')} for t in ontology['object_types']],
            'left_out': [{'key': t['key'], 'label': t.get('label') or t['key'], 'verdict': 'wrong'}
                         for t in run['ontology']['object_types'] if t['key'] not in shown]}


def object_fields(s, a):
    run, key = s.run(a.get('saved_as')), _text(a.get('type'), 'type')
    form = next((t for t in (run['evaluation'].get('handover') or {}).get('types', []) if t['type'] == key), None)
    if form:
        return form
    t = next((t for t in run['ontology']['object_types'] if t['key'] == key), None)
    if t is None:
        raise ToolError(f'这份本体里没有对象 {key}')
    return {'type': key, 'attributes': [x.get('path') for x in t['attributes']], 'note': '这次运行没有逐列的类型和长度'}


def object_rows(s, a):
    key = quote(_text(a.get('type'), 'type'))
    query = 'all=1' if a.get('all') else f"page={int(a.get('page') or 1)}"
    return s.request(f"/api/ontology/runs/{quote(_text(a.get('saved_as'), 'saved_as'))}/objects/{key}?{query}")


def list_relations(s, a):
    run = s.run(a.get('saved_as'))
    ontology, decisions = _kept(run, a)
    last = ((run['evaluation'].get('reference') or {}).get('suggested') or {})
    verdicts = decisions.get('relations', {})
    cards = {c['key']: c for c in (run['evaluation'].get('handover') or {}).get('relations', [])}
    shown = {r['key'] for r in ontology['relations']}
    labels = {t['key']: t.get('label') or t['key'] for t in run['ontology']['object_types']}
    return {'relations': [{**{k: r.get(k) for k in ('key', 'from', 'to', 'label', 'meaning', 'source')},
                           **{k: r[k] for k in ('from_identity', 'to_identity') if k in r},
                           **{k: cards.get(r['key'], {}).get(k) for k in ('most_from', 'most_to')},
                           **_cardinality(labels, r, cards.get(r['key'], {})),
                           'verdict': verdicts.get(r['key'], {}).get('verdict'),
                           'last_time': last.get('relations', {}).get(r['key'], {}).get('verdict')} for r in ontology['relations']],
            'left_out': [{'key': r['key'], 'from': r['from'], 'to': r['to'], 'reason': '判错了' if verdicts.get(r['key'], {}).get('verdict') == 'wrong' else '一端的对象判错了'}
                         for r in run['ontology']['relations'] if r['key'] not in shown]}


def suggest_relations(s, a):
    return s.request(f"/api/ontology/runs/{quote(_text(a.get('saved_as'), 'saved_as'))}/suggestions")


def find_instances(s, a):
    key = quote(_text(a.get('type'), 'type'))
    found = s.request(f"/api/ontology/runs/{quote(_text(a.get('saved_as'), 'saved_as'))}/instances/{key}?q={quote(str(a.get('query') or ''))}")
    return {**found, 'items': [{**i, 'name': i.get('name') or i['label']} for i in found['items']]}   # no name field: the identifying value


def instance_neighbourhood(s, a):
    return s.request(f"/api/ontology/runs/{quote(_text(a.get('saved_as'), 'saved_as'))}/graph?node={quote(_text(a.get('node'), 'node'))}")


def list_rules(s, a):
    return s.request(f"/api/ontology/runs/{quote(_text(a.get('saved_as'), 'saved_as'))}/rules")


def set_rules(s, a):
    adopted, declined = a.get('adopted'), a.get('declined') or []
    if not isinstance(adopted, list) or not isinstance(declined, list):
        raise ToolError('adopted、declined 要写规则 id 的列表')
    run = s.request('/api/ontology/rules', {'saved_as': _text(a.get('saved_as'), 'saved_as'), 'adopted': adopted, 'declined': declined})
    return run['evaluation']['rules']


def draft_form(s, a):
    return s.request('/api/ontology/form/draft', {'saved_as': _text(a.get('saved_as'), 'saved_as')})['evaluation']['form']


def save_form(s, a):
    return s.request('/api/ontology/form', {'saved_as': _text(a.get('saved_as'), 'saved_as'), 'form': a.get('form')})['evaluation']['form']


def export_forms(s, a):
    return _export(s, a, 'forms')


def export_mermaid(s, a):
    years = a.get('years')
    return _export(s, a, 'mermaid', f"&years={quote(_text(years, 'years'))}" if years is not None else '')


def export_ttl(s, a):
    return _export(s, a, 'ttl')


def export_pipeline_spec(s, a):
    return _export(s, a, 'pipeline')


def data_layout(s, a):
    ev = s.run(a.get('saved_as'))['evaluation']
    fit = ev.get('data_fit') or {}
    return {'tables': (ev.get('handover') or {}).get('sources'), 'source_groups': fit.get('source_groups'), 'bridges': fit.get('bridges', [])}


def data_check(s, a):
    ev = s.run(a.get('saved_as'))['evaluation']
    fit = ev.get('data_fit') or ev.get('document_fit')
    if not fit:
        raise ToolError('本体没有通过核验，没有体检结果')
    findings = {k: v for k, v in fit.items() if isinstance(v, list) and k not in ('checks', 'source_groups', 'relations', 'orphans')}
    return {'checks': fit['checks'], 'findings': {k: {'count': len(v), 'first': v[:3]} for k, v in findings.items() if v},
            'relations': fit.get('relations'), 'orphans': [o for o in fit.get('orphans', []) if o.get('count')]}


def ask_question(s, a):
    question = a.get('question')
    payload = {'saved_as': _text(a.get('saved_as'), 'saved_as'), **({'question': _text(question, 'question')} if question else {})}
    ev = s.request('/api/ontology/ask', payload)['evaluation']
    got = ev['asked'][-1] if question else ev['questions']
    if got.get('error'):
        raise ToolError(got['error'])
    return {'items': [_question(i) for i in got['items']], 'model': got.get('model'), 'prompt_version': got.get('prompt_version')}


def list_questions(s, a):
    ev = s.run(a.get('saved_as'))['evaluation']
    return {'model_round': [_question(i) for i in (ev.get('questions') or {}).get('items', [])],
            'asked': [_question(i) for r in ev.get('asked', []) for i in r.get('items', [])],
            'acceptance': ev.get('acceptance')}


def confirm_derived(s, a):
    derive = a.get('derive')
    if not isinstance(derive, dict):
        raise ToolError('derive 要写 {type, label, terms}：用 ask_question 或 list_questions 里那道题的 derive')
    run = s.request('/api/ontology/derived', {'saved_as': _text(a.get('saved_as'), 'saved_as'), 'derive': derive})
    return {'derived': run['evaluation'].get('derived', []), 'asked': run['evaluation'].get('asked', [])}


def fix_question(s, a):
    run, question = s.run(a.get('saved_as')), _text(a.get('question'), 'question')
    ev = run['evaluation']
    candidates = [i for r in reversed(ev.get('asked', [])) for i in reversed(r.get('items', []))] + (ev.get('questions') or {}).get('items', [])
    item = next((i for i in candidates if i.get('question') == question), None)
    if item is None:
        raise ToolError('这份运行里没有问过这道题：先用 ask_question 问它')
    if item.get('status') != 'answered' and item.get('status') not in UNMET:
        raise ToolError('只有答出来的题，或问过但现在还答不了的题，才能固定为验收问题')
    note, added = str(a.get('note') or '').strip(), _added_conditions(item)
    if added and not note:
        said = '、'.join(f"“{f['field']} = {f['equals']}”（筛掉 {f['before'] - f['after']:,} 个）" for f in added)
        raise ToolError(f'这道题的答案里模型自己加了条件{said}。先问人：不该加就用 drop_filter 去掉重算；该加就在 note 里写明口径再固定。')
    kept = [{k: i.get(k) for k in KEPT} for i in (ev.get('acceptance') or {}).get('items', []) if i.get('question') != question]
    new = {**{k: item.get(k) for k in KEPT}, 'note': note}
    result = s.request('/api/ontology/acceptance', {'saved_as': run['saved_as'], 'items': kept + [new], 'replace_question': question})
    return {'acceptance': result['evaluation']['acceptance']}


def drop_filter(s, a):
    if a.get('equals') is None:
        raise ToolError('缺少参数 equals')
    drop = {'field': _text(a.get('field'), 'field'), 'equals': a['equals']}
    run = s.request('/api/ontology/requery', {'saved_as': _text(a.get('saved_as'), 'saved_as'), 'question': _text(a.get('question'), 'question'), 'drop': drop})
    return {'item': _question(run['evaluation']['asked'][-1]['items'][0])}


def confirm_ontology(s, a):
    payload = {'saved_as': _text(a.get('saved_as'), 'saved_as'), 'decisions': a.get('decisions')}
    if a.get('confirmed_by'):
        payload['confirmed_by'] = a['confirmed_by']
    run = s.request('/api/ontology/confirm', payload)
    return {'confirmation': run['confirmation'], 'reference': run['evaluation']['reference']}


def compare_reference(s, a):
    payload = {'saved_as': _text(a.get('saved_as'), 'saved_as'), 'reference': a.get('reference'), 'reference_name': a.get('reference_name') or '参考本体'}
    return s.request('/api/ontology/compare', payload)['evaluation']['reference']


def get_card(s, a):
    return s.request(f"/api/ontology/runs/{quote(_text(a.get('saved_as'), 'saved_as'))}/card")


def save_card(s, a):
    payload = {'saved_as': _text(a.get('saved_as'), 'saved_as'), 'by': _text(a.get('by'), 'by'), **{k: a[k] for k in ('cells', 'items') if a.get(k) is not None}}
    return s.request('/api/ontology/card', payload)


def list_proposed_views(s, a):
    waiting = s.request(f"/api/ontology/runs/{quote(_text(a.get('saved_as'), 'saved_as'))}/open-items").get('proposed_views')
    return {'proposed_views': waiting or []}


def confirm_proposed_view(s, a):
    version = a.get('version')
    if not isinstance(version, int) or isinstance(version, bool):
        raise ToolError('version 要写成整数：用 list_proposed_views 里这条的 version')
    reply = s.request('/api/ontology/views', {'saved_as': _text(a.get('saved_as'), 'saved_as'), 'confirm': _text(a.get('name'), 'name'), 'version': version})
    return {'message': reply['message'], 'proposed_views': reply.get('proposed_views', [])}


def find_name_variants(s, a):
    return s.request('/api/ontology/variants', {'saved_as': _text(a.get('saved_as'), 'saved_as')})['evaluation']['variants']


AGENT_GROUPS = 50   # groups an agent is given in one answer; the count of all of them is kept, with how to narrow the query


def _property(p: dict) -> dict:
    """A property as an agent needs it: its column and type, its name only when that differs from the column, its other names when it has some, `code` only when it
    is a code column."""
    return {'column': p['column'], **({'name': p['name']} if p.get('name') != p['column'] else {}), **({'other_names': p['other_names']} if p.get('other_names') else {}),
            'type': p['type'], **({'code': True} if p.get('code') else {})}


def describe_definitions(s, a):
    d = s.request('/api/workspace/agent/definitions')
    d['types'] = [{**{k: v for k, v in t.items() if not (k == 'description' and not v)}, 'properties': [_property(p) for p in t['properties']]} for t in d['types']]
    wanted = a.get('types')
    if wanted is None:
        return d
    if isinstance(wanted, str):
        wanted = [wanted]
    if not isinstance(wanted, list) or not wanted or not all(isinstance(w, str) for w in wanted):   # [] is not "all": that is leaving types out
        raise ToolError('types 要写成类型的英文名、名字或另称的列表，例如 ["order", "客户"]；要全部就不写 types')
    named = {**{n: t['id'] for t in d['types'] for n in t.get('other_names', [])}, **{t['name']: t['id'] for t in d['types']}, **{t['id']: t['id'] for t in d['types']}}   # a type by its English name, its name or an other name
    unknown = [w for w in wanted if w not in named]
    if unknown:
        raise ToolError(f'没有已确认的类型「{"、".join(unknown)}」。有的类型：' + '、'.join(f'{t["name"]}（{t["id"]}）' for t in d['types']))
    keep = {named[w] for w in wanted}
    return {'types': [t for t in d['types'] if t['id'] in keep], 'relations': [r for r in d['relations'] if r['from'] in keep or r['to'] in keep],
            'views': [v for v in d['views'] if v['type'] in keep], 'derived': [x for x in d['derived'] if x['type'] in keep], 'rules': d['rules']}


def _lean(body: dict, keys: tuple, narrow: str = 'ORDER BY 那个数 DESC LIMIT n') -> dict:
    """An answer as an agent is given it: each definition once and short (no confirmation time; its state only when it is not confirmed; a derived property's
    formula kept, as it is part of what the number stands on), and at most AGENT_GROUPS groups, with the count of all of them and how to narrow the query."""
    out = {k: body[k] for k in keys if k in body}
    if isinstance(out.get('definitions'), list):
        out['definitions'] = [{k: d[k] for k in ('id', 'kind', 'name', 'state', 'version', 'confirmed_by', 'self_confirmed', 'confirmed_line', 'says') if k in d and not (k == 'state' and d[k] == 'confirmed')}
                              if isinstance(d, dict) else d for d in out['definitions']]
    if isinstance(out.get('beside'), dict):   # the other readings beside the number: every row or a view, its name, who confirmed it and its own number (no id, no version)
        out['beside'] = {'views': [{k: v[k] for k in ('all_rows', 'name', 'confirmed_by', 'self_confirmed', 'confirmed_line', 'answer', 'no_data') if k in v} for v in out['beside'].get('views', []) if isinstance(v, dict)],
                         **({'more': out['beside']['more']} if out['beside'].get('more') else {})}
    answer = out.get('answer')
    if isinstance(answer, dict) and isinstance(answer.get('groups'), list) and len(answer['groups']) > AGENT_GROUPS:
        out['answer'] = {**answer, 'groups': answer['groups'][:AGENT_GROUPS],
                         'groups_cut': f'只给了前 {AGENT_GROUPS} 组，一共 {answer.get("total_groups", len(answer["groups"]))} 组：{narrow}'}
    return out


def ask(s, a):
    sent = {'question': _text(a.get('question'), 'question')}
    if a.get('profile') is not None:   # through a confirmed agent profile; its outside tools' text comes back labelled (outside, outside_text, confirmed)
        sent['profile'] = _text(a.get('profile'), 'profile')
    if a.get('thread') is not None:   # a team thread (ask_threads): "new" to start one, or the id of one this token started
        sent['thread'] = a['thread']
    body = s.request('/api/workspace/ask', sent)
    out = _lean(body, ('id', 'question', 'status', 'answer', 'beside', 'path', 'reason', 'reason_from_model', 'quotes_model', 'refusal', 'query_text', 'definitions', 'datasets', 'limited_by_rule', 'today', 'documents', 'draft',
                       'profile', 'confirmed', 'outside_text', 'outside', 'thread'),
                '把 query_text 加上 ORDER BY 那个数 DESC LIMIT n 或 WHERE，用 ontopoc_query 再跑（不调用模型）')
    where = re.split(r'\bWHERE\b', str(body.get('query_text') or ''), maxsplit=1, flags=re.I)[1:]
    where = re.sub(r'^\s*AND\s+', '', re.sub(r'(?:\s+AND\s+)?\b\w+\s+IN\s+VIEW\s+(`[^`]*`|\S+)', '', where[0], flags=re.I), flags=re.I).strip() if where else ''   # o IN VIEW name is a confirmed view
    if body.get('status') in ('answered', 'no_data') and where:   # the number is the model's reading, not a confirmed view: say so, not "valid orders"
        coded = any(isinstance(d, dict) and d.get('kind') == 'meaning' and str(d.get('name')) in where for d in body.get('definitions') or [])   # as the page's caliber line tells them apart
        out['filter_note'] = (f'query_text 里 WHERE 的筛选是模型{"按已确认的代码含义" if coded else ""}写的，不是已确认的视图；只有 o IN VIEW 写的、definitions 里 kind 为 view 的才是已确认的视图。'
                              '转述这个数时请说明它按的是这个筛选。')
    return out


THREAD_TURN = ('n', 'question', 'asked_by', 'asked_at', 'profile', 'shown', 'kept_for', 'hidden', 'waiting', 'status', 'answer', 'reason', 'reason_from_model', 'quotes_model', 'refusal',
               'query_text', 'definitions', 'datasets', 'limited_by_rule', 'today', 'rows_not_kept', 'stale', 'changed')


def list_threads(s, a):
    return s.request('/api/workspace/ask/threads')


def read_thread(s, a):
    given = a.get('id')
    if isinstance(given, bool) or not isinstance(given, int) or given < 1:
        raise ToolError('缺少参数 id：对话的编号，来自 list_threads')
    body = s.request(f'/api/workspace/ask/threads/{given}')
    return {**{k: body[k] for k in ('id', 'question', 'started_by', 'started_at', 'last_at') if k in body},
            'turns': [_lean(t, THREAD_TURN) for t in body.get('turns', [])]}


def ontopoc_query(s, a):
    body = {'text': _text(a.get('text'), 'text')}
    if a.get('params') is not None:
        body['params'] = a['params']
    if a.get('page') is not None:   # a page of a list (SELECT LIST): 50 objects a page at most
        body['page'] = a['page']
    body = s.request('/api/workspace/query', body)
    return _lean(body, ('status', 'answer', 'beside', 'reason', 'refusal', 'text', 'definitions', 'datasets', 'limited_by_rule', 'today'), '要前几名就加 ORDER BY 那个数 DESC LIMIT n，要某一部分就加 WHERE')   # text, not the compiled query: it compiles to it


def list_unconfirmed(s, a):
    return s.request('/api/workspace/agent/unconfirmed')


def definition_standing(s, a):
    if a.get('id') is None:
        return s.request('/api/workspace/agent/standing')
    return s.request('/api/workspace/agent/standing?id=' + quote(_text(a.get('id'), 'id'), safe=''))


def use_live_skill(s, a):
    pins = a.get('pins')
    if not isinstance(pins, dict):
        raise ToolError('缺少参数 pins：把实时技能包里 pins.json 的全部内容原样传进来')
    return s.request('/api/workspace/agent/skill/live', {'pins': pins})


def read_derived_property(s, a):
    body = {'type': _text(a.get('type'), 'type'), 'name': _text(a.get('name'), 'name')}   # in the body, not the address: the key of the object is data
    if a.get('key') is not None:
        body['key'] = a['key']
    if a.get('page') is not None:
        body['page'] = int(a['page'])
    return s.request('/api/workspace/agent/derived', body)


def list_functions(s, a):
    return s.request('/api/workspace/functions')


def call_function(s, a):
    body = {'function': _text(a.get('function'), 'function')}
    if a.get('profile') is not None:
        body['profile'] = _text(a.get('profile'), 'profile')
    try:
        return s.request('/api/workspace/functions/call', body)
    except ToolError as exc:   # a refusal says its reason code (no_grant, unconfirmed, not_published, sandbox): an answer, not a crash
        if not isinstance(exc.body, dict) or not exc.body.get('code'):
            raise
        return {'status': 'refused', 'code': exc.body['code'], 'reason': str(exc)}


AGENT_REQUESTS = '/api/workspace/agent-requests'


def request_action(s, a):
    body = {'action': _text(a.get('action'), 'action')}
    for k in ('key', 'params', 'reason', 'idempotency_key', 'profile'):
        if a.get(k) is not None:
            body[k] = a[k]
    try:
        return s.request(AGENT_REQUESTS, body)
    except ToolError as exc:   # a refusal is an answer with its reason code, kept in the log like the request itself
        if not isinstance(exc.body, dict) or not exc.code or exc.code == lang.NO_SUCH_ROUTE:
            raise
        return {'state': 'refused', 'code': exc.code, 'reason': str(exc), 'request': exc.body.get('request')}


def action_request_status(s, a):
    if a.get('id') is None:
        return s.request(AGENT_REQUESTS)
    given = a['id']
    if isinstance(given, bool) or not isinstance(given, int) or given < 1:
        raise ToolError('id 要写请求的编号（request_action 返回的 request）')
    return s.request(f'{AGENT_REQUESTS}/{given}')


WRONG = {'include_wrong': {'type': 'boolean', 'description': '连人判错的也给（默认不给）'}}
RUN = {'saved_as': {'type': 'string', 'description': '运行的保存名，来自 list_runs 或 build_ontology'}}
TYPE = {'type': {'type': 'string', 'description': '对象的 key，来自 list_objects'}}
OUT_DIR = {'out_dir': {'type': 'string', 'description': '导出文件写到哪个文件夹，必须是绝对路径；不写就是 ~/Downloads/OntoPoc/<运行保存名去掉 .json>/<forms|ttl|mermaid|pipeline>/'}}
EXPORTED = ('文件写到本机的一个文件夹（out_dir，默认在下载文件夹里），同名覆盖，只返回文件的路径和字节数 {dir, files: [{name, path, bytes}], total_bytes, removed}，不返回文件内容。'
            f'文件夹里会留一份清单 {EXPORT_MANIFEST}，记着这一类导出这次写了哪些文件；再导出到同一个文件夹时，上次清单里有、这次没有的文件会被删掉（removed 是删掉的文件名），'
            '清单以外的文件不碰。文件名必须是单纯的文件名，否则整次导出报错、一个文件也不写。')
STATES = ('每道题有 status：answered 答出来了；no_data 数据里没有满足条件的对象；query_limit 查询写不出来、ontology_gap 本体缺回答它要的东西'
          '（reason_from_model 为 true 时是模型的判断；否则是代码查出来的原因，照 reason 告诉人）；needs_derived 要一个派生指标，derive 里是公式和试算，人同意后才 confirm_derived。'
          'evidence 是代码给的核对依据：filters 是查询里的筛选条件（before、after 是筛前筛后的对象数，removed_measure 是筛掉的那部分的合计），'
          '其中 not_in_question 的是模型自己加的、题目没提，该不该加由人定，不加用 drop_filter 去掉重算；'
          'merged 是被算成同一个的对象组（同一个名字下有几个不同的识别值）；found_elsewhere 是 no_data 时，这个值在别的对象里能找到的地方。'
          '口径卡：refused_by_card 是被卡上的哪一格拒答的（status 是 query_limit，reason 是代码给的），照 reason 告诉人，不要换问法绕过；'
          'evidence.card 是答案用了哪张表、数据到哪天（tables）、按哪几条口径（lines），incomplete 是对象在数据里只有一部分，要转告人。')
CELL_KINDS = {'grain': '一行是什么', 'date': '日期列是什么时间', 'amount': '数值列能不能加', 'complete': '对象全不全'}   # a cell's kind is the front of its id
# what a value of each kind means, in the card's own words, so an agent can map what the client said ("这是累计数") onto a value
CELL_VALUES = ('格的 value 只能是下面的值，种类看 id 冒号前的那段，等号后是意思：'
               + '；'.join(f'{kind}（{CELL_KINDS[kind]}）：' + '、'.join(f'{value}={meaning}' for value, meaning in values.items()) for kind, values in SAYS.items())
               + '。日期范围格 range 的 value 写 {"from": "YYYY-MM-DD" 或 null, "to": "YYYY-MM-DD" 或 null}。')
FILES = {'files': {'type': 'array', 'items': {'type': 'string'}, 'description': '本机文件路径：一份或几份数据表（.csv .xlsx），或一份文档（.md .txt .docx .pdf）'},
         'purpose': {'type': 'string', 'description': '建模目的：这份本体要帮你回答什么问题'}}


def _tool(fn, description, properties=None, required=()):
    return {'name': fn.__name__, 'description': description, 'fn': fn,
            'inputSchema': {'type': 'object', 'properties': properties or {}, 'required': list(required)}}


# What the ask tool's description gains with A3, after main's whole text (described: before the drafts note, when drafts are on): asking through a profile, and its outside text
ASK_PROFILE_NOTE = ('给 profile 就通过那个已确认的团队智能体问；它配了外部 MCP 工具时，回答里的 outside 列出每次外部调用（服务器、工具、结果或原因代码），outside.calls[].text 是外部工具返回的外部文字，'
                    '团队没有核对也没有确认，转述时要说明是外部文字；outside.values 是查询里也出现在外部文字中的取值。status 是 from_outside、confirmed 为 false 时，回答只来自外部文字，不是数据算出的数，不能当成确认过的答案。')

TOOLS = [
    _tool(health, '本机建模服务是否在跑、有没有模型凭据、是否在跑旧代码。'),
    _tool(list_runs, '本机保存过的运行，新的在前。', {'limit': {'type': 'integer', 'minimum': 1, 'description': '最多给几次，默认 20'}}),
    _tool(preview_upload, '不调用模型：看这几份文件会发给模型什么（字段名、示例值、代码在全部行上数出的计数、每行都不同的列和可能的连接）。', FILES, ('files',)),
    _tool(build_ontology, '上传文件并建本体：模型提出、代码核验、数据体检、建三次比稳定性，并回答 purpose 里写的问题。给 previous 表示这是那次运行的新版本，沿用它的确认、验收问题和规则。会调用模型，等它跑完才返回；返回的概况同 run_overview，也带 open_items、answered_items、card。',
          {**FILES, 'previous': {'type': 'string', 'description': '上一版本的运行保存名（来自 list_runs）；不是新版本就不写'},
           'mode': {'type': 'string', 'enum': ['org'], 'description': '写 org 就按组织架构梳理一份文档：组织单元、岗位、人、工作环节及其关系'}}, ('files',)),
    _tool(run_overview, '一次运行的概况：对象和关系数、体检通过几项、问答能答几道、稳定性、是否确认过；'
          'open_items 是要和客户确认的事（服务算好的清单，每项有 kind、ask、facts、from_model、target），先看它，是要带给人的事。'
          'answered_items 是已记下客户答复的事，card 是口径卡的格数 {cells, blank}（blank 是还没说清的格，看细节用 get_card）。'
          '服务是旧版本、没有这个清单时 open_items、answered_items 为 null，note 里说明；card 只有在旧版服务没有这条路由时才是 null，'
          '没有数据行的运行（文档、没通过核验）给 {cells:0, blank:0}。文档运行没有要和客户确认的事，也不会去请求这份清单和口径卡：open_items、answered_items 直接给 []。', RUN, ('saved_as',)),
    _tool(list_objects, '本体里的对象：名称、说明、来自哪些表、识别字段、数据里有多少个、几条关系、人的判断。人判错的默认不给，列在 left_out 里；include_wrong=true 全给。', {**RUN, **WRONG}, ('saved_as',)),
    _tool(object_fields, '一个对象的属性：每个字段的类型、长度、空值和来源表（交接到数据平台时要填的列）。', {**RUN, **TYPE}, ('saved_as', 'type')),
    _tool(object_rows, '一个对象在数据里的每一个实例，一页 20 个；all=true 一次给全部。',
          {**RUN, **TYPE, 'page': {'type': 'integer', 'minimum': 1, 'description': '第几页，从 1 起'}, 'all': {'type': 'boolean', 'description': 'true 一次给全部，不分页'}}, ('saved_as', 'type')),
    _tool(list_relations, '本体里的关系：两端、含义、来源表、基数、人的判断。cardinality 是 one_to_one / one_to_many / many_to_one / many_to_many，方向是 from 到 to；'
          'reads 用两端对象的名字把它读成一句中文，most_from 是一个 from 对象最多对应几个 to，most_to 是一个 to 对象最多对应几个 from。'
          '判错的、或一端对象判错的默认不给，列在 left_out 里；include_wrong=true 全给。', {**RUN, **WRONG}, ('saved_as',)),
    _tool(suggest_relations, '代码在数据里看到、本体里没有的关系，只作建议：同一行上的两个对象没连起来；某列写的是别的对象的名称（且指向的不是本行已连着的那个）；或某列按名字和取值指向别的对象的编号。', RUN, ('saved_as',)),
    _tool(find_instances, '按名称或编号找数据里的某个对象（实例图谱的起点），给出节点 id；对象类型没有名称字段时 name 就是识别值。',
          {**RUN, **TYPE, 'query': {'type': 'string', 'description': '名称或编号里含有的字，不分大小写；不写就列前 20 个'}}, ('saved_as', 'type')),
    _tool(instance_neighbourhood, '实例图谱：一个对象的字段，和数据里与它相连的对象；每条关系先给 20 个，其余计数。',
          {**RUN, 'node': {'type': 'string', 'description': '节点 id，来自 find_instances 或上一次的结果'}}, ('saved_as', 'node')),
    _tool(list_rules, '代码在数据里找到的规则（某字段每个对象都有值；两个日期总是先后有序）和人采纳的规则，采纳的带本次数据里的违反数和例子。', RUN, ('saved_as',)),
    _tool(set_rules, '采纳或不要规则：adopted、declined 各写完整的规则 id 列表（id 来自 list_rules）。采纳的规则以后每次重跑都会检查。',
          {**RUN, 'adopted': {'type': 'array', 'items': {'type': 'string'}, 'description': '采纳的规则 id，来自 list_rules；不采纳任何就写 []'},
           'declined': {'type': 'array', 'items': {'type': 'string'}, 'description': '不要的规则 id，来自 list_rules'}}, ('saved_as', 'adopted')),
    _tool(draft_form, '让字段释义员起草对象表单里只有人能写的列：每个对象和字段的中文名、一句话描述、展示字段。一次模型调用；人写过的不会被覆盖。', RUN, ('saved_as',)),
    _tool(save_form, '保存对象表单。form 形如 {"types": {"<对象key>": {"label": "中文名", "description": "描述", "display_field": "字段", '
          '"drafted": false, "fields": {"<字段>": {"label": "…", "description": "…", "drafted": false}}}}}；drafted=false 表示人写的。',
          {**RUN, 'form': {'type': 'object', 'description': '整份对象表单，形状见上面；人写过的内容要原样带上'}}, ('saved_as', 'form')),
    _tool(export_forms, '按对象表单导出：每个对象一张 CSV（主键、展示、中文名称、英文名称、描述、类型、长度、属性类型）和一份说明。导入契约还没实测，说明里写着导入前要测。' + EXPORTED,
          {**RUN, **OUT_DIR}, ('saved_as',)),
    _tool(export_mermaid, '组织架构模式的运行导出组织图（Mermaid）：组织隶属.mmd（隶属、汇报、担任）和协作交接.mmd（协作、交接及交接内容）。'
          'years 写 2016-2022 只画这段时间的关系，没写时间的关系每段都画；判错的不画。' + EXPORTED,
          {**RUN, 'years': {'type': 'string', 'pattern': '^[0-9]{4}-[0-9]{4}$', 'description': '只画这段年份的关系，如 2016-2022；不写就每段都画'}, **OUT_DIR}, ('saved_as',)),
    _tool(export_ttl, '按 W3C 标准导出 Turtle：ontology.ttl（OWL 类、字段、关系、识别键）、data.ttl（每个对象按识别值命名，同一对象跨表跨版本同名）、'
          'shapes.ttl（采纳的规则写成 SHACL，有规则时才有）。判错的对象和关系不导出。' + EXPORTED, {**RUN, **OUT_DIR}, ('saved_as',)),
    _tool(export_pipeline_spec, '生成编排需求单，交给搭管道的人：把体检、要确认的事、口径卡、派生指标和采纳的规则里已经说了的“这份数据要怎么加工才能算对”合成一份清单——'
          '每张表要做的清洗、表之间怎么关联、按期取数、计算列、编排后的校验、还没说清的；每条写明来源（代码查出、客户答复、人确认）。写出 编排需求单.md 和 编排需求单.json。'
          '只描述要做什么，不执行加工，不调用模型，没有模型 key 也能导出。文档运行和没通过核验的运行没有需求单，服务的说明作为工具错误原样返回。' + EXPORTED,
          {**RUN, **OUT_DIR}, ('saved_as',)),
    _tool(data_layout, '上传的每张表：行数、跳过的标题行、每列类型长度空值；表没连上时，能把它们连起来的列。', RUN, ('saved_as',)),
    _tool(data_check, '数据体检：七项检查是否通过，以及每类发现的数量和前几个例子。全部由代码算。', RUN, ('saved_as',)),
    _tool(ask_question, '用数据回答一个业务问题：模型把问题写成查询，代码在数据上算答案。不给 question 就让模型出一组题。会调用模型，慢且花钱。' + STATES,
          {**RUN, 'question': {'type': 'string', 'maxLength': 300, 'description': '要问的业务问题；不写就让模型出一组题'}}, ('saved_as',)),
    _tool(list_questions, '这次运行里模型出的题（model_round）、人问过的题（asked）和固定的验收问题（acceptance），带答案和查询路径。' + STATES, RUN, ('saved_as',)),
    _tool(confirm_derived, '确认一个派生指标（例如 金额 = 单价 × 数量 ×（1 − 折扣））：服务再核一遍公式，存下后重算等它的题。'
          '只在人看过公式和试算结果、同意之后调用；derive 用那道题返回的 derive 原样传。',
          {**RUN, 'derive': {'type': 'object', 'description': '{type, label, terms}，来自那道题的 derive'}}, ('saved_as', 'derive')),
    _tool(fix_question, '把问过的一道题固定为验收问题：以后重传同一份文件，用同一个查询再算一次。只在人明确说了之后调用。'
          '这道题的答案里有模型自己加的条件（evidence.filters 里 not_in_question、且筛掉了对象）时，note 不写就报错：先问人，不该加用 drop_filter 去掉重算，该加就在 note 里写明口径。',
          {**RUN, 'question': {'type': 'string', 'description': '题目原文，来自 list_questions 或 ask_question'},
           'note': {'type': 'string', 'description': '口径说明，例如"按订单号计数"'}}, ('saved_as', 'question')),
    _tool(drop_filter, '去掉模型自己加在一道题上的一个条件，用本机代码重算，不调模型；新答案作为这道题新的一次追加到记录里并返回，想固定它再用 fix_question。'
          '用在人同意去掉模型自己加的条件之后（evidence.filters 里 not_in_question 的那些）。field、equals 两种写法都认：照 evidence.filters 里那一条写（字段不带表名），'
          '或照这道题 query.where 里那一条原样写（字段带不带表名以查询为准）。',
          {**RUN, 'question': {'type': 'string', 'description': '题目原文，来自 list_questions 或 ask_question'},
           'field': {'type': 'string', 'description': '要去掉的条件的字段：照 evidence.filters 里那一条写（不带表名），或照 query.where 里那一条原样写'},
           'equals': {'type': ['string', 'number', 'boolean'], 'description': '要去掉的条件的取值，和 evidence.filters 或 query.where 里那一条的取值一致，类型照原样'}},
          ('saved_as', 'question', 'field', 'equals')),
    _tool(confirm_ontology, '保存人对本体的逐项判断，成为这个文件的参考本体并马上对照。decisions 形如 '
          '{"types": {"<对象key>": {"verdict": "ok"|"wrong", "label": "改名（可选）"}}, "relations": {"<关系key>": {"verdict": "ok"|"wrong"}}, "added": ["漏掉的对象名"]}。',
          {**RUN, 'decisions': {'type': 'object', 'description': '人对每个对象、每条关系的判断，形状见上面；只写人说了的'},
           'confirmed_by': {'type': 'string', 'maxLength': 40, 'description': '确认人的名字（可不写）'}}, ('saved_as', 'decisions')),
    _tool(compare_reference, '拿一份人写的参考本体（JSON）和这次的本体对照：哪些对象、关系对上了，哪些多了、少了。',
          {**RUN, 'reference': {'type': 'object', 'description': '参考本体的 JSON'}, 'reference_name': {'type': 'string', 'description': '参考本体的名字，默认"参考本体"'}},
          ('saved_as', 'reference')),
    _tool(get_card, '一次运行的口径卡（数据是什么意思）：每张表一行是什么、日期列的最早最晚和空值、数值列的类型，以及已答复的格（answer：value、says、by、basis、at）和对象全不全。'
          '代码能算的已经算好，只有人能答的留空；blank 是还没说清的格数。文档运行没有卡，返回空的 tables。' + CELL_VALUES, RUN, ('saved_as',)),
    _tool(save_card, '记下客户对口径卡的答复，也可以记下“要确认的事”里能答复的事的答复。只记人说的客户答复：by（答复人）和 basis（出处）都来自人，'
          '不要自己填格，不要替客户答，不要按列名猜；只在人明确说了之后调用。校验不过整次不写，服务的说明原样返回。'
          'cells 每项 {id, value, note?, basis?}：id 来自 get_card，value 是那一格可选的值，null 表示清空。' + CELL_VALUES +
          'items 每项 {id, choice?, text?, basis?}：id 来自 run_overview 的 open_items，choice 的可选值看事的种类（unlinked：expected、incomplete；same_name、merged：distinct、same），没有 choice 时 text 必填。'
          'unlinked 答“数据没导全”（incomplete）时，服务会自动把另一端对象在卡上记成“只有一部分”，改答复时撤回，不用另发那一格。'
          'cells 和 items 至少给一样。写完返回 {card, items, answered}。',
          {**RUN, 'by': {'type': 'string', 'minLength': 1, 'maxLength': 40, 'description': '答复人，来自人，不要替人填'},
           'cells': {'type': 'array', 'description': '口径卡上要记的格，形状见工具说明；只写人说了的',
                     'items': {'type': 'object', 'properties': {'id': {'type': 'string', 'description': '格的 id，来自 get_card'},
                                                                'value': {'description': '这一格的值；null 清空'},
                                                                'note': {'type': 'string', 'maxLength': 300, 'description': '备注（可不写）'},
                                                                'basis': {'type': 'string', 'maxLength': 200, 'description': '出处，来自人（可不写）'}}, 'required': ['id', 'value']}},
           'items': {'type': 'array', 'description': '要确认的事的答复，形状见工具说明；只写人说了的',
                     'items': {'type': 'object', 'properties': {'id': {'type': 'string', 'description': '事的 id，来自 open_items'},
                                                                'choice': {'type': 'string', 'description': '可选的答复，看事的种类'},
                                                                'text': {'type': 'string', 'maxLength': 300, 'description': '客户的答复原话；没有 choice 时必填'},
                                                                'basis': {'type': 'string', 'maxLength': 200, 'description': '出处，来自人（可不写）'}}, 'required': ['id']}}},
          ('saved_as', 'by')),
    _tool(list_proposed_views, '别人提出、等另一个人确认的视图：{name, definition, proposed_by, proposed_at, version}。definition 是要确认的内容，version 是确认时要带回的版本。', RUN, ('saved_as',)),
    _tool(confirm_proposed_view, '确认别人提出的一个视图：带上你看过的那一版（version）。提出的人自己不能确认（403）；这一条在你看过之后被改了（409）要重新看一遍。'
          '只在人看过 definition、明确说了之后调用。确认人是令牌的主人。',
          {**RUN, 'name': {'type': 'string', 'description': '视图的名字，来自 list_proposed_views'},
           'version': {'type': 'integer', 'minimum': 1, 'description': '你看过的那一版，来自 list_proposed_views 里这条的 version'}}, ('saved_as', 'name', 'version')),
    _tool(find_name_variants, '找出同一类对象里可能是同一个东西的不同写法，只给建议、不合并。会调用模型。', RUN, ('saved_as',)),
    _tool(describe_definitions, '团队已经确认的业务定义：对象类型（属性、主键、代码的含义、每一行都满足的值规则 value_rules）、关系、视图（取哪些行）、派生属性（怎么算），每条带谁确认、确认于哪个数据版本；还有拒答规则 rules。'
          '属性只有 column 和 type；name 只在和列名不同时给，other_names（另称，问题里用它和用名字一样）只在有时给，code 只在是代码列时给。定义多时给 types，只取这几个类型和连着它们的关系、视图、派生属性。只是读，可以重试。'
          '只有已确认的、令牌的主人看得到的；没有数据行，没有全部数据的行数。不在这里的东西没有定义：不要猜，照 rules 拒答。',
          {'types': {'type': 'array', 'items': {'type': 'string'}, 'description': '只要这几个类型（英文名、名字或另称），不写就是全部'}}),
    _tool(ask, '只在写不出 ontopoc_query 时用（问题里的说法对不上任何属性或关系，要模型来理解）：用已确认的定义回答一句话问的业务问题（模型把问题写成查询，代码在数据上算）。答得出来给 answer 和它用到的定义 definitions；beside 里是同一个问法换成别的行算出的数：answer 算的是全部能看的行时，是这个类型上每个已确认视图各自的数和确认人；answer 只算一个已确认视图时，第一条（all_rows）是全部行的数。转述时把它们一起说。用到的定义没确认、问题超出范围、取值没有含义时是拒绝：'
          'status 是 refused 或 ontology_gap / query_limit / definition_unmet，reason 说原因，refusal 说拒绝的种类和涉及的定义。拒绝就把原因原样转告人，不要换问法绕过，更不要自己猜一个答案。'
          'query_text 是这道题写成的本体查询，改条件、重跑都用 ontopoc_query，不再调用模型。'
          '问“哪些”时 answer 是对象列表：answer.total 是令牌主人能看到的全部符合的个数，answer.objects 有 columns（代码列带确认过的 meanings）和这一页的 rows（按主键排，一页最多 50 个）；'
          '问某一个编号的对象（例如 订单 DD20260004 的状态）时 answer.lookup 是那个主键，answer.objects 里是它能看的属性，看不到的和不存在的编号回答一样，都是 no_data。'
          '后面的页用 ontopoc_query 跑 query_text 并给 page。条件里用了 today 时，today 字段说用的是哪一天。'
          'status 是 from_documents 时回答是已确认文档里的原话，不是数据：documents.quotes 每句带文档名 document、位置 where 和原文 quote（代码核对过逐字在原文里）；没有模型自己写的话。转述时照原话说并说明出处，不要改写成别的意思，也不要说成数据算出的数。'
          '会调用模型，慢且花钱；每问一次都记进问答历史、算一次提问，不要为了重试再问。',
          {'question': {'type': 'string', 'maxLength': 300, 'description': '要问的业务问题'},
           'profile': {'type': 'string', 'description': '可选：通过哪个已确认的团队智能体问（英文名）；不写就直接问'},
           'thread': {'description': '可选：在团队对话里问，按步骤回答。写 "new" 开一个新对话，或写这个令牌开过的对话的编号（list_threads）接着问；接着问时前几轮按令牌主人能看的带上'}}, ('question',)),
    _tool(ontopoc_query, '用本体查询（OntoPoc Query，像 SQL）直接算一个数：代码按令牌主人能看的行和已确认的定义算，不调用模型，快，结果和 ask 一样带 definitions 和 limited_by_rule；没有条件时还带 beside（这个类型上每个已确认视图各自的数）。'
          '写法：SELECT 分组列, 一个数 FROM 路径 [WHERE 条件 AND …] [GROUP BY 分组列] [ORDER BY 那个数 DESC|ASC] [LIMIT n]。'
          '路径沿已确认的关系走，不写 JOIN：(o:订单)-[:订单买的产品]->(p:产品)，几条路径用逗号隔开，(o) 再次出现是同一个对象。'
          '一个数是 count(o)、sum(o.金额)、avg(o.金额) 或 share(o.状态码 = \'已取消\')（占比）；SELECT 里其余的列要写进 GROUP BY。'
          'WHERE 只写在被数或被算的对象上，用 =、<>、NOT IN (…)、>、>=、<、<=、BETWEEN 下限 AND 上限（数字或日期），代码列可以直接写含义（\'已取消\'）；值可以写 $名字，放在 params 里传。'
          '日期可以按月、按年分组：SELECT month(o.下单日期), sum(o.金额) … GROUP BY month(o.下单日期)。'
          '例：SELECT p.品类, count(o) AS 数量 FROM (o:订单)-[:订单买的产品]->(p:产品) GROUP BY p.品类 ORDER BY 数量 DESC LIMIT 3。'
          '要对象本身而不是数：SELECT LIST o FROM (o:订单) WHERE o.状态码 = \'已取消\'（主键和前 8 个属性，或写 SELECT LIST o.金额, o.状态码 指定属性；只能一个类型、不沿关系走；LIMIT n 是每页个数，最多 50，超过会报错），'
          'answer.total 是全部符合的个数，answer.objects.rows 是这一页（按主键排），page 给第几页；按主键找一个：SELECT ONE o FROM (o:订单) WHERE o.订单号 = \'DD20260004\'，看不到的和不存在的编号回答一样。'
          '日期可以和今天比：WHERE o.承诺日期 < today（不加引号），today 字段说用的是哪一天；没有别的相对时间写法。'
          '类型、属性、关系的名字来自 describe_definitions。写错或写了还不支持的（OR、LIKE、跨对象的条件）会报错并说明能写什么；'
          'status 是 refused 时把 reason 原样转告人，不要换写法绕过。分组超过 50 组只给前 50 组，groups_cut 说一共几组、怎么收窄。'
          '不记进问答历史、不算提问次数，可以重试：同样的查询在数据和定义没变时结果相同。',
          {'text': {'type': 'string', 'maxLength': 4000, 'description': '一条本体查询'},
           'params': {'type': 'object', 'description': '参数名 → 值（文字或数字），对应查询里的 $名字'},
           'page': {'type': 'integer', 'minimum': 1, 'description': 'SELECT LIST 的第几页，从 1 起；每页最多 50 个对象'}}, ('text',)),
    _tool(list_unconfirmed, '现在不是“已确认”的定义（提出了还没确认、需要再看、被退回），每条有状态、原因和可以确认它的人。这些不能拿来回答问题。确认要那个人自己登录页面做，用令牌确认会被拒绝（不论令牌范围），不要替人去确认。令牌的主人是只读的人时这里是空的。只是读，可以重试。'),
    _tool(definition_standing, '每条定义现在的状态（实时读，不是技能包那样的快照）：是不是已确认（confirmed）、谁确认的、什么时候、在哪个数据版本上（data_versions）；'
          '没确认的写明状态、原因和可以确认它的人。给 id（例如 objtype:order、enum:order:状态码、derived:customer:cancelled_orders）只看那一条，没有或看不到的都是“没有这条定义”。'
          '只有令牌的主人看得到的定义；令牌的主人是只读的人时只有已确认的。没有数据行，没有全部数据的行数。只是读，可以重试。',
          {'id': {'type': 'string', 'description': '定义的 id，例如 objtype:order；不写就是全部'}}),
    _tool(read_derived_property, '读一个已确认的派生属性（例如 客户的已取消订单数）：给 key（主键列 → 取值）就是那一个对象的值，不给就是一页对象的值。'
          '派生属性没确认或现在算不出来时不给值，错误里说它的状态和原因。只算令牌的主人看得到的行。只是读，可以重试。',
          {'type': {'type': 'string', 'description': '对象类型的英文名，来自 describe_definitions'}, 'name': {'type': 'string', 'description': '派生属性的英文名，来自 describe_definitions'},
           'key': {'type': 'object', 'description': '主键列 → 取值，例如 {"客户编号": "KH022"}；不写就给一页'}, 'page': {'type': 'integer', 'minimum': 1, 'description': '第几页，从 1 起'}},
          ('type', 'name')),
    _tool(use_live_skill, '用实时技能包（ontopoc-definitions-live）回答之前先调它：把包里 pins.json 的全部内容作为 pins 传进来，逐条和现在的状态核对。'
          '每一条都还是导出时的版本、数据版本也没变：status 是 current，definitions 是这些定义现在的内容（对象、代码含义、关系、视图、派生属性）和拒答规则，按它回答。'
          '有一条退回“需再看”、在等确认，或者按另一个版本、在另一个数据版本上重新确认了：拒绝，错误里写明哪条怎么变了、谁能确认；令牌的主人看不到的只给条数。被拒绝就不要回答，也不要凭记得的内容回答。'
          '只是读，可以重试。',
          {'pins': {'type': 'object', 'description': '实时技能包里 pins.json 的全部内容：{"definitions": [{"id", "version", "data_versions"}, …]}'}}, ('pins',)),
    _tool(list_threads, '这个令牌自己开过的团队对话，新的在前：第一个问题、谁开的、什么时候、几轮。看不到别人的对话。只是读，可以重试。'),
    _tool(read_thread, '一个团队对话的每一轮：问题、谁问的、什么时候，和按令牌主人能看的范围给出的回答。shown 是 kept（令牌主人自己问的，当时保存的回答，按现在能看的核对过）、'
          'again（别人问的，按那一轮的计划在令牌主人能看的行和列上重新算了一遍，没有调用模型）或 hidden（用到了令牌主人不能看的东西，不给回答）。'
          'changed 列出回答依据的定义后来变了的（状态、原因），stale 列出数据有新版本的。只看得到这个令牌开过的对话。只是读，可以重试。',
          {'id': {'type': 'integer', 'minimum': 1, 'description': '对话的编号，来自 list_threads'}}, ('id',)),
    _tool(request_action, '把一次行为请求交进团队的待批准队列：用已确认的行为（action，来自行为的页面）改一个对象，key 是主键列 → 取值，params 是行为要写的每个属性 → 新值，reason 写为什么。'
          '它只是请求，什么都不改：人在页面上批准之后才写进数据、才触发写回；令牌本身和令牌的主人都不能批准。检查和人在页面上提交一样（行为已确认、对象看得到、值合规、条件满足、有要改的）。'
          '给 profile 就经这个智能体配置请求：行为的对象类型要在它的范围里。不能写你看不到的列。同一个令牌同时等批准的请求有上限。'
          '成功返回 {request, record, state: waiting}；被拒绝返回 {state: refused, code, reason, request}：code 是原因代码，reason 原样转告人，不要换写法绕过。每次调用都记进请求日志。'
          '要重试（超时、不知道成没成）就带上同一个 idempotency_key：同一个键、同一个请求再发一次，得到第一次的结果并带 replayed: true，不会多出一条待批准；同一个键换了请求是 idempotency_conflict。'
          '键是一次尝试，不是对象编号：被驳回、撤回或过期的请求用原来的键只会得到它的状态，要重做就换一个新键（例如 CUBE-0412#2）。',
          {'action': {'type': 'string', 'description': '行为的名字'}, 'key': {'type': 'object', 'description': '主键列 → 取值，例如 {"订单号": "DD20260004"}'},
           'params': {'type': 'object', 'description': '行为要写的属性 → 新值；删除行为不写'}, 'reason': {'type': 'string', 'maxLength': 300, 'description': '为什么要这样改（删除必须写）'},
           'idempotency_key': {'type': 'string', 'minLength': 1, 'maxLength': 64, 'description': '可选：这一次尝试的键（一行，1 到 64 个字），重试时原样带上；一次尝试一个键，不是对象编号'},
           'profile': {'type': 'string', 'description': '经哪个已确认的智能体配置请求（英文名）；不写就不经配置'}}, ('action', 'key')),
    _tool(list_functions, '团队已发布的函数：每个的名字、说明、输入（读哪些已确认的对象类型、视图、规则条目或代码含义）、输出的列和发布的版本。只列令牌的主人能读到全部输入的、已经发布的函数。'
          '令牌要通过一个写明了这个函数的已确认智能体配置才能调用它（智能体配置的 functions）。只是读，可以重试。'),
    _tool(call_function, '调用一个已发布的函数：搭建者写的 Python 代码，在沙箱里（不联网、有时间和内存上限）按令牌的主人能看的行和列读它的输入，算出一张表。不调用模型。'
          '每次调用都留一条运行记录：返回的 record 里有记录编号（id）、函数的版本、代码的哈希、每个输入的版本和行数、用时和 model_calls: 0；table 是算出的表（columns、rows）。'
          '列带 model_written: true 时，那一列由模型写的输入算来，要照样告诉人。被拒绝时返回 {status: refused, code, reason}：code 是 no_grant（要给 profile，且它要写明这个函数）、'
          'unconfirmed（有输入没确认，reason 写明是哪个）、not_published、no_function 或 sandbox；reason 原样转告人。',
          {'function': {'type': 'string', 'description': '函数的英文名，来自 list_functions'},
           'profile': {'type': 'string', 'description': '经哪个已确认的智能体配置调用（英文名）；令牌调用时必填，配置要写明这个函数'}}, ('function',)),
    _tool(action_request_status, '这个令牌自己的行为请求和它们现在的状态：给 id（request_action 返回的 request）只看那一条，不给就是最近的全部。'
          'state 是 waiting（等人批准）、approved（已写入，approver 是批准人）、rejected、withdrawn、expired、needs_look（数据变了没写入）或 refused（code、reason 是拒绝的原因）。'
          '只看得到自己令牌的请求；你看不到的行和列，值不给。只是读，可以重试。',
          {'id': {'type': 'integer', 'minimum': 1, 'description': '请求的编号，来自 request_action；不写就是全部'}}),
]
READ_TOOLS = ('describe_definitions', 'ask', 'ontopoc_query', 'list_unconfirmed', 'read_derived_property', 'definition_standing', 'use_live_skill', 'list_threads', 'read_thread',
              'list_functions', 'call_function')   # what an outside agent is given (a token and no ONTOPOC_TOOLSET, or ONTOPOC_TOOLSET=read): no uploading, no confirming, no writing
# where each tool works, first in its description, so look-alike tools are told apart (Glama, 2026-11-17): the team's confirmed definitions, one build run (saved_as), or the service
SCOPE_TEAM, SCOPE_RUN, SCOPE_SERVICE = '【团队已确认的定义】', '【一次建模运行 saved_as】', '【本机服务】'
AGENT_ACTION_TOOLS = ('request_action', 'action_request_status')   # an agent's action requests on the team workspace (agent_requests), on its confirmed actions: a token of scope all only
LOOK_ALIKE = {
    'ask': '（早期界面的工具只在本机设了 ONTOPOC_TOOLSET=all、或用“全部”范围的令牌且没设 ONTOPOC_TOOLSET=read 时才有）问的是一次建模运行里上传的数据、还没进团队定义时，用 ask_question。',
    'describe_definitions': '（早期界面的工具只在本机设了 ONTOPOC_TOOLSET=all、或用“全部”范围的令牌且没设 ONTOPOC_TOOLSET=read 时才有）某次建模运行里模型提出、还没确认的对象用 list_objects。',
    'list_objects': '这是这次运行模型提出的对象，不是团队已确认的定义；那个用 describe_definitions。',
    'list_unconfirmed': '（早期界面的工具只在本机设了 ONTOPOC_TOOLSET=all、或用“全部”范围的令牌且没设 ONTOPOC_TOOLSET=read 时才有）某次建模运行里等确认的视图用 list_proposed_views。',
    'list_proposed_views': '团队工作区里所有没确认的定义用 list_unconfirmed。',
    'read_derived_property': '全部派生属性的清单在 describe_definitions 返回的 derived 里。',
    'definition_standing': '定义的内容（属性、含义、算式）用 describe_definitions；只要没确认的那些和原因，用 list_unconfirmed。',
    'use_live_skill': '没有实时技能包时，定义用 describe_definitions，某一条现在的状态用 definition_standing。',
    'ask_question': '问的是团队已经确认的定义（工作区）时不用这个，用 ontopoc_query，写不出查询再用 ask。'
                    '这个会问一道新题；只看这次运行里已经问过、出过的题和答案，用 list_questions，不调模型。',
    'list_questions': '只是读已有的题和答案，不调模型；要问一道新题用 ask_question。',
    'health': '只看服务本身，不看数据；一次运行的数据问题用 data_check，表的结构用 data_layout。',
    'preview_upload': '还没建模、只给文件路径时用这个；已经建过模的运行看每张表用 data_layout，看数据问题用 data_check。',
    'data_layout': '看的是已经建过模的运行里每张表的结构（行数、列、怎么连）；还没建模、只有文件路径时用 preview_upload，数据有没有问题用 data_check。',
    'data_check': '看的是数据有没有问题（七项检查）；表的结构用 data_layout，服务在不在跑、有没有模型凭据用 health。',
}
# MCP tool annotations (spec 2025-03-26 and later): hints a client may show, or use to decide whether to ask the person first; never a guarantee. Every tool works on
# this machine's service or this machine's files; the ones in MODEL_TOOLS also have the service send the person's data to a language model outside this machine, so
# they say they reach an open world.
_READS = {'readOnlyHint': True, 'destructiveHint': False, 'idempotentHint': True, 'openWorldHint': False}
_ADDS = {'readOnlyHint': False, 'destructiveHint': False, 'idempotentHint': False, 'openWorldHint': False}   # adds a record (a run, an asked question, a new answer) and takes nothing away
_REPLACES = {'readOnlyHint': False, 'destructiveHint': True, 'idempotentHint': True, 'openWorldHint': False}   # writes over what was kept (a list, a form, a card, files it exported before); the same call again changes nothing more
_REDRAFTS = {'readOnlyHint': False, 'destructiveHint': True, 'idempotentHint': False, 'openWorldHint': False}   # the model writes again over its own earlier suggestions, never over what a person wrote
_CONFIRMS = {'readOnlyHint': False, 'destructiveHint': False, 'idempotentHint': True, 'openWorldHint': False}   # adds a confirmation; a second call is refused as already confirmed
ANNOTATIONS = {
    'health': ('Service health', _READS), 'list_runs': ('List saved runs', _READS), 'preview_upload': ('Preview what an upload sends to the model', _READS),
    'build_ontology': ('Build an ontology from files', _ADDS), 'run_overview': ('Run overview and open items', _READS), 'list_objects': ("List a run's objects", _READS),
    'object_fields': ("An object's fields", _READS), 'object_rows': ("An object's rows", _READS), 'list_relations': ("List a run's relations", _READS),
    'suggest_relations': ('Relations seen in the data', _READS), 'find_instances': ('Find an object in the data', _READS),
    'instance_neighbourhood': ("An object's neighbourhood", _READS), 'list_rules': ('List data rules', _READS), 'set_rules': ('Adopt or decline data rules', _REPLACES),
    'draft_form': ('Draft the object form', _REDRAFTS), 'save_form': ('Save the object form', _REPLACES), 'export_forms': ('Export object forms (CSV)', _REPLACES),
    'export_mermaid': ('Export organisation charts (Mermaid)', _REPLACES), 'export_ttl': ('Export Turtle (OWL, data, SHACL)', _REPLACES),
    'export_pipeline_spec': ('Export the pipeline requirement sheet', _REPLACES), 'data_layout': ('Table layout of a run', _READS), 'data_check': ('Data check of a run', _READS),
    'ask_question': ("Ask about a run's data", _ADDS), 'list_questions': ("A run's questions and answers", _READS),
    'confirm_derived': ('Confirm a derived measure on a run', _REPLACES), 'fix_question': ('Keep a question as an acceptance question', _REPLACES),
    'drop_filter': ('Drop a condition the model added', _ADDS), 'confirm_ontology': ("Save a person's review of a run's ontology", _REPLACES),
    'compare_reference': ('Compare with a reference ontology', _REPLACES), 'get_card': ("A run's data-meaning card", _READS), 'save_card': ("Record the client's answers", _REPLACES),
    'list_proposed_views': ('Views waiting for confirmation on a run', _READS), 'confirm_proposed_view': ("Confirm another person's view on a run", _CONFIRMS),
    'find_name_variants': ('Suggest name variants', _REDRAFTS),
    'describe_definitions': ("The team's confirmed definitions", _READS), 'ask': ('Ask from confirmed definitions', _ADDS), 'ontopoc_query': ('Run an OntoPoc Query', _READS),
    'list_unconfirmed': ('Definitions not confirmed now', _READS), 'definition_standing': ("A definition's standing", _READS),
    'read_derived_property': ('Read a confirmed derived property', _READS), 'use_live_skill': ("Check a live skill's definitions", _READS),
    'list_threads': ("This token's team threads", _READS), 'read_thread': ('A team thread, as the token may see it', _READS),
    'request_action': ('Request an action for a person to approve', _ADDS), 'action_request_status': ('Your action requests and their state', _READS),
    'list_functions': ('Published functions you may call', _READS), 'call_function': ('Call a published function', _ADDS),
}
MODEL_TOOLS = ('ask', 'build_ontology', 'ask_question', 'draft_form', 'find_name_variants')   # a call sends data to the service's model
for _t in TOOLS:
    _scope = SCOPE_TEAM if _t['name'] in READ_TOOLS or _t['name'] in AGENT_ACTION_TOOLS else SCOPE_SERVICE if _t['name'] in ('health', 'list_runs') else SCOPE_RUN
    _t['description'] = _scope + _t['description'] + LOOK_ALIKE.get(_t['name'], '')
    _title, _hints = ANNOTATIONS[_t['name']]   # a tool without a line here fails at import
    _t['annotations'] = {'title': _title, **_hints, 'openWorldHint': _t['name'] in MODEL_TOOLS}
BY_NAME = {t['name']: t for t in TOOLS}
ASK_DRAFT_NOTE = ('问的是要改数据（例如 把订单 DD20260004 标成已交付）且令牌主人有能提交的已确认行为时，status 是 draft：draft 是一份行为草稿（action、object、key、values、reason、'
                  'current 是对象现在的值），这一问什么都没有写；draft.submit 原样就是 POST /api/workspace/actions/submit 的内容，要由人自己提交（要有写权限的令牌），再由另一位建设者批准。'
                  '没有行为能做这个改动时 refusal.kind 是 no_action，列出能提交的行为。')   # said only while drafts are on (action_drafts.DRAFTS): off, ask reads as it did before them


def described(tool: dict) -> str:
    """A tool's description as it is served (tools/list) and shown on the agent page: ask's tells of asking through a profile (A3), and of drafts only while
    they are on."""
    from ontology_poc_generator import action_drafts
    if tool['name'] != 'ask':
        return tool['description']
    return tool['description'] + ASK_PROFILE_NOTE + (ASK_DRAFT_NOTE if action_drafts.DRAFTS else '')


def handle(message: dict, service, only: tuple | None = None) -> dict | None:
    """One JSON-RPC message in, its reply out; None for a notification. `only` names the tools this server offers (None: all of them)."""
    method, mid = message.get('method'), message.get('id')
    offered = [t for t in TOOLS if only is None or t['name'] in only]
    reply = lambda result: {'jsonrpc': '2.0', 'id': mid, 'result': result}
    error = lambda code, text: {'jsonrpc': '2.0', 'id': mid, 'error': {'code': code, 'message': text}}
    if 'id' not in message:
        return None
    if method == 'initialize':
        asked = (message.get('params') or {}).get('protocolVersion')
        return reply({'protocolVersion': asked if asked in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0],
                      'capabilities': {'tools': {'listChanged': False}},
                      'serverInfo': {'name': 'ontopoc', 'version': __version__},
                      'instructions': INSTRUCTIONS if only is None else READ_INSTRUCTIONS})
    if method == 'ping':
        return reply({})
    if method == 'tools/list':
        return reply({'tools': [{k: described(t) if k == 'description' else t[k] for k in ('name', 'description', 'inputSchema', 'annotations')} for t in offered]})
    if method == 'tools/call':
        params = message.get('params') or {}
        tool = next((t for t in offered if t['name'] == params.get('name')), None)
        if tool is None:
            return error(-32602, f"没有这个工具：{params.get('name')}")
        missing = [k for k in tool['inputSchema']['required'] if (params.get('arguments') or {}).get(k) in (None, '')]
        try:
            if missing:
                raise ToolError(f"缺少参数 {'、'.join(missing)}")
            result = tool['fn'](service, params.get('arguments') or {})
        except (ToolError, ValueError, OSError) as exc:
            if model_text.ENABLED:
                model_text.check('mcp', tool['name'], {'error': str(exc)})
            return reply({'content': [{'type': 'text', 'text': str(exc)}], 'isError': True})
        if model_text.ENABLED:   # tests only: model text out only where allowed (model_text.py)
            model_text.check('mcp', tool['name'], result)
        return reply({'content': [{'type': 'text', 'text': json.dumps(result, ensure_ascii=False)}], 'structuredContent': result, 'isError': False})
    return error(-32601, f'不支持的方法 {method}')


def check(base: str) -> None:
    """For a session start: one line when the modelling service does not answer, nothing when it does. Never fails the
    session, so it always exits 0."""
    try:
        with build_opener(ProxyHandler({})).open(base.rstrip('/') + '/api/ontology/health', timeout=3) as response:
            json.load(response)
    except Exception:   # any way of not answering is the same news for the person
        print(f'OntoPoc：本机建模服务没有在 {base} 运行，OntoPoc 的工具暂时用不了。在仓库里运行 PYTHONPATH=src python3 -m ontology_poc_generator.ontology_server 启动它。')


class Toolset:
    """The tools this server offers. With no token it is the local session's: the read tools, or all of them when ONTOPOC_TOOLSET=all. With a token the service says
    what the token may do (its scope, from /api/auth/me): the read tools for a read token, all of them for an all token; the environment can narrow that to the read
    tools and not widen it, because the service refuses what the token may not do. While the service cannot be asked, the read tools."""

    def __init__(self, service, asked: str | None):
        self.service, self.asked, self.scope = service, asked, None

    def __call__(self) -> tuple | None:
        if not self.service.token:
            return None if self.asked == 'all' else READ_TOOLS   # the build tools only when the local session asks for them (ONTOPOC_TOOLSET=all)
        if self.scope is None:
            try:
                self.scope = self.service.request('/api/auth/me')['user'].get('token_scope')
            except ToolError:
                return READ_TOOLS   # asked again with the next message
        return None if self.scope == 'all' and self.asked != 'read' else READ_TOOLS


def main(argv=None):
    base = os.environ.get('ONTOPOC_URL', 'http://127.0.0.1:8767')
    if (sys.argv[1:] if argv is None else argv) == ['--check']:
        check(base)
        return
    try:
        service = LocalService(base, token=os.environ.get('ONTOPOC_TOKEN'))
    except ValueError as exc:
        sys.exit(str(exc))
    asked = os.environ.get('ONTOPOC_TOOLSET') or None
    if asked not in (None, 'all', 'read'):
        sys.exit('ONTOPOC_TOOLSET 要写 all 或 read')
    offered = Toolset(service, asked)
    for line in sys.stdin:
        if not line.strip():
            continue
        try:
            message = json.loads(line)
        except ValueError:
            out = {'jsonrpc': '2.0', 'id': None, 'error': {'code': -32700, 'message': '不是合法的 JSON'}}
        else:
            out = handle(message, service, offered()) if isinstance(message, dict) else {'jsonrpc': '2.0', 'id': None, 'error': {'code': -32600, 'message': '请求必须是 JSON 对象'}}
        if out is not None:
            sys.stdout.write(json.dumps(out, ensure_ascii=False) + '\n')
            sys.stdout.flush()


if __name__ == '__main__':
    main()
