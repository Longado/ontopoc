"""The first-hour walk (G3): a new engineer on a fresh, empty OntoPoc, from the first admin to the first cited answer and to the first export of drafted
cases. It counts each step (pages, clicks, terminal commands, API calls), times it, and lists every point where the person met a refusal, an unexplained
error or a "set up first" wall: the exact text in English, the Chinese where the product has it, and the file:line of the copy or check that produces it.
It records walls; it fixes none.

    PYTHONPATH=src python scripts/first_hour_walk.py --out output/first-hour-walk      # headless page walk when Playwright and the built page are found
    PYTHONPATH=src python scripts/first_hour_walk.py --no-browser --out /tmp/walk     # the API walk alone

The service is started here, in this process, on a free port with an empty data folder under --out, and stopped at the end. The model is the recorded
one (tests/fixtures/first_hour/vent-replies.json, invented): no key, no cost. --live asks the real provider set in the environment instead (not run in tests).

The page walk drives a headless Chromium through scripts/first_hour_walk_browser.mjs and Playwright, as the page tests in landing-page/tests do:
PLAYWRIGHT_MODULE may point to an existing Playwright installation and BROWSER_EXECUTABLE to a Chromium; the page is landing-page/dist/client (npm run build).
No window opens. When a control the walk looks for is not found, the walk says so (a walk gap, not a product wall) and does that step through the API.

The path, in five phases: 1 the first admin and sign-in; 2 the requirements document and a CSV of terms; 3 terms and rules the product proposes, confirmed
(the rule drafter's vocabulary picked from the list the product offers); 4 one question: asked right after the upload, again once the document is confirmed
and before any object type (the first cited answer can come here), and again once the rules are confirmed; 5 drafted cases and their export (the plain CSV:
no case template is on main yet), with whether the download says the cases are the model's (file name and X-OntoPoc-Drafted-By-Model)."""
from __future__ import annotations

import argparse
import base64
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from http.client import HTTPException
from urllib.error import HTTPError
from urllib.parse import quote, unquote
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / 'src') not in sys.path:
    sys.path.insert(0, str(ROOT / 'src'))

from ontology_poc_generator import accounts, model_text, ontology_server   # noqa: E402
from ontology_poc_generator.recognition import ModelCompletion   # noqa: E402
from ontology_poc_generator.workspace_store import open_workspace   # noqa: E402

FIXTURE = ROOT / 'tests' / 'fixtures' / 'first_hour'
SPEC, TERMS, RUNS, REPLIES = 'vent-spec.md', 'vent-terms.csv', 'vent-runs.csv', 'vent-replies.json'
PAGE_DIR = ROOT / 'landing-page' / 'dist' / 'client'
BRIDGE = ROOT / 'scripts' / 'first_hour_walk_browser.mjs'
I18N = ROOT / 'landing-page' / 'src' / 'app' / 'i18n'
SOURCES = [ROOT / 'src' / 'ontology_poc_generator', ROOT / 'landing-page' / 'src' / 'app']
ADMIN = ('admin', 'vent walk admin 2026')
SECOND = ('reviewer', 'vent walk reviewer 2026')
CLAUSES = 'V1.1, V1.2, V2.1, V3.1'
VOCABULARY = 'term'
QUESTION = 'What does the vent do when rain_sensor changes from 0 to 1?'
PHASES = {1: 'First admin and sign-in', 2: 'Upload a requirements document and a CSV', 3: 'Proposed terms and rules, confirmed',
          4: 'One question, to the first cited answer', 5: 'Drafted cases and their export'}
SETUP_WORDS = re.compile(r'\byet\b|\bfirst\b|not set up|\bName the\b|\brun:|\binstall\b|\bThere is no dataset\b')   # a refusal that says what is missing
DRAFTED_HEADER = 'X-OntoPoc-Drafted-By-Model'   # what a download of a drafted case set carries (workspace_datasets.download_headers)
CASE_TEMPLATE = None   # codex/case-template has not merged into main: the export is the drafted set's plain CSV


# --- the model -------------------------------------------------------------------------------------------------------------------------------------------

class RecordedModel:
    """The invented replies of vent-replies.json, chosen by what each request asks for: object types, rule items, cases, or a question with passages (the
    answer quotes the passage that holds `answer_passage_word`). Counts its calls by kind."""
    model = 'recorded'
    provider = None

    def __init__(self, path: Path = FIXTURE / REPLIES):
        self.replies = json.loads(path.read_text(encoding='utf-8'))
        self.calls: dict[str, int] = {}

    def complete_json(self, *, system_prompt, user_prompt, **_):
        request = json.loads(user_prompt)
        r = self.replies
        if '"object_types"' in system_prompt:
            kind, out = 'object_types', {'object_types': r['object_types']}
        elif 'catalogue' in request:
            kind, out = 'rule_drafter', {'items': [i for c in request['clauses'] for i in r['rule_items'].get(c['id'], [])]}
        elif 'methods' in request:
            asked = [c['id'] for c in request['clauses']]
            kind, out = 'case_drafter', {'covering': {'clauses': asked, 'cannot_read': []}, 'cases': [x for a in asked for x in r['cases'].get(a, [])],
                                         'report': {'covered': asked, 'uncovered': [], 'contradictions': [], 'decisions': [], 'not_automatable': []}}
        elif 'documents' in request:
            found = [p for p in request['documents'] if r['answer_passage_word'] in p['text']]
            kind = 'ask'
            out = {'reasoning': 'the specification says it', 'query': None, 'missing': 'ontology'}
            if found:
                out['document_answer'] = {'quotes': [{'passage': found[0]['id'], 'quote': found[0]['text']}]}
        else:
            kind, out = 'other', {'reasoning': 'nothing recorded for this request', 'query': None, 'missing': 'ontology'}
        self.calls[kind] = self.calls.get(kind, 0) + 1
        return ModelCompletion(provider='recorded', model=self.model, content=json.dumps(out, ensure_ascii=False))


# --- where a text comes from -----------------------------------------------------------------------------------------------------------------------------

_files: dict[Path, list[str]] = {}
_PLACEHOLDER = re.compile(r'"[^"]*"|“[^”]*”|「[^」]*」|《[^》]*》|\{[^}]*\}|\d+(?:\.\d+)?')
_PAIR = re.compile(r"""\w\(\s*f?(['"])(?P<zh>(?:\\.|(?!\1).)*)\1\s*,\s*f?(['"])(?P<en>(?:\\.|(?!\3).)*)\3""")
_I18N_LINE = re.compile(r'^\s*"(?P<key>[^"]+)":\s*"(?P<text>(?:\\.|[^"\\])*)"')


def _lines(path: Path) -> list[str]:
    if path not in _files:
        _files[path] = path.read_text(encoding='utf-8').splitlines()
    return _files[path]


def _source_files():
    for folder in SOURCES:
        for path in sorted(folder.rglob('*')):
            if path.suffix in ('.py', '.js', '.jsx') and 'node_modules' not in path.parts and not path.name.endswith('.test.js'):
                yield path


def fragments(text: str) -> list[str]:
    """The literal pieces of a sentence the service or the page wrote, longest first: what a placeholder filled in (a quoted name, a number) is left out."""
    pieces = [p.strip(' .:;,，。：；()（）') for chunk in _PLACEHOLDER.split(text) for p in [chunk, *re.split(r'(?<=[.;。；])\s+', chunk)]]   # whole, and sentence by sentence
    return sorted({p for p in pieces if len(p) >= 10}, key=len, reverse=True)


def ui_text(key: str, lang: str = 'en') -> str:
    """A page text by its key (nav.cases: i18n/<lang>/nav.js, "cases"), as the page shows it before any {placeholder} is filled."""
    space, _, rest = key.partition('.')
    for line in _lines(I18N / lang / f'{space}.js'):
        m = _I18N_LINE.match(line)
        if m and m['key'] == rest:
            return json.loads(f'"{m["text"]}"')
    raise KeyError(key)


def _score(path: Path, route: str | None) -> int:
    """How well a file's name matches the route that answered: rule-items/draft is rule_drafter's before case_drafter's, case-sets/draft case_drafter's."""
    if not route:
        return 0
    words = set(re.findall(r'[a-z]+', route.lower())) - {'api', 'workspace', 'get', 'post'}
    stem = path.stem.lower().split('_')
    return sum(1 for w in words for s in stem if s == w or s.startswith(w) or w.startswith(s))


def _said_both(path: Path, n: int, piece: str) -> dict:
    """The Chinese and the English of the call on this line (or the line before or after): tr(zh, en), _refuse(zh, en) and their like."""
    if path.suffix != '.py':
        return {'zh': None, 'en': None}
    lines = _lines(path)
    joined = ' '.join(l.strip() for l in lines[max(0, n - 2):n + 1])
    for m in _PAIR.finditer(joined):
        if (piece in m['zh'] or piece in m['en']) and re.search(r'[\u3400-\u9fff]', m['zh']):
            return {'zh': m['zh'], 'en': m['en']}
    return {'zh': None, 'en': None}


def locate(text: str | None, route: str | None = None) -> dict:
    """{'where': 'path:line' of the copy or check that writes this text, 'en', 'zh': the two languages there when the line holds both}; where is None when
    no literal piece of the text is found in the service or the page. Of several places with the same words, the one whose file the route names."""
    if not text:
        return {'where': None, 'en': None, 'zh': None}
    first = text.strip().splitlines()[0]
    for piece in [first] + fragments(first):
        hits = [(path, n, line) for path in _source_files() for n, line in enumerate(_lines(path), 1) if piece in line]
        if not hits:
            continue
        path, n, line = max(hits, key=lambda h: _score(h[0], route))   # max keeps the first of equals: the files are in name order
        where = f'{path.relative_to(ROOT).as_posix()}:{n}'
        m = _I18N_LINE.match(line)
        if m and '/i18n/' in where:
            other = 'zh' if '/i18n/en/' in where else 'en'
            try:
                twin = ui_text(f'{path.stem}.{m["key"]}', other)
            except (KeyError, FileNotFoundError):
                twin = None
            mine = json.loads(f'"{m["text"]}"')
            return {'where': where, 'en': mine if other == 'zh' else twin, 'zh': twin if other == 'zh' else mine}
        return {'where': where, **_said_both(path, n, piece)}
    return {'where': None, 'en': None, 'zh': None}


# --- the service and the API -----------------------------------------------------------------------------------------------------------------------------

@contextmanager
def service(data_dir: Path, gateway, page_dir: Path | None):
    """A fresh service on a free port, serving the built page when there is one; stopped on the way out."""
    server = ontology_server.make_server(port=0, gateway=gateway, output_dir=data_dir, page_dir=page_dir)
    thread = threading.Thread(target=lambda: server.serve_forever(poll_interval=0.02), name='first-hour-walk', daemon=True)
    thread.start()
    try:
        yield f'http://127.0.0.1:{server.server_port}'
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


class Api:
    """One person's requests, with the cookie the service sets. `walk` (when given) counts every call on the current step and records what was refused."""

    def __init__(self, base: str, walk: 'Walk | None' = None, lang: str = 'en'):
        self.base, self.walk, self.lang, self.cookie, self.headers = base, walk, lang, None, {}

    def call(self, method: str, path: str, payload=None, raw=False, lang=None):
        head = {'Content-Type': 'application/json', 'Accept-Language': lang or self.lang}
        if method == 'POST':
            head['Origin'] = self.base
        if self.cookie:
            head['Cookie'] = self.cookie
        request = Request(self.base + path, data=None if method == 'GET' else json.dumps(payload or {}).encode(), headers=head, method=method)
        try:
            with urlopen(request, timeout=120) as response:
                status, data, headers = response.status, response.read(), response.headers
        except HTTPError as exc:
            status, data, headers = exc.code, exc.read(), exc.headers
        except (OSError, HTTPException) as exc:   # the service dropped the connection: no answer at all
            status, data, headers = 0, json.dumps({'error': None, 'dropped': type(exc).__name__}).encode(), {}
        self.headers = headers
        cookie = headers.get('Set-Cookie')
        if cookie:
            self.cookie = cookie.split(';')[0]
        body = data if raw and status < 400 else _json(data)
        if self.walk is not None:
            self.walk.api_call(method, path, status, body if isinstance(body, dict) else {})
        return status, body

    def get(self, path, **more):
        return self.call('GET', path, **more)

    def post(self, path, payload=None, **more):
        return self.call('POST', path, payload, **more)


def _json(data: bytes):
    try:
        return json.loads(data.decode('utf-8'))
    except ValueError:
        return {'error': data.decode('utf-8', 'replace')[:300]}


def part(name: str) -> dict:
    return {'filename': name, 'content_base64': base64.b64encode((FIXTURE / name).read_bytes()).decode()}


# --- the browser -----------------------------------------------------------------------------------------------------------------------------------------

def browser_missing() -> str | None:
    """Why the page walk cannot run here, or None when it can: node, Playwright (PLAYWRIGHT_MODULE or one node finds) and the built page."""
    if not shutil.which('node'):
        return 'node is not installed'
    if not (PAGE_DIR / 'index.html').is_file():
        return f'the page is not built ({PAGE_DIR.relative_to(ROOT)}: cd landing-page && npm ci && npm run build)'
    module = os.environ.get('PLAYWRIGHT_MODULE') or 'playwright'
    probe = subprocess.run(['node', '--input-type=module', '-e', f'await import({json.dumps(module)})'], cwd=ROOT / 'landing-page',
                           capture_output=True, text=True, timeout=60)
    if probe.returncode:
        return 'Playwright is not found (set PLAYWRIGHT_MODULE to an installation, as for the page tests in landing-page/tests)'
    return None


class Browser:
    """scripts/first_hour_walk_browser.mjs: one headless page, a JSON line a request."""

    def __init__(self, base: str, shots: Path):
        self.base, self.n = base, 0
        self.proc = subprocess.Popen(['node', str(BRIDGE)], cwd=ROOT / 'landing-page', stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        self.counts = {'clicks': 0, 'pages': 0, 'api': 0}
        self.do('start', base=base, shotDir=str(shots))

    def do(self, op: str, **args) -> dict:
        self.n += 1
        self.proc.stdin.write(json.dumps({'id': self.n, 'op': op, **args}) + '\n')
        self.proc.stdin.flush()
        line = self.proc.stdout.readline()
        if not line:
            raise RuntimeError('the browser helper stopped')
        reply = json.loads(line)
        self.counts = reply['counts']
        if not reply['ok']:
            raise BrowserMiss(op, args, reply['error'])
        return reply['result']

    def close(self):
        try:
            self.do('stop')
        except (RuntimeError, BrowserMiss, BrokenPipeError, ValueError):
            pass
        self.proc.stdin.close()
        try:
            self.proc.wait(timeout=20)
        except subprocess.TimeoutExpired:
            self.proc.kill()


class BrowserMiss(Exception):
    def __init__(self, op, args, error):
        super().__init__(f'{op} {json.dumps({k: v for k, v in args.items() if k != "base"}, ensure_ascii=False)}: {error}')


# --- the walk --------------------------------------------------------------------------------------------------------------------------------------------

class Walk:
    def __init__(self, out: Path, browser: bool, gateway, model_name: str):
        self.out, self.use_browser, self.gateway, self.model_name = out, browser, gateway, model_name
        self.steps: list[dict] = []
        self.step: dict | None = None
        self.doc: dict | None = None
        self.answer: dict | None = None
        self.answered_at: str | None = None   # the step that gave the first cited answer
        self.export: dict | None = None
        self.notes: list[str] = []
        self.quiet: list[dict] = []
        self.leaks: list[str] = []

    # counting

    def api_call(self, method, path, status, body):
        if self.step is None:
            return
        self.step['api'] += 1
        refused = isinstance(body, dict) and body.get('status') == 'refused'
        if status >= 400 or status == 0 or refused:
            said = body.get('error') or body.get('reason') if isinstance(body, dict) else None
            self.wall(said, status=status, route=f'{method} {path.split("?")[0]}', setup=bool(isinstance(body, dict) and body.get('setup')), shown='api')

    def wall(self, text, *, status=None, route=None, setup=False, shown='screen', zh=None):
        found = locate(text or zh, route)
        setup = setup or status in (409, 503) or bool(text and SETUP_WORDS.search(text))
        kind = 'setup' if setup else 'error' if status == 0 or (status and status >= 500) else 'refusal'
        en = text if text and not re.search(r'[\u3400-\u9fff]', text) else found['en']
        wall = {'step': self.step['name'], 'kind': kind, 'shown': shown, 'status': status, 'route': route, 'en': en,
                'zh': zh or (text if text and re.search(r'[\u3400-\u9fff]', text) else found['zh']), 'where': found['where'],
                'explained': bool(text or zh) and not (status is not None and (status == 0 or status >= 500) and not setup)}
        if any(w['en'] == wall['en'] and w['zh'] == wall['zh'] and w['step'] == wall['step'] for w in self.step['walls']):
            return
        self.step['walls'].append(wall)

    @contextmanager
    def at(self, phase: int, name: str, did: str):
        before = dict(self.browser.counts) if self.browser else {'clicks': 0, 'pages': 0, 'api': 0}
        self.step = {'n': len(self.steps) + 1, 'phase': phase, 'name': name, 'did': did, 'pages': 0, 'clicks': 0, 'terminal': 0, 'api': 0,
                     'seconds': 0.0, 'walls': [], 'gaps': [], 'shot': None, 'result': None}
        started = time.monotonic()
        try:
            yield self.step
        finally:
            if self.browser:
                if self.step.pop('browsed', False):
                    self.collect_screen()
                try:
                    self.step['shot'] = self.browser.do('shot', name=f'{self.step["n"]:02d}-{name}')['file']
                except BrowserMiss as exc:
                    self.step['gaps'].append(str(exc))
                after = self.browser.counts
                self.step['pages'] += after['pages'] - before['pages']
                self.step['clicks'] += after['clicks'] - before['clicks']
                self.step['api'] += after['api'] - before['api']
            self.step['seconds'] = round(time.monotonic() - started, 3)
            self.steps.append(self.step)
            self.step = None

    def collect_screen(self):
        """What the page refused or failed with on this step: the /api/ answers it got (POSTs, and any whose words are on screen) and the alerts it shows."""
        problems = self.browser.do('problems')['problems']
        shown = self.browser.do('alerts')['texts']
        body = ' '.join(self.browser.do('body')['text'].split())
        for p in problems:
            on_screen = bool(p['said']) and (' '.join(p['said'].split()) in body or any(p['said'] in s or s in p['said'] for s in shown))
            if p['method'] == 'POST' or on_screen:
                self.wall(p['said'], status=p['status'], route=f'{p["method"]} {p["path"]}', shown='screen' if on_screen else 'api')
            elif not (p['path'] == '/api/auth/me' and p['status'] == 401):   # the page asking who is signed in, before anyone is: expected
                self.quiet.append({'step': self.step['name'], **p})
        for text in shown:
            if not any(p['said'] and (p['said'] in text or text in p['said']) for p in problems):
                self.wall(text, shown='screen')

    def ui(self, *actions) -> bool:
        """The actions on the page, in order; False (and a walk gap) at the first that cannot be done. Nothing at all without a browser."""
        if not self.browser:
            return False
        self.step['browsed'] = True
        for op, args in actions:
            try:
                self.browser.do(op, base=self.base, **args)
            except BrowserMiss as exc:
                self.step['gaps'].append(str(exc))
                return False
        return True

    # the walk itself

    def run(self) -> dict:
        """The walk, with check D-1 (model_text) listing what it sees instead of raising: model text that reaches the person without a label is a finding."""
        mode, seen = model_text._MODE, len(model_text.LEAKS)
        model_text.enable('collect')
        try:
            self._run()
        finally:
            self.leaks = model_text.LEAKS[seen:]
            del model_text.LEAKS[seen:]   # reported by the walk, not raised by it
            model_text.enable(mode)
        return self.report()

    def _run(self) -> None:
        data_dir = Path(tempfile.mkdtemp(prefix='data-', dir=self.out))
        self.data_dir = data_dir
        shots = self.out / 'shots'
        shots.mkdir(parents=True, exist_ok=True)
        with service(data_dir, self.gateway, PAGE_DIR if self.use_browser else None) as base:
            self.base = base
            self.browser = Browser(base, shots) if self.use_browser else None
            self.me = Api(base, self)          # what the person does when the page cannot (or there is no page): counted
            self.probe = Api(base)             # what the walk reads to check a step: not counted
            try:
                self.path()
            except Exception as exc:   # the walk stops here; the report says where and why
                self.notes.append(f'The walk stopped after step {len(self.steps)}: {type(exc).__name__}: {exc}')
            finally:
                if self.browser:
                    self.browser.close()

    def path(self):
        # 1. the first admin and sign-in
        with self.at(1, 'open_app', 'Open the app on the fresh service'):
            if not self.ui(('goto', {'path': '/?lang=en'})):
                self.me.get('/api/auth/me')
        with self.at(1, 'make_admin', 'Make the first admin at the terminal (python -m ontology_poc_generator.accounts create-admin)') as s:
            s['terminal'] += 1
            conn = open_workspace(self.data_dir / 'workspace.sqlite')
            try:
                accounts.create_user(conn, ADMIN[0], ADMIN[0], 'admin', ADMIN[1], 'host', must_change=False)   # what create-admin does after its prompts
            finally:
                conn.close()
            for zh in ('的密码（至少', '已建好管理员'):   # its prompts and its reply are in Chinese only
                found = locate(zh)
                s['walls'].append({'step': 'make_admin', 'kind': 'setup', 'shown': 'terminal', 'status': None, 'route': 'accounts create-admin',
                                   'en': None, 'zh': _literal(found['where']), 'where': found['where'], 'explained': True})
        with self.at(1, 'sign_in', 'Sign in as the first admin'):
            if not self.ui(('goto', {'path': '/?lang=en'}), ('fill', {'label': ui_text('auth.login.username'), 'value': ADMIN[0]}),
                           ('fill', {'label': ui_text('auth.login.password'), 'value': ADMIN[1]}),
                           ('click', {'role': 'button', 'name': ui_text('auth.login.submit'), 'exact': True}),
                           ('wait', {'role': 'link', 'name': ui_text('nav.cases'), 'timeout': 10000})):
                self.me.post('/api/auth/login', {'username': ADMIN[0], 'password': ADMIN[1]})
            self.probe.post('/api/auth/login', {'username': ADMIN[0], 'password': ADMIN[1]})
            if self.browser:   # the person is signed in on the page; what the walk does for them when the page cannot is done in their name, uncounted here
                self.me.cookie = self.probe.cookie
            two = self.probe.get('/api/settings')[1].get('two_person', {})
            self.notes.append(f'Two-person confirmation: enabled {two.get("enabled")}, active {two.get("active")} with {two.get("builders")} builder(s).')
            if two.get('enabled') and not two.get('active'):
                said = ui_text('documents.upload.done')
                self.notes.append(f'The admin alone confirms everything here, yet the upload line says "{said}" ({locate(said)["where"]}).')

        # 2. the requirements document and a CSV
        with self.at(2, 'upload_document', f'Upload the requirements document ({SPEC})'):
            self.ui(('goto', {'path': '/?lang=en#/documents'}), ('upload', {'label': ui_text('documents.upload.file'), 'files': [str(FIXTURE / SPEC)]}),
                    ('click', {'role': 'button', 'name': ui_text('documents.upload.send'), 'exact': True}), ('idle', {}))
            if not self.until(self.document):
                self.me.post('/api/workspace/documents/upload', part(SPEC))
            self.doc = self.document()
        with self.at(2, 'upload_csv', f'Upload the CSV of terms ({TERMS})'):
            self.upload_dataset(TERMS)

        # the question right away, as a new person would ask it
        with self.at(4, 'ask_first', 'Ask the question right after the upload'):
            self.ask()

        # 3. terms and rules, proposed and confirmed
        with self.at(3, 'confirm_document', 'Confirm the document'):
            self.ui(('goto', {'path': f'/?lang=en#/documents/{quote(self.doc["id"], safe="")}'}),
                    ('click', {'role': 'button', 'name': ui_text('documents.confirm'), 'exact': True}), ('idle', {}))
            if not self.until(lambda: self.document()['state'] == 'confirmed'):
                self.confirm_as_needed('/api/workspace/documents/confirm', lambda: {'id': self.doc['id'], 'version': self.document()['version']})
            self.doc = self.document()
        with self.at(4, 'ask_before_types', 'Ask again once the document is confirmed, before any object type'):
            self.ask()
            self.step['result']['types'] = len(self.types())
        with self.at(3, 'propose_terms', 'Let the product propose object types (terms) from the CSV'):
            self.ui(('goto', {'path': '/?lang=en#/types'}), ('click', {'role': 'button', 'name': ui_text('types.list.suggest'), 'exact': True}),
                    ('check', {'role': 'checkbox', 'name': TERMS.rsplit('.', 1)[0], 'within': 'dialog'}),
                    ('click', {'role': 'button', 'name': ui_text('types.suggest.start'), 'exact': True, 'within': 'dialog'}),
                    ('wait', {'role': 'button', 'name': ui_text('common.close'), 'exact': True, 'within': 'dialog', 'timeout': 30000}),
                    ('click', {'role': 'button', 'name': ui_text('common.close'), 'exact': True, 'within': 'dialog'}))
            if not self.until(self.types):
                self.me.post('/api/workspace/types/suggest', {'datasets': [TERMS.rsplit('.', 1)[0]]})
        with self.at(3, 'confirm_terms', f'Confirm the proposed type "{VOCABULARY}"'):
            self.ui(('goto', {'path': f'/?lang=en#/types/{VOCABULARY}'}), ('click', {'role': 'button', 'name': ui_text('types.page.confirm'), 'exact': True}),
                    ('idle', {}))
            if not self.until(lambda: self.type_state() == 'confirmed'):
                self.confirm_as_needed('/api/workspace/types/confirm', lambda: self.type_confirmation())
        with self.at(3, 'draft_rules', f'Draft rule items with AI, picking the vocabulary type "{VOCABULARY}" from the list'):
            self.draft_rules(vocabulary=VOCABULARY)
        with self.at(3, 'confirm_rules', 'Confirm the drafted rule items'):
            waiting = lambda: [i for i in self.rule_items() if i['state'] != 'confirmed']
            if self.ui(('goto', {'path': f'/?lang=en#/documents/{quote(self.doc["id"], safe="")}'}),
                       ('click', {'role': 'tab', 'name': ui_text('documents.tab.rules'), 'exact': True})):
                for _ in range(len(waiting())):
                    left = len(waiting())
                    if not self.ui(('click', {'css': '.ri-confirm button'})) or not self.until(lambda: len(waiting()) < left):
                        break
            for item in waiting():
                self.confirm_as_needed('/api/workspace/rule-items/confirm', lambda item=item: self.item_confirmation(item['id']))

        # 4. the first cited answer
        with self.at(4, 'ask_again', 'Ask the question again'):
            self.ask()

        # 5. cases and their export
        with self.at(5, 'draft_cases_first', 'Draft cases with AI from the document (no executed records yet)'):
            if not self.ui(('goto', {'path': '/?lang=en#/cases'}), ('select', {'label': ui_text('cases.run.document'), 'option': self.doc['id']})):
                self.me.post('/api/workspace/case-sets/draft', {'document': self.doc['id'], 'records': ''})
            elif self.browser.do('count', role='button', name=ui_text('cases.draft.button'), exact=True, disabled=True)['count']:
                plan = ui_text('cases.draft.plan')   # the button stays off until records are picked: the only word for it is this line
                found = locate(plan)
                self.step['walls'].append({'step': self.step['name'], 'kind': 'setup', 'shown': 'screen', 'status': None, 'route': None,
                                           'en': plan, 'zh': found['zh'], 'where': found['where'], 'explained': True})
        with self.at(5, 'upload_records', f'Upload executed records ({RUNS})'):
            self.upload_dataset(RUNS)
        with self.at(5, 'draft_cases', 'Draft cases with AI from the document and the records'):
            self.ui(('goto', {'path': '/?lang=en#/cases'}), ('select', {'label': ui_text('cases.run.document'), 'option': self.doc['id']}),
                    ('select', {'label': ui_text('cases.run.records'), 'option': RUNS.rsplit('.', 1)[0]}),
                    ('click', {'role': 'button', 'name': ui_text('cases.draft.button'), 'exact': True}),
                    ('wait', {'text': ui_text('cases.set.title').split('{')[0].strip() or 'AI-001', 'timeout': 30000}))
            if not self.until(self.case_set, 30):
                self.me.post('/api/workspace/case-sets/draft', {'document': self.doc['id'], 'records': RUNS.rsplit('.', 1)[0]})
            made = self.case_set()
            self.step['result'] = {'dataset': made and made['dataset'], 'cases': made and len(made['cases'])}
        with self.at(5, 'export_cases', 'Export the drafted cases (plain CSV)'):
            made = self.case_set()
            if made:
                self.export_cases(made['dataset'])

    # one step's helpers

    def until(self, check, seconds: float = 15.0):
        """check() once without a page; with one, until it is true or `seconds` pass (what the page sent may still be on its way)."""
        end = time.monotonic() + (seconds if self.browser else 0)
        while True:
            got = check()
            if got or time.monotonic() >= end:
                return got
            time.sleep(0.1)

    def document(self) -> dict | None:
        docs = self.probe.get('/api/workspace/documents')[1].get('documents', [])
        return next((d for d in docs if d['name'] == SPEC), None)

    def types(self) -> list:
        return self.probe.get('/api/workspace/types')[1].get('types', [])

    def type_state(self):
        return next((t['state'] for t in self.types() if t['id'] == VOCABULARY), None)

    def type_confirmation(self) -> dict:
        page = self.probe.get(f'/api/workspace/types/{VOCABULARY}')[1]
        return {'id': VOCABULARY, 'version': page['version'], 'seen': page['seen']}

    def rule_items(self) -> list:
        return self.probe.get(f'/api/workspace/rule-items?document={quote(self.doc["id"], safe="")}')[1].get('items', [])

    def item_confirmation(self, item_id) -> dict:
        item = self.probe.get(f'/api/workspace/rule-items/{quote(item_id, safe="")}')[1]
        return {'id': item_id, 'version': item['version'], 'answered': [q['key'] for q in item['questions'] if q['kind'] == 'near_miss']}

    def case_set(self) -> dict | None:
        return self.probe.get(f'/api/workspace/case-sets?document={quote(self.doc["id"], safe="")}')[1].get('set')

    def upload_dataset(self, name: str):
        dataset = name.rsplit('.', 1)[0]
        self.ui(('goto', {'path': '/?lang=en#/datasets'}), ('click', {'role': 'button', 'name': ui_text('data.list.upload'), 'exact': True}),
                ('upload', {'css': 'input[type=file]', 'within': 'dialog', 'files': [str(FIXTURE / name)]}),
                ('click', {'role': 'button', 'name': ui_text('data.upl.submit'), 'exact': True, 'within': 'dialog'}),
                ('click', {'role': 'button', 'name': ui_text('data.upl.done'), 'exact': True, 'within': 'dialog'}))
        if not self.until(lambda: any(d['name'] == dataset for d in self.probe.get('/api/workspace/datasets')[1].get('datasets', []))):
            self.me.post('/api/workspace/datasets/upload', {'files': [part(name)]})

    def confirm_as_needed(self, route: str, payload):
        """Confirm as the admin; when two-person confirmation refuses that, as a second invented builder the admin makes."""
        status, _ = self.me.post(route, payload())
        if status == 403:
            self.second_person()
            self.second.post(route, payload())

    def second_person(self):
        if getattr(self, 'second', None):
            return
        self.notes.append('A second person was needed: the admin made the builder "reviewer" to confirm.')
        self.me.post('/api/users', {'username': SECOND[0], 'display_name': 'Reviewer', 'role': 'builder', 'password': 'first password 1'})
        self.second = Api(self.base, self)
        self.second.post('/api/auth/login', {'username': SECOND[0], 'password': 'first password 1'})
        self.second.post('/api/auth/password', {'current': 'first password 1', 'new': SECOND[1]})

    def ask(self):
        before = self.answers()
        typed = self.ui(('goto', {'path': '/?lang=en#/qa'}), ('fill', {'role': 'textbox', 'name': ui_text('ask.input.aria'), 'exact': True, 'value': QUESTION}),
                        ('click', {'role': 'button', 'name': ui_text('ask.chat.composer.send'), 'exact': True}))
        now = before
        for _ in range(300 if typed else 0):   # the page waits for the answer; so does the walk, up to 30 s
            now = self.answers()
            if len(now) > len(before):
                break
            time.sleep(0.1)
        if typed and len(now) > len(before):
            self.browser.do('idle')
            got = self.probe.get(f'/api/workspace/ask/{now[0]["id"]}')[1]
        else:
            got = self.me.post('/api/workspace/ask', {'question': QUESTION})[1]
        quotes = (got.get('documents') or {}).get('quotes') or []
        self.step['result'] = {'status': got.get('status'), 'quote': quotes[0]['quote'] if quotes else None, 'document': quotes[0]['document'] if quotes else None}
        if got.get('status') == 'from_documents' and quotes and self.answer is None:
            self.answer, self.answered_at = self.step['result'], self.step['name']

    def answers(self) -> list:
        history = self.probe.get('/api/workspace/ask')[1].get('history') or []
        return sorted(history, key=lambda a: -int(a.get('id') or 0))

    def draft_rules(self, vocabulary: str):
        """The form's vocabulary is a pick list of the confirmed vocabulary types (GET /api/workspace/rule-items/vocabularies): `vocabulary` is picked from
        it. When the list does not offer it, that is a wall, and the name is typed instead (the form's last choice; the API's vocabulary field)."""
        offered = [v['vocabulary'] for v in self.probe.get('/api/workspace/rule-items/vocabularies')[1].get('vocabularies', [])]
        if vocabulary not in offered:
            self.wall(f'The vocabulary type "{vocabulary}" is not offered in the list ({", ".join(offered) or "empty"})', setup=True, shown='screen')
        before = len(self.rule_items())
        drafted = lambda: len(self.rule_items()) > before
        page = f'/?lang=en#/documents/{quote(self.doc["id"], safe="")}'
        button = ('click', {'role': 'button', 'name': ui_text('documents.draft.button'), 'exact': True})
        done = self.ui(('goto', {'path': page}), ('click', {'role': 'tab', 'name': ui_text('documents.tab.rules'), 'exact': True}))
        if done and not self.browser.do('count', label=ui_text('documents.draft.clauses'))['count']:
            done = self.ui(button)   # the form opens behind the same words as its own button
        pick = [('select', {'label': ui_text('documents.draft.vocabulary'), 'exact': True, 'option': vocabulary})] if vocabulary in offered else [
            ('select', {'label': ui_text('documents.draft.vocabulary'), 'exact': True, 'option': ui_text('documents.draft.vocabularyTyped')}),
            ('fill', {'label': ui_text('documents.draft.vocabularyName'), 'value': vocabulary})]
        done = done and self.ui(('fill', {'label': ui_text('documents.draft.clauses'), 'value': CLAUSES}), *pick, button)
        if done:
            self.until(lambda: drafted() or self.browser.do('count', css='form [role="alert"], form .error')['count'] > 0)
        else:
            payload = {'document': self.doc['id'], 'clauses': [c.strip() for c in CLAUSES.split(',')]}
            if vocabulary:
                payload['vocabulary'] = vocabulary
            self.me.get('/api/workspace/rule-items/vocabularies')   # what the form loads for its pick list
            self.me.post('/api/workspace/rule-items/draft', payload)
        self.step['result'] = {'drafted': len(self.rule_items()) - before, 'offered': offered}

    def export_cases(self, dataset: str):
        target, served = self.out / f'{dataset}.csv', None
        if self.ui(('goto', {'path': f'/?lang=en#/datasets/{quote(dataset, safe="")}/preview'})):
            try:
                got = self.browser.do('download', role='link', name=ui_text('data.preview.download'), exact=True)
                shutil.copyfile(got['file'], target)
                served = got.get('name')
            except BrowserMiss as exc:
                self.step['gaps'].append(str(exc))
        if not target.is_file():
            status, body = self.me.get(f'/api/workspace/datasets/{quote(dataset, safe="")}?format=csv', raw=True)
            if status == 200:
                target.write_bytes(body)
                served = unquote(self.me.headers.get('Content-Disposition', '').split("''", 1)[-1]) or None
        self.probe.get(f'/api/workspace/datasets/{quote(dataset, safe="")}?format=csv', raw=True)   # the headers that go with the file: not counted
        label = {'file_name': served, 'header': self.probe.headers.get(DRAFTED_HEADER)}
        self.notes.append(f'{ui_text("nav.cases")} has no export: the drafted cases are downloaded from Datasets, {dataset}, '
                          f'"{ui_text("data.preview.download")}" ({locate(ui_text("data.preview.download"))["where"]}).')
        if target.is_file():
            rows = target.read_text(encoding='utf-8-sig').strip().splitlines()
            self.export = {'file': str(target), 'dataset': dataset, 'rows': len(rows) - 1, 'template': CASE_TEMPLATE, 'labelled': label}
            if not (label['header'] and 'AI-drafted' in (label['file_name'] or '')):   # the cases are the model's words: a download that does not say so is a finding
                self.notes.append(f'The drafted cases\' download does not say they are the model\'s: file name {label["file_name"]!r}, {DRAFTED_HEADER} {label["header"]!r}.')
            self.step['result'] = dict(self.export)

    # the report

    def report(self) -> dict:
        walls = [w for s in self.steps for w in s['walls']]
        reached = {'first_cited_answer': self.answer is not None, 'export': self.export is not None}
        upto = {'first_cited_answer': self.answered_at or 'ask_again', 'export': 'export_cases'}
        totals = {}
        for goal, last in upto.items():
            n = next((s['n'] for s in self.steps if s['name'] == last), len(self.steps))
            part_ = [s for s in self.steps if s['n'] <= n]
            totals[goal] = {k: sum(s[k] for s in part_) for k in ('pages', 'clicks', 'terminal', 'api')}
            totals[goal]['steps'] = len(part_)
            totals[goal]['person'] = totals[goal]['pages'] + totals[goal]['clicks'] + totals[goal]['terminal']
            totals[goal]['seconds'] = round(sum(s['seconds'] for s in part_), 3)
            totals[goal]['walls'] = sum(len(s['walls']) for s in part_)
        out = {'out': str(self.out), 'data_dir': str(self.data_dir), 'mode': {'browser': bool(self.use_browser), 'model': self.model_name},
               'question': QUESTION, 'reached': reached, 'totals': totals, 'steps': self.steps, 'walls': walls, 'answer': self.answer,
               'export': self.export, 'quiet': self.quiet, 'notes': self.notes, 'model_text_leaks': self.leaks,
               'model_calls': dict(getattr(self.gateway, 'calls', {}))}
        (self.out / 'first-hour-walk.json').write_text(json.dumps(out, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
        (self.out / 'first-hour-walk.md').write_text(markdown(out), encoding='utf-8')
        return out


def _literal(where: str | None) -> str | None:
    """The string literal on a source line (what a terminal prompt prints), placeholders as written."""
    if not where:
        return None
    path, n = where.rsplit(':', 1)
    line = _lines(ROOT / path)[int(n) - 1]
    m = re.search(r"""f?(['"])((?:\\.|(?!\1).)*[\u3400-\u9fff](?:\\.|(?!\1).)*)\1""", line)
    return m.group(2) if m else line.strip()


def _cell(text) -> str:
    return '' if text is None else str(text).replace('|', '\\|').replace('\n', ' ')


def markdown(r: dict) -> str:
    mode = ('headless page walk' if r['mode']['browser'] else 'API walk (no page)') + f', model: {r["mode"]["model"]}'
    lines = ['# First-hour walk', '', f'Mode: {mode}. Question: "{r["question"]}".', '',
             '## Totals', '', '| Goal | Reached | Steps | Pages | Clicks | Terminal | Person total | API calls | Seconds | Walls |', '|---|---|---|---|---|---|---|---|---|---|']
    for goal, label in (('first_cited_answer', 'first cited answer'), ('export', 'export of drafted cases')):
        t = r['totals'][goal]
        lines.append(f'| {label} | {"yes" if r["reached"][goal] else "NO"} | {t["steps"]} | {t["pages"]} | {t["clicks"]} | {t["terminal"]} | {t["person"]} | {t["api"]} | {t["seconds"]} | {t["walls"]} |')
    lines += ['', 'Person total = pages + clicks + terminal commands. In an API walk there are no pages or clicks: each API call stands for the action.', '',
              '## Steps', '', '| # | Phase | Step | Pages | Clicks | Terminal | API | Seconds | Walls | Screenshot |', '|---|---|---|---|---|---|---|---|---|---|']
    for s in r['steps']:
        shot = Path(s['shot']).name if s['shot'] else ''
        lines.append(f'| {s["n"]} | {s["phase"]} | {_cell(s["did"])} | {s["pages"]} | {s["clicks"]} | {s["terminal"]} | {s["api"]} | {s["seconds"]} | {len(s["walls"])} | {shot} |')
    lines += ['', '## Walls', '', 'Every refusal, unexplained error or set-up wall the person met, with the place that produces it. Not fixed here: findings for the Leader.', '',
              '| Step | Kind | Shown | Status | Route | English | Chinese | Where |', '|---|---|---|---|---|---|---|---|']
    for w in r['walls']:
        en = w['en'] if w['en'] is not None else '(none: shown in Chinese only)' if w['zh'] else ''
        lines.append(f'| {w["step"]} | {w["kind"]}{"" if w["explained"] else " (unexplained)"} | {w["shown"]} | {_cell(w["status"])} | {_cell(w["route"])} | {_cell(en)} | {_cell(w["zh"])} | {_cell(w["where"])} |')
    gaps = [(s['name'], g) for s in r['steps'] for g in s['gaps']]
    if gaps:
        lines += ['', '## Walk gaps', '', 'Controls the walk could not find on the page; it did those steps through the API instead.', '']
        lines += [f'- {name}: {_cell(g)}' for name, g in gaps]
    if r['model_text_leaks']:
        lines += ['', '## Model text without a label (check D-1)', '',
                  'What the model wrote reached the person on a path model_text.ALLOWED does not name and with no label: the check lists it here instead of raising.', '']
        lines += [f'- {_cell(leak)}' for leak in r['model_text_leaks']]
    if r['quiet']:
        lines += ['', '## Quiet failures', '', 'Requests the page made that failed without showing anything.', '']
        lines += [f'- {q["step"]}: {q["method"]} {q["path"]} {q["status"]} {_cell(q.get("said"))}' for q in r['quiet']]
    lines += ['', '## Notes', '']
    lines += [f'- {n}' for n in r['notes']]
    if r['answer']:
        lines.append(f'- First cited answer quotes {r["answer"]["document"]}: "{r["answer"]["quote"]}"')
    if r['export']:
        said = r['export'].get('labelled') or {}
        lines.append(f'- Export: {r["export"]["rows"]} cases from dataset {r["export"]["dataset"]}, plain CSV (no case template on main), file name '
                     f'{said.get("file_name")!r}, {DRAFTED_HEADER}: {said.get("header")!r}.')
    lines.append(f'- Model calls: {json.dumps(r["model_calls"])}')
    return '\n'.join(lines) + '\n'


def walk(out: Path, browser: bool = True, live: bool = False) -> dict:
    """Walk once into `out` (made when missing) and return the report."""
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    if live:
        gateway, name = ontology_server.gateway_from_env(), 'live'
        if gateway is None:
            raise SystemExit('--live needs a model key in the environment (DEEPSEEK_API_KEY or OPENROUTER_API_KEY); without --live the recorded model needs none')
    else:
        gateway, name = RecordedModel(), 'recorded'
    return Walk(out, browser, gateway, name).run()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--out', type=Path, default=ROOT / 'output' / 'first-hour-walk', help='where the reports, screenshots, export and data folder go')
    parser.add_argument('--no-browser', action='store_true', help='the API walk alone, without the headless page')
    parser.add_argument('--live', action='store_true', help='ask the real model set in the environment instead of the recorded replies')
    args = parser.parse_args(argv)
    browser = not args.no_browser
    if browser:
        missing = browser_missing()
        if missing:
            print(f'No page walk: {missing}. Walking the API alone.', file=sys.stderr)
            browser = False
    if args.live and ontology_server.gateway_from_env() is None:
        raise SystemExit('--live needs a model key in the environment (DEEPSEEK_API_KEY or OPENROUTER_API_KEY); without --live the recorded model needs none')
    report = walk(args.out, browser=browser, live=args.live)
    for goal in ('first_cited_answer', 'export'):
        t = report['totals'][goal]
        print(f'{goal}: {"reached" if report["reached"][goal] else "NOT reached"} in {t["steps"]} steps '
              f'({t["pages"]} pages, {t["clicks"]} clicks, {t["terminal"]} terminal, {t["api"]} API calls), {t["walls"]} walls')
    unexplained = [w for w in report['walls'] if not w['explained']]
    print(f'Unexplained failures: {len(unexplained)}; model text without a label: {len(report["model_text_leaks"])}')
    print(f'Report: {report["out"]}/first-hour-walk.md')
    return 0 if all(report['reached'].values()) else 1


if __name__ == '__main__':
    sys.exit(main())
