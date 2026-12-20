"""Local-only upload API: a business file in, a verified company ontology and its evaluation out."""
from ontology_poc_generator.lang import tr
import argparse
import base64
import binascii
from collections import OrderedDict
from contextlib import closing, nullcontext
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import hashlib
import json
import math
import mimetypes
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import socket
import sqlite3
import sys
import threading
import time
import traceback
from urllib.parse import parse_qs, unquote, urlsplit
import uuid

from ontology_poc_generator.company_documents import DOCUMENT_SUFFIXES, build_and_evaluate_document, load_document_file
from ontology_poc_generator.org_documents import build_and_evaluate_org, org_mermaid
from ontology_poc_generator.company_ontology import build_and_evaluate, build_company_ontology
from ontology_poc_generator.code_meanings import check_enum, code_columns, draft_meanings, meanings_of, merge_enum
from ontology_poc_generator.answer_checks import choose_rows, definition_catalog, definition_check, filter_conditions, refusal, upstream_problems, with_upstream
from ontology_poc_generator.accounts import two_person
from ontology_poc_generator.actor import set_actor
from ontology_poc_generator.reader_rows import act_as
from ontology_poc_generator.named_views import StaleProposal, proposed_views, compiled_views, definitions_signature, drop_views_except, name_views, read_views, save_definition, sync_views, table_columns, view_anchor_now, view_rowids, views_of_run
from ontology_poc_generator.pipelines import PREVIEW_SECONDS, ROW_CAP, RUN_SECONDS, deadline, run_pipeline, workspace_datasets, workspace_views
from ontology_poc_generator.anchors import check_code, check_relation, check_view, code_anchor, relation_anchor, review_items, view_anchor, stored as stored_anchors, waiting as waiting_change
from ontology_poc_generator.repeated_keys import check_rule, repeated_keys, settled_by_latest, unmet
from ontology_poc_generator.workspace_store import (
    RowCountMismatch, SelfConfirmation, check_bundle, describes_rows, element_contents, element_ids, element_rejected, element_rows, element_state_writes, log_write, open_workspace, open_workspace_readonly, set_element_states, store_anchors)
from ontology_poc_generator.company_sources import DEFAULT_PURPOSE, MAX_BYTES, TABLE_SUFFIXES, SourceFileError, load_table_file, load_table_files
from ontology_poc_generator.model_gateway import OpenAICompatibleGateway, model_missing
from ontology_poc_generator.model_preview import model_preview
from ontology_poc_generator.agent_harness import LoggedGateway, blocked_code, calls_here
from ontology_poc_generator import heavy_work, model_text, schema_version
from ontology_poc_generator.name_variants import propose_name_variants
from ontology_poc_generator.object_rows import find_instances, neighbourhood, object_rows
from ontology_poc_generator.review_stack import check_mode, relation_band
from ontology_poc_generator.open_items import check_answers, code_meaning_items, linked_cells, open_items, split_answers, with_replies
from ontology_poc_generator.ontology_card import NO_CARD, build_card, check_cells, live_cells, with_changes
from ontology_poc_generator.public_ontology import build_graph, normalize_proposal
from ontology_poc_generator.relation_suggestions import suggest_relations
from ontology_poc_generator.rule_discovery import check_rules, discover_rules
from ontology_poc_generator.versions import version_diff
from ontology_poc_generator.field_descriptions import MAX_DESCRIPTION, MAX_LABEL, draft_descriptions
from ontology_poc_generator.handover_form import handover_form
from ontology_poc_generator.ttl_export import ttl_files
import io
import zipfile
from urllib.parse import quote as url_quote
from ontology_poc_generator.ontology_acceptance import check_acceptance, parse_acceptance, record_confirmed
from ontology_poc_generator.ontology_compare import ReferenceFileError, compare_ontologies, parse_reference
from ontology_poc_generator.ontology_confirm import confirmed_reference, element_changes, prefill_from_reference, without_wrong
from ontology_poc_generator.ontology_library import import_definition, library_catalogue, library_definition
from ontology_poc_generator.ontology_reference import compare_definition, local_schema, run_fingerprint, stale_reasons
from ontology_poc_generator.ontology_questions import QUESTION_PROMPT_VERSION, answer_query, ask_questions
from ontology_poc_generator import ask_threads, assistant_history, case_check, case_drafter, case_reach, case_template, change_walk, cited_rules, document_answers, question_queue, rule_drafter, rule_items
from ontology_poc_generator import agent_access, agent_profiles, agent_requests, ask_steps, ask_tasks, outside_mcp, profile_links, skill_import
from ontology_poc_generator import action_batches, api_v1
from ontology_poc_generator import audit_log, memory_items, model_choice, model_export, model_ledger, model_limits, model_page, published_functions, rights, skill_library, type_groups
from ontology_poc_generator import measures, shared_definitions
from ontology_poc_generator.workspace_questions import WRITES as ASK_WRITES, WRITES_REFUSED as ASK_WRITES_REFUSED, QaRefused, ask as ask_workspace, query_as_text, run_text as run_query_text, history as question_history, reopen as reopen_question, scope_line, tally as question_tally
from ontology_poc_generator.public_ontology import MAX_MODELER_ATTEMPTS
from ontology_poc_generator.derived_measures import parse_derived
from ontology_poc_generator import ai_properties
from ontology_poc_generator.ontology_stability import STABILITY_RUNS, stability_of
from ontology_poc_generator.recognition import model_failure_text
from ontology_poc_generator.relation_checks import unmatched_answer, with_relation_gaps
from ontology_poc_generator.auth_http import DEFAULT_FEEDBACK_URL, LOOPBACK, SETUP_TTL, Gate, feedback_url
from ontology_poc_generator.dataset_readers import dataset_readers
from ontology_poc_generator.upload_preview import moved_by_upload
from ontology_poc_generator import dbt_import
from ontology_poc_generator import downloads
from ontology_poc_generator.access import TOKEN_REFUSED_GETS
from ontology_poc_generator.workspace_datasets import XLSX_TYPE, OwnRefused, PreviewTooLarge, StageRefused, UploadRefused, dataset_csv, dataset_detail, dataset_xlsx, confirm_own, delete_dataset, download_headers, list_datasets, own_words, plain_name, prepare as prepare_upload, release as release_upload, heavy as heavy_upload, stage_file, discard_staged, upload as upload_datasets, xlsx_changes
from ontology_poc_generator.workspace_tasks import list_tasks
from ontology_poc_generator import notice_email
from ontology_poc_generator.sources_http import schedules_get, schedules_post, sources_get, sources_post
from ontology_poc_generator.workspace_schedules import schedule_loop, tick as schedule_tick
from ontology_poc_generator.workspace_sources import interrupted_runs
from ontology_poc_generator import import_staging
from ontology_poc_generator.object_types import TypeRefused, _type_row, confirm_element, create_type, element_row, hidden_type_count, key_preview, list_types, propose_meanings, settle_rules, type_detail, type_log, type_page, type_id, type_objects, update_type, whole_type_row
from ontology_poc_generator.object_type_suggest import suggest_types
from ontology_poc_generator.type_meaning_draft import draft_type_meanings
from ontology_poc_generator.pipeline_llm import LlmService
from ontology_poc_generator.workspace_ai import draft as ai_draft, explain_steps as ai_explain, parse as ai_parse
from ontology_poc_generator.workspace_llm import clear_cache as llm_clear_cache, label as llm_label, review_rerun as llm_review_rerun, state as llm_state, trial as llm_trial
from ontology_poc_generator import pipeline_python
from ontology_poc_generator import readiness
from ontology_poc_generator.workspace_pipelines import (
    python_drift,
    check_expression, columns_at as pipeline_columns, confirm_pipeline, create_pipeline, format_guess, summary as pipeline_summary, list_pipelines, options as pipeline_options, pipeline_detail, pipeline_log, pipeline_versions,
    preview as pipeline_preview, review as pipeline_review, run_detail, run_list, fill_answers as fill_pipeline_answers, run_now as run_pipeline_now, trial_expression, update_pipeline)
from ontology_poc_generator.object_actions import (
    action_detail, action_form, confirm_action, create_action, decide as decide_record, list_actions, submit as submit_action, undo as undo_record, update_action, withdraw as withdraw_record)
from ontology_poc_generator import writeback
from ontology_poc_generator.derived_properties import time_limit as derived_time_limit, check_expression as check_derived_expression, confirm_derived, create_derived, derived_form, derived_log, derived_shape, list_derived, trial_payload, update_derived
from ontology_poc_generator.object_views import confirm_view, create_view, list_views, update_view, view_form, view_id
from ontology_poc_generator.notices import list_notices, mark_read, set_notify
from ontology_poc_generator import notices
from ontology_poc_generator.row_rules import RuleRefused, set_rules
from ontology_poc_generator.object_relations import (
    confirm_relation, create_relation, link_datasets, list_relations, preview_relation, relation_columns, relation_detail, relation_log, update_relation)
from ontology_poc_generator.ontology_graph import lineage_graph, relation_graph, type_uses
from ontology_poc_generator.batch_confirm import confirm_group, group_detail, queue_with_groups
from ontology_poc_generator.review_queue import confirm_item, send_back
from ontology_poc_generator import ask_budget, ask_schedules, board_chat, board_drafter, lang, needed_questions, report_templates, use_layer, workspace_questions
from ontology_poc_generator.dashboards import DashboardRefused
from ontology_poc_generator.type_access import AccessRefused, access_table, dataset_hidden, hidden_columns, set_access, set_column_access, set_values_hidden

ROOT = Path(__file__).resolve().parents[2]
KEPT_VIEW_CONTEXTS = 6   # runs whose views, row counts and graphs built from them are kept until a definition changes
KEPT_RUNS_IN_MEMORY = 8   # runs whose rows and graph stay in memory; the least recently used is dropped and read again when asked for
MAX_BODY = MAX_BYTES * 4 // 3 + 4096  # base64 grows the file by a third, plus the JSON around it
DRAIN_BYTES = 64 * 1024 * 1024   # the most of a refused request's body read and thrown away, so its client reads the refusal (drain)
DRAIN_SECONDS = 5   # how long each read of such a body waits: a client that stopped sending is not waited for longer
USE_BODY = 64 * 1024  # what the explorer, board and agent routes read: a query or a board is a few kilobytes
LIVE_BODY = 512 * 1024   # a live skill's pins (agent_access.MAX_PINS of them, each an id, a name and versions)
RULE_ITEMS = '/api/workspace/rule-items'   # rule items (rule_items): read, propose, confirm
PROFILES = '/api/workspace/profiles'   # agent profiles (agent_profiles): read, propose, edit, confirm
AGENT_REQUESTS = '/api/workspace/agent-requests'   # agents' action requests and the log of every call (agent_requests)
MCP_SERVERS = '/api/workspace/mcp-servers'   # outside MCP servers (outside_mcp): list and read; register, change, delete, test (an admin at the page)
OUTSIDE_CALLS = '/api/workspace/outside-calls'   # the log of outside tool calls (outside_mcp)
MODEL = '/api/workspace/model'   # the Model page (model_page): an admin's, never a token's
AUDIT = '/api/workspace/audit'   # the workspace log, its CSV export and its chain check (audit_log)
PROFILE_LINKS = '/api/workspace/profile-links'   # agent links (profile_links): list, publish or extend, revoke
CHANGE_WALK = '/api/workspace/change-walk'   # a requirement document's new version, clause by clause (change_walk): the walk, its history, a preview
CASE_CHECK = '/api/workspace/case-check'   # a case set made elsewhere, held against a document's rule items (case_check): the last run, and a new run
CASE_SETS = '/api/workspace/case-sets'   # case sets the model drafted (case_drafter): the last one, and a new draft
CASE_SET_HISTORY, CASE_SET_CHOICES, CASE_SET_EXPORT = CASE_SETS + '/history', CASE_SETS + '/choices', CASE_SETS + '/export'   # past sets, a draft's picks, a set in a lab's template
CASE_TEMPLATES = '/api/workspace/case-templates'   # a lab's Excel template for drafted case sets, its column mapping a confirmed convention (case_template)
CHANGE_REACH = CASE_CHECK + '/change-reach'   # which cases of a set a document's new version affects (case_reach)
QUESTIONS = '/api/workspace/questions-queue'   # the judgement calls to rule on (question_queue): the list, and a ruling
TYPE_GROUPS = '/api/workspace/type-groups'   # groups on object types (type_groups): the list as the reader sees it; a group set, moved, renamed
MEASURES = '/api/workspace/measures'   # confirmed measures (measures): the list and one; put forward, edit, confirm, delete
SHARED = '/api/workspace/shared'   # value types and shared properties (shared_definitions): the list and one; put forward, edit, confirm, delete, the reach of an edit
EDITORS = '/api/workspace/editors'   # who may edit an asset, and setting its edit list or owner (rights)
MEMORY = '/api/workspace/memory'   # memory items, their conflict queue and change log, and each person's switch (memory_items)
SKILLS = '/api/workspace/skills'   # the skill library and its scripts (skill_library): the list, one, a run record; write, edit, confirm, run, decide
FUNCTIONS = '/api/workspace/functions'   # published functions (published_functions): the list, one, a run record; write, edit, try, publish, call, re-run
LOGGED_WRITES = {'/api/ontology/acceptance': 'acceptance', '/api/ontology/rules': 'rules', '/api/ontology/form': 'form', '/api/ontology/derived': 'derived',
                 '/api/ontology/reference/confirm': 'reference', '/api/ontology/card': 'card'}   # library/import only reads a file and keeps nothing
SECURITY_HEADERS = (('X-Content-Type-Options', 'nosniff'), ('Referrer-Policy', 'no-referrer'),
                    ('Content-Security-Policy', "default-src 'none'; frame-ancestors 'none'"))   # the service answers JSON and downloads, never a page
PAGE_CSP = "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"   # for the built page only
API_PREFIX = '/' + 'api' + '/'   # everything under it is the service; the page's files are served only outside it
MAX_BULK = 200   # relations approved in one request: far above what a run has
READINESS = '/api/workspace/readiness'
SOURCE_PATH = re.compile(r'/api/workspace/(sources|schedules)(/.*)?')   # the sources and schedules pages' requests (sources_http.py)


class RunChanged(ValueError):
    """What the person was shown (the clean band, the run's confirmations) changed under them before the write; nothing was written."""


SAVED_NAME = re.compile(r'^\d{8}T\d{6,12}Z-[0-9a-f]{8}\.json$')
JOB_ID = re.compile(r'^[0-9a-f]{12}$')
def failure_reason(exc: BaseException) -> str:
    """What an error says to the person at the page. A file error carries the path of this machine, so only its kind is said; the whole of it goes to the service's log."""
    if isinstance(exc, OSError):
        print(f'request stopped with {type(exc).__name__}: {exc}', file=sys.stderr, flush=True)
        return tr('详情见服务日志', 'see the service log')
    return str(exc)
def retry_after(exc) -> dict | None:
    """Retry-After for a refusal that says when to ask again: an hourly allowance spent (ask_budget), too many answers at once (workspace_questions.Busy)."""
    wait = getattr(exc, 'wait', None)
    return {'Retry-After': str(wait)} if isinstance(wait, int) and wait > 0 else None


def no_key() -> str:
    return tr('本机服务没有模型凭据：设置 DEEPSEEK_API_KEY 或 OPENROUTER_API_KEY 后重启 ontology_server。', 'This service has no model credentials: set DEEPSEEK_API_KEY or OPENROUTER_API_KEY and restart ontology_server.')
def interrupted() -> str:
    return tr('建模服务在这次建模途中重启过，这次作业中断了。请重新上传文件。', 'The modeling service restarted partway through this job, so it was interrupted. Upload the file again.')


def prices_from_env() -> tuple[float | None, float | None]:
    """What a million tokens in and out cost on the model the service uses, when the operator says (EIP_MODEL_PRICE_IN, EIP_MODEL_PRICE_OUT); the service does not guess a price."""
    try:
        found = float(os.environ['EIP_MODEL_PRICE_IN']), float(os.environ['EIP_MODEL_PRICE_OUT'])
    except (KeyError, ValueError):
        return None, None
    return found if all(math.isfinite(p) and p >= 0 for p in found) else (None, None)   # nan, inf and a negative price count as none


def gateway_from_env(model_name: str | None = None):
    """The model the service asks: DeepSeek's own API with DEEPSEEK_API_KEY (or EIP_MODEL_API_KEY), else OpenRouter with OPENROUTER_API_KEY and DeepSeek
    V4.1 Flash there. EIP_MODEL_API_BASE and EIP_MODEL_NAME name another OpenAI-compatible endpoint or model; `model_name` (a script's own choice) names
    the model before either; EIP_MODEL_IMAGES (1 or 0) says whether it reads images, else model_gateway.IMAGES_BY_MODEL does. None without a key."""
    key = os.environ.get('DEEPSEEK_API_KEY') or os.environ.get('EIP_MODEL_API_KEY')
    base, model = 'https://api.deepseek.com', 'deepseek-flash'
    if not key and os.environ.get('OPENROUTER_API_KEY'):
        key, base, model = os.environ['OPENROUTER_API_KEY'], 'https://openrouter.ai/api/v1', 'deepseek/deepseek-v4.1-flash'
    if not key:
        return None
    images = {'1': True, '0': False}.get((os.environ.get('EIP_MODEL_IMAGES') or '').strip())   # whether the model reads images; unset: by model (model_gateway)
    return OpenAICompatibleGateway(api_base=os.environ.get('EIP_MODEL_API_BASE') or base, api_key=key,
                                   model=model_name or os.environ.get('EIP_MODEL_NAME') or model, timeout_seconds=180, temperature=0, reads_images=images)


def model_setting_problem() -> str | None:
    """A model setting that will fail at the first question, in a sentence for the start of the service; None when there is none. OpenRouter names a
    model as vendor/model, so a DeepSeek name (deepseek-flash) set beside only an OpenRouter key is refused by OpenRouter."""
    name = os.environ.get('EIP_MODEL_NAME')
    via_openrouter = not (os.environ.get('DEEPSEEK_API_KEY') or os.environ.get('EIP_MODEL_API_KEY')) and os.environ.get('OPENROUTER_API_KEY')
    if via_openrouter and not os.environ.get('EIP_MODEL_API_BASE') and name and '/' not in name:
        return tr(f'EIP_MODEL_NAME={name} 不是 OpenRouter 的模型名（形如 deepseek/deepseek-v4.1-flash）：去掉它用默认模型，或写成 OpenRouter 的名字', f'EIP_MODEL_NAME={name} is not an OpenRouter model name (like deepseek/deepseek-v4.1-flash): remove it to use the default model, or write an OpenRouter name')
    return None


def code_fingerprint(code_dir: Path) -> str:
    """What the service's Python files hold right now. Taken once at start and again on every health check: when the
    two differ, the files changed after the service started and it is still running the old code."""
    digest = hashlib.sha256()
    for path in sorted(code_dir.glob('*.py')):
        digest.update(path.name.encode())
        digest.update(path.read_bytes())
    return digest.hexdigest()[:12]


def write_run(path: Path, run: dict) -> None:
    """A run file written whole or not at all: to a file of its own beside it, then renamed over it, so a reader of the
    file (every page of the run) never meets half of it, and two saves never write into the same file."""
    part = path.with_name(f'{path.name}.{uuid.uuid4().hex[:8]}.part')
    part.write_text(json.dumps(run, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
    os.replace(part, path)


def close_to_others(folder: Path) -> None:
    """The folder and everything under it readable by this account only: folders 0700, files 0600 (customer rows, every prompt, the workspace). Links are left alone."""
    for path in [folder, *folder.rglob('*')]:
        if not path.is_symlink():
            mode = 0o700 if path.is_dir() else 0o600
            if path.stat().st_mode & 0o777 != mode:
                path.chmod(mode)


class _WorkspaceHTTPServer(ThreadingHTTPServer):
    # Python before 3.15 otherwise queues only five connections waiting to be accepted.
    request_queue_size = socket.SOMAXCONN
    mailer = None   # the notice e-mail sender (notice_email.Sender), stopped with the server

    def server_close(self):
        super().server_close()
        if self.mailer is not None:
            self.mailer.stop()


def make_server(port=8767, gateway=None, output_dir: Path = ROOT / 'output/ontology-runs', code_dir: Path = Path(__file__).parent,
                no_auth: bool = False, origins=(), trusted_proxies=None, page_dir: Path = None, demo: bool = False):
    """page_dir: a built page (landing-page/dist/client) the service serves itself on every GET outside /api/. no_auth: no sign-in, every request is the local admin (trials and tests only). origins: the addresses, besides the service's own, that
    people reach it at: a proxy's https address, or a dev server."""
    if page_dir is not None:
        page_dir = Path(page_dir).resolve()
        if not (page_dir / 'index.html').is_file():
            raise ValueError(f'--page-dir {page_dir} has no index.html: build the page first (cd landing-page && npm run build)')
    output_dir.mkdir(parents=True, exist_ok=True, mode=0o700)   # the data holds password hashes, every prompt sent to the model and the people's names
    close_to_others(output_dir)   # a folder made before this was a rule may be open to every account on the machine
    running = code_fingerprint(code_dir)
    prices = prices_from_env()
    if gateway is not None:   # every model call, from any agent, leaves one row in the workspace file (model_ledger), and the call file keeps its line as before
        gateway = LoggedGateway(gateway, output_dir / 'model_calls.jsonl', *prices, ledger=model_ledger.Ledger(output_dir / 'workspace.sqlite', sign_in=not no_auth))
        gateway.models = model_choice.parse_models(os.environ.get('EIP_MODELS'), gateway.model)   # the models an admin may choose from, on the same provider and key
        if (output_dir / 'workspace.sqlite').exists():
            with closing(open_workspace(output_dir / 'workspace.sqlite')) as choice_conn:
                gateway.set_choices(model_choice.load(choice_conn))   # what was chosen before this start
    llm = LlmService(gateway, *prices)   # the model's part of a pipeline: the one the questions use
    pipeline_python.set_server_off(tr('公开演示站不运行 Python 步骤', 'the public demo never runs Python steps') if demo else None)
    if (output_dir / 'workspace.sqlite').exists():   # a Python step whose runtime changed since it was confirmed goes back for another look before anyone reads its output
        with closing(open_workspace(output_dir / 'workspace.sqlite')) as start_conn:
            python_drift(start_conn)
            if not demo and pipeline_python.enabled(start_conn):   # Python steps on: compile the runtime for this boot now, not in the first run
                pipeline_python.warm_up()
    jobs, jobs_lock = {}, threading.Lock()
    # one run file is read, changed and written back by several endpoints; this keeps two of them from overwriting each other. A thread holding it reads
    # whole tables without a slot of heavy_work: one at a time already, and never waiting for a slot while holding it (heavy_work.Serial)
    runs_lock = heavy_work.Serial()
    schema_said, schema_said_lock = set(), threading.Lock()   # the refusals of the file already written to the log (schema_refused)
    api = {'folder': output_dir, 'workspace': output_dir / 'workspace.sqlite', 'lock': runs_lock, 'limits': api_v1.RateLimit.from_environment(os.environ), 'body': USE_BODY, 'gateway': gateway}   # /api/v1 (api_v1)
    jobs_dir = output_dir / 'jobs'
    graphs, graphs_lock = OrderedDict(), threading.Lock()   # the most recently used kept runs: rows, graph without a choice, and the graph for the repeated-key rules now chosen

    def memory_key(result):
        """Judgements are kept per file, or per line of versions once a person says a file is the next version of
        another: then the line's first file names them all. An organisation map of a file is judged apart from its
        plain reading, so the two never share a confirmation."""
        return result.get('lineage') or (f"org-{result['file']['sha256']}" if result.get('mode') == 'org' else result['file']['sha256'])

    def previous_version(payload):
        """The kept run the person says this upload is the next version of, or None."""
        name = payload.get('previous')
        if name is None:
            return None
        if not isinstance(name, str) or not SAVED_NAME.match(name) or not (output_dir / name).exists() \
                or not (output_dir / name.replace('.json', '.bundle.json')).exists():
            raise ValueError(tr('previous 要写一次保存过的运行名', 'previous must be the name of a saved run'))
        return name

    def form_path(result):
        return output_dir / 'forms' / f"{memory_key(result)}.json"

    def form_state(result):
        """The object form columns a person (or the drafting agent) wrote for this file, for the objects and fields there are."""
        path = form_path(result)
        if not path.exists():
            return None
        stored = json.loads(path.read_text(encoding='utf-8'))
        fields = {t['type']: {f['path'] for f in t['fields']} for t in (result['evaluation'].get('handover') or {}).get('types', [])}
        return {**stored, 'types': {k: {**v, 'fields': {f: x for f, x in v['fields'].items() if f in fields[k]}}
                                    for k, v in stored['types'].items() if k in fields}}

    def parse_form(form, handover):
        """A form sent by the page: every object and field must exist, every text short, the display field its own."""
        fields = {t['type']: {f['path'] for f in t['fields']} for t in handover.get('types', [])}
        if not isinstance(form, dict) or not isinstance(form.get('types'), dict):
            raise ValueError(tr('form 要写 {"types": {对象: …}}', 'form must be written as {"types": {object: …}}'))
        out = {}
        for key, t in form['types'].items():
            if key not in fields or not isinstance(t, dict):
                raise ValueError(tr(f'本体里没有对象 {key}', f'The ontology has no object {key}'))
            def text(v, limit, what):
                if v is None or (isinstance(v, str) and len(v) <= limit):
                    return v
                raise ValueError(tr(f'{key} 的{what}太长或不是文字', f'The {what} of {key} is too long or not text'))
            if t.get('display_field') not in (None, *fields[key]):
                raise ValueError(tr(f"{key} 的展示字段 {t.get('display_field')} 不是它的字段", f"The display field {t.get('display_field')} of {key} is not one of its fields"))
            entry = {'label': text(t.get('label'), MAX_LABEL, tr('中文名', 'name')), 'description': text(t.get('description'), MAX_DESCRIPTION, tr('描述', 'description')),
                     'display_field': t.get('display_field'), 'drafted': bool(t.get('drafted')), 'fields': {}}
            for path, f in (t.get('fields') or {}).items():
                if path not in fields[key] or not isinstance(f, dict):
                    raise ValueError(tr(f'{key} 没有字段 {path}', f'{key} has no field {path}'))
                entry['fields'][path] = {'label': text(f.get('label'), MAX_LABEL, tr(f'字段 {path} 的中文名', f'name of field {path}')),
                                         'description': text(f.get('description'), MAX_DESCRIPTION, tr(f'字段 {path} 的描述', f'description of field {path}')), 'drafted': bool(f.get('drafted'))}
            out[key] = entry
        return {'types': out}

    def derived_of(key):
        """The derived measures a person confirmed for this file (its line of versions), oldest first."""
        path = output_dir / 'derived' / f'{key}.json'
        return json.loads(path.read_text(encoding='utf-8'))['measures'] if path.exists() else []

    def card_file(key):
        """What was said on this file's data-meaning card and on its open items: {cells, items, history}."""
        path = output_dir / 'cards' / f'{key}.json'
        return json.loads(path.read_text(encoding='utf-8')) if path.exists() else {'cells': {}, 'items': {}, 'history': []}

    def card_cells(result, bundle, graph=None, key=None):
        """What the questions are given of this file's card: the answers it still has a place for (ontology_card.live_cells).
        The file keeps the others. `key` names another line's card for a run that is not saved yet."""
        return live_cells(card_file(key or memory_key(result))['cells'], result['ontology'], bundle,
                          (result.get('confirmation') or {}).get('decisions'), graph)

    def reviewed_acceptance(result, bundle, items):
        # A rerun carries the previous human decisions as suggestions until reviewed again.
        # Those rejected objects/relations must not silently become passing acceptance paths.
        decisions = (result.get('confirmation') or {}).get('decisions')
        if decisions is None:
            decisions = (result['evaluation'].get('reference') or {}).get('suggested')
        return check_acceptance(without_wrong(result['ontology'], decisions), bundle, items,
                                derived=derived_of(memory_key(result)), snapshot_ontology=result['ontology'], card=card_cells(result, bundle))

    def card_run(name):
        """(run, rows, graph) as kept() gives them, for a table run whose ontology passed verification; None for a document
        or one that did not, which have no card; FileNotFoundError when there is no such run."""
        path = output_dir / name
        if not SAVED_NAME.match(name) or not path.exists():
            raise FileNotFoundError(name)
        run = json.loads(path.read_text(encoding='utf-8'))
        if run['ontology']['status'] != 'auto_built_verified' or run['file'].get('kind') == 'document':
            return None
        return kept(name)

    def workspace_run(name):
        """(run, rows, graph) as card_run gives them; for a table run whose draft was blocked, its rows and no graph: its tables
        are stored in the workspace all the same, so its code columns, their meanings and its views can be worked on. None for
        a document or a run whose rows were not kept."""
        found = card_run(name)
        if found is not None or not (output_dir / name.replace('.json', '.bundle.json')).exists():
            return found
        result = json.loads((output_dir / name).read_text(encoding='utf-8'))
        if result['file'].get('kind') == 'document' or not (result.get('data_checks') or {}).get('tables'):
            return None
        return result, with_meanings(result, json.loads((output_dir / name.replace('.json', '.bundle.json')).read_text(encoding='utf-8'))), None

    def blocked_text(result, what):
        """Why a draft that did not pass the checks cannot do `what`, with the checks it failed (the first two)."""
        errors = [f'{e["code"]}: {e["message"]}' for e in (result['ontology'].get('verification') or {}).get('errors', [])[:2]]
        return tr(f'本体没有通过结构核验，{what}', f'The ontology did not pass the structure check; {what}') + (tr(f'。没通过的核验：{tr("；", "; ").join(errors)}', f'. Checks that failed: {"; ".join(errors)}') if errors else '')

    code_cache, code_lock = {}, threading.Lock()   # a run's code columns are worked out once: its rows never change

    def code_candidates(result, bundle):
        """The columns of a run that look like code lists, leaving out the ones the draft uses to identify objects."""
        identity = frozenset((pop['source'], path) for t in normalize_proposal(result['ontology'])['object_types']
                             for pop in t['populated_from'] for path in pop['identity'].values())
        if 'saved_as' not in result:   # a run being built: not kept yet, so nothing to cache it under
            return code_columns(bundle, identity)
        with code_lock:
            if result['saved_as'] not in code_cache:
                code_cache[result['saved_as']] = code_columns(bundle, identity)
            return code_cache[result['saved_as']]

    def code_state(result, bundle):
        """(code columns still on offer, the meanings a person confirmed by field): a column a person said is not a code is gone."""
        conn = open_workspace(output_dir / 'workspace.sqlite')
        try:
            prefix = f'property:{memory_key(result)}:'
            rejected = element_rejected(conn, prefix)
            return [p for p in code_candidates(result, bundle) if p['field'] not in rejected], element_contents(conn, prefix)
        finally:
            conn.close()

    def code_drafts(result):
        """The model's guesses at what codes mean, kept with the file: {item id: {value: guess}}."""
        path = output_dir / 'code_meanings' / f'{memory_key(result)}.json'
        return json.loads(path.read_text(encoding='utf-8'))['columns'] if path.exists() else {}

    def repeat_rules(result):
        """How a person said the rows of a repeated key are read, by "<object type>.<table>"."""
        conn = open_workspace(output_dir / 'workspace.sqlite')
        try:
            return element_contents(conn, f'repeat_rule:{memory_key(result)}:')
        finally:
            conn.close()

    def with_rules(result, bundle):
        """The bundle as anything that picks rows should see it: with the rules chosen for repeated keys, which build_graph applies."""
        return {**bundle, 'repeat_rules': repeat_rules(result)}

    def code_waiting(result):
        """{field: {'labels': {code: meaning}, 'values': {code: {'label', 'description'}}, 'changes': [what changed]}} for the code
        meanings of this file that wait for a second look (anchors.py): kept, not counted as confirmed."""
        conn = open_workspace(output_dir / 'workspace.sqlite')
        try:
            rows = element_rows(conn, f'property:{memory_key(result)}:', 'checked')
        finally:
            conn.close()
        out = {}
        for field, row in rows.items():
            values = {e['value']: {'label': e['label'], 'description': e.get('description') or ''} for e in (row['content'] or {}).get('values', []) if e.get('label')}
            out[field] = {'labels': {v: x['label'] for v, x in values.items()}, 'values': values, 'changes': (row['review'] or {}).get('changes', [])}
        return out

    def with_meanings(result, bundle):
        """The bundle as every reader of rows should see it: with the rules for repeated keys, and with what each code
        column's values mean, confirmed or not (and which meanings wait for a second look)."""
        profiles, enums = code_state(result, bundle)
        return {**with_rules(result, bundle), 'meanings': meanings_of(profiles, enums), 'waiting': code_waiting(result)}

    def stored_tables(conn, result):
        """{table: {'table', 'rows', 'columns'}} of the dataset versions this run stored in the workspace."""
        return workspace_datasets(conn, {t['dataset']: t['dataset_id'] for t in (result.get('data_checks') or {}).get('tables', []) if t.get('status') == 'ok'})

    def run_id(name):
        """What a run's views are named after in the workspace file: views belong to one run, not to the file's version line."""
        return hashlib.sha1(name.encode()).hexdigest()[:8]

    def readonly_workspace():
        return open_workspace_readonly(output_dir / 'workspace.sqlite')   # reading views needs no write to the file; a file newer than this build is refused as at open

    views_cache, views_cache_lock = OrderedDict(), threading.Lock()   # what was worked out from a run's views, kept until a definition or a table changes

    def view_context(result):
        """The run's views as a read of the workspace file sees them, with their row counts, and what was worked out from them
        (the rows each view keeps, the graphs built from them): kept per run and per version of every definition and table,
        so a read that finds nothing changed costs one small query. Raises when the workspace cannot be read."""
        key, rid = memory_key(result), run_id(result['saved_as'])
        conn = readonly_workspace()
        try:
            tables = stored_tables(conn, result)
            signature = (rid, definitions_signature(conn, key), tuple(sorted((n, d['table']) for n, d in tables.items())))
            with views_cache_lock:
                if signature in views_cache:
                    views_cache.move_to_end(signature)
                    return views_cache[signature]
            views = views_of_run(conn, key, rid, result['ontology'], tables)
        finally:
            conn.close()
        context = {'signature': signature, 'views': views, 'view_tables': table_columns(tables), 'tables': tables, 'rowids': {}, 'graphs': {}}
        with views_cache_lock:
            views_cache[signature] = context
            while len(views_cache) > KEPT_VIEW_CONTEXTS:
                views_cache.popitem(last=False)
        return context

    def view_state(result):
        """The run's confirmed definitions as views, each with its SQL and row count, read without writing to the workspace
        file; with the reason when they could not be read (the page shows that beside the lists, the rest still works)."""
        try:
            context = view_context(result)
            conn = readonly_workspace()
            try:
                waiting = proposed_views(conn, memory_key(result))
            finally:
                conn.close()
            return {'views': context['views'], 'view_tables': context['view_tables'], 'proposed_views': waiting}
        except Exception as exc:
            return {'views': [], 'view_tables': [], 'proposed_views': [], 'views_error': tr(f'视图没有读出来：{type(exc).__name__}: {failure_reason(exc)}', f'The views could not be read: {type(exc).__name__}: {failure_reason(exc)}')[:300]}

    def rows_kept(result, context, view):
        """The positions of the rows a view keeps in its table, read once per version of the definitions."""
        with views_cache_lock:
            if view['name'] in context['rowids']:
                return context['rowids'][view['name']]
        conn = readonly_workspace()
        try:
            read_views(conn, run_id(result['saved_as']), context['views'])
            rows = view_rowids(conn, view)
        finally:
            conn.close()
        with views_cache_lock:
            context['rowids'][view['name']] = rows
        return rows

    def views_signature(result):
        """What the confirmed views and the stored tables of a run are at (None when they cannot be read): a result worked out
        with the views is worked out again when it changes."""
        try:
            return view_context(result)['signature']
        except Exception:
            return None

    def view_subsets(result, source):
        """{view name: positions (from 1) of the rows the table's confirmed views keep}, for the name checks: which confirmed view a
        statistic written in another table was worked out over. {} when the views cannot be read or the stored table is not this
        run's rows (the name check then says what it found on the whole table)."""
        try:
            context = view_context(result)
            return {v['name']: set(rows_kept(result, context, v)) for v in context['views']
                    if v['state'] == 'confirmed' and v['source'] == source and v['kind'] != 'labels'}
        except Exception:
            return {}

    def make_answerer(result, bundle, reviewed, derived, cells, graph=None):
        """fn(query, question, used=None, check=True, told=None) -> answer, for this run, with `.definitions`: what a person confirmed, as the
        model is told it. Each answer is worked out from the rows its definitions keep: a table with a "current" view (a confirmed
        keep-latest rule) always, and a view a person named when the model says the question uses it; the answer says which views
        it used. `used` is the model's `definitions_used`: a definition the question refers to that the query did not apply is
        refused and says which (see answer_checks; `check=False` skips it, for a question a person changed by hand); a filter
        that found nothing in a table that was damaged upstream says that and not "no data".
        When the views cannot be read the tables' rows are used and every answer says so."""
        meanings = bundle.get('meanings')
        relations = [r for r in (result.get('data_checks') or {}).get('relations') or [] if r['key'] in {x['key'] for x in reviewed['relations']}]   # what the relation check found on the rows stored at upload, for the relations nobody judged wrong
        meaning_key = json.dumps([meanings, bundle.get('repeat_rules')], sort_keys=True, ensure_ascii=False)
        try:   # the workspace file is a second store: failing to read it must not stop an answer that the rows alone can give
            context, unread = view_context(result), None
        except Exception as exc:
            context, unread = None, tr(f'视图没有读出来，这次读的是原表的行：{type(exc).__name__}: {failure_reason(exc)}', f'The views could not be read, so this run read the rows of the original table: {type(exc).__name__}: {failure_reason(exc)}')[:300]

        def rows_of(applied):
            """(bundle, graph) holding only the rows the views in `applied` keep, per table (a row all of them keep)."""
            names = tuple(sorted(v['name'] for v in applied))
            with views_cache_lock:
                if (names, meaning_key) in context['graphs']:
                    return context['graphs'][(names, meaning_key)]
            kept_rows = {}
            for v in applied:
                rows = set(rows_kept(result, context, v))
                kept_rows[v['source']] = rows if v['source'] not in kept_rows else kept_rows[v['source']] & rows
            for table in kept_rows:
                if len(bundle['sources'][table]['records']) != context['tables'][table]['rows']:
                    raise ValueError(tr(f'「{table}」表在工作区里是 {context["tables"][table]["rows"]} 行，这次运行的数据是 {len(bundle["sources"][table]["records"])} 行，对不上', f'The table "{table}" has {context["tables"][table]["rows"]} rows in the workspace but this run has {len(bundle["sources"][table]["records"])} rows, which does not match'))
            chosen = choose_rows(reviewed, bundle, kept_rows)
            reading = {**bundle, 'sources': {**bundle['sources'], **{t: {**bundle['sources'][t], 'records': r} for t, r in chosen.items()}}}
            built = (reading, build_graph(result['ontology'], reading))
            with views_cache_lock:
                context['graphs'][(names, meaning_key)] = built
            return built

        def answer(query, question, used=None, check=True, told=None):
            problem = unread
            views = context['views'] if context else []
            # no values: on a single upload, leaving the other codes out is never read as including the ones it keeps (see answer_checks)
            checked = definition_check(question, query, reviewed, views, meanings, used, told, bundle.get('waiting')) if check and isinstance(query, dict) else {'unmet': [], 'apply': [], 'understood': []}
            if checked['unmet']:
                return {**refusal(checked['unmet']), 'understood': checked['understood']}
            broken = [tr(f'「{v["name"]}」{v["why"]}', f'"{v["name"]}" {v["why"]}') for v in views if v['kind'] == 'current' and v['state'] != 'confirmed']
            if broken and not problem:   # the rule still picks the rows (by its own code), but the view that should say so cannot be used
                problem = tr(f'视图用不了，这次读的是原表的行，由确认过的规则取最新：{tr("；", "; ").join(broken)}', f'The views cannot be used, so this run read the rows of the original table, taking the latest by the confirmed rules: {"; ".join(broken)}')[:300]
            applied = [v for v in views if v['kind'] == 'current' and v['state'] == 'confirmed'] + checked['apply']
            reading, reading_graph = bundle, graph
            if applied:
                try:
                    reading, reading_graph = rows_of(applied)
                except (sqlite3.Error, ValueError, KeyError) as exc:   # the views chose rows that this run's rows do not line up with
                    applied, problem = [], tr(f'视图没有用上，这次读的是原表的行：{exc}', f'The views were not used, so this run read the rows of the original table: {exc}')[:300]
            now = answer_query(reviewed, reading, query, question, reading_graph, derived, cells)
            if now.get('status') == 'no_data':   # only a filter that found nothing is looked at, and rows are read only then
                records = {t: v['records'] for t, v in bundle['sources'].items()}
                now = with_upstream(now, upstream_problems(result.get('data_checks'), filter_conditions(reviewed, query, meanings, bundle), bundle.get('repeat_rules'), records,
                                                               bundle))
            now = name_views(now, query, reviewed, applied, problem)
            now = with_relation_gaps(now, query, reviewed, relations)
            return {**now, 'understood': checked['understood']} if checked['understood'] else now
        answer.definitions = definition_catalog(meanings, context['views'] if context else [])
        answer.unmatched = lambda key: unmatched_answer(reviewed, relations, key)
        return answer

    def sync_run_views(result):
        """After a definition changed: the file's views for this run as the definitions now say, and no views of a run whose
        file is gone. None when it worked, else what went wrong (the definition itself is kept)."""
        try:
            conn = open_workspace(output_dir / 'workspace.sqlite')
            try:
                tables = stored_tables(conn, result)
                refused = sync_views(conn, run_id(result['saved_as']), compiled_views(conn, memory_key(result), run_id(result['saved_as']), result['ontology'], tables))
                drop_views_except(conn, {run_id(p.name) for p in output_dir.glob('*.json') if SAVED_NAME.match(p.name)})
            finally:
                conn.close()
            return tr('；', '; ').join(tr(f'{n}：{e}', f'{n}: {e}') for n, e in refused.items()) or None
        except Exception as exc:
            return f'{type(exc).__name__}: {failure_reason(exc)}'[:300]

    views_warning = lambda problem: tr(f'已记下，但工作区里的视图没有更新：{problem}', f'Saved, but the views in the workspace were not updated: {problem}') if problem else None

    def settled_definitions(result, profiles, enums, rules, open_ids):
        """What a person decided through the code-meaning and repeat-rule endpoints and no item asks about any more, as the list of
        decisions shows it: {id, kind, ask, answer: {says, text, by, at, mode}}. The same rows the stack counts as decided."""
        out = []
        for p in profiles:
            kept = enums.get(p['field'])
            if p['id'] not in open_ids and kept:
                out.append({'id': p['id'], 'kind': 'code_meaning', 'ask': tr(f'「{p["source"]}」的「{p["column"]}」是代码', f'"{p["column"]}" of "{p["source"]}" is a code'),
                            'answer': {'says': tr('含义已确认', 'Meanings confirmed'), 'text': tr('、', ', ').join(f'{e["value"]} = {e["label"]}' for e in kept['values'] if e.get('label')),
                                       'by': kept['confirmed_by'], 'at': kept['confirmed_at'], 'mode': kept.get('mode')}})
        for key, rule in rules.items():
            if f'repeated_key:{key}' not in open_ids:
                said = {'keep_both': tr('每一行都留', 'Keep every row'), 'data_error': tr('当作数据错误', 'Treat it as a data error')}.get(rule['rule'], tr(f'只留「{rule.get("column")}」最新的一行', f'Keep only the latest row by "{rule.get("column")}"'))
                out.append({'id': f'repeated_key:{key}', 'kind': 'repeated_key', 'ask': tr(f'{key.partition(".")[2]}表重复的编号怎么算', f'How to treat the repeated keys of the table {key.partition(".")[2]}'),
                            'answer': {'says': said, 'text': '', 'by': rule['confirmed_by'], 'at': rule['confirmed_at'], 'mode': rule.get('mode')}})
        conn = open_workspace(output_dir / 'workspace.sqlite')
        try:
            said_no = element_rows(conn, f'property:{memory_key(result)}:', 'rejected')
            approved = element_rows(conn, f'relation:{memory_key(result)}:', 'confirmed')
        finally:
            conn.close()
        p = normalize_proposal(result['ontology'])
        label = lambda key: next((t.get('label') or key for t in p['object_types'] if t['key'] == key), key)
        for r in (r for r in p['relations'] if ((approved.get(r['key']) or {}).get('content') or {}).get('mode') == 'bulk'):   # judged right with others in one action: the one judgement the person did not make on a card
            row = approved[r['key']]
            out.append({'id': f'relation:{r["key"]}', 'kind': 'relation', 'ask': tr(f'关系 {label(r["from"])} {r.get("label") or r["key"]} {label(r["to"])}', f'Relation {label(r["from"])} {r.get("label") or r["key"]} {label(r["to"])}'),
                        'answer': {'says': tr('判对', 'Judged right'), 'text': '', 'by': row['confirmed_by'], 'at': row['confirmed_at'], 'mode': 'bulk'}})
        for field, row in said_no.items():
            out.append({'id': f'code_meaning:{field}', 'kind': 'code_meaning', 'ask': tr(f'「{field.partition(".")[0]}」的「{field.partition(".")[2]}」是代码', f'"{field.partition(".")[2]}" of "{field.partition(".")[0]}" is a code'),
                        'answer': {'says': tr('不是代码', 'Not a code'), 'text': '', 'by': row['confirmed_by'], 'at': row['confirmed_at'], 'mode': (row['content'] or {}).get('mode')}})
        return out

    def bulk_band_of(result, newer):
        """What can be approved together (review_stack.relation_band), worked out from a run as it is kept: nothing on a run that a newer
        version of the file has replaced, where definitions are changed, and nothing on a draft that did not pass verification."""
        if newer or result['ontology']['status'] != 'auto_built_verified':
            return []
        p = normalize_proposal(result['ontology'])
        names = {t['key']: t.get('label') or t['key'] for t in p['object_types']}
        label = lambda key: names.get(key, key)
        relation_name = lambda r: next((f'{label(x["from"])} {x.get("label") or x["key"]} {label(x["to"])}' for x in p['relations'] if x['key'] == r['key']), r['key'])
        return relation_band((result.get('data_checks') or {}).get('relations') or [], (result.get('confirmation') or {}).get('decisions'), label, relation_name)

    def bulk_judged(result):
        """The relations of this run judged right in a bulk approval, as {key: the kept definition with who confirmed it}."""
        conn = open_workspace(output_dir / 'workspace.sqlite')
        try:
            kept = element_contents(conn, f'relation:{memory_key(result)}:')
        finally:
            conn.close()
        here = {r['key'] for r in result['ontology'].get('relations') or []}
        return {k: c for k, c in kept.items() if c.get('mode') == 'bulk' and k in here}

    def code_reply(found):
        """The open items and answered ones, with what each code column's values mean (the page shows them beside answers and fields),
        and the named views the confirmed definitions make."""
        card, items, answered = card_for(found)
        if found is None:
            return {'items': items, 'answered': answered, 'settled': [], 'bulk': [], 'meanings': {}, 'views': [], 'view_tables': [], 'row_cap': ROW_CAP, 'repeat_rules': {}, 'review': [], 'newer': None}
        profiles, enums = code_state(found[0], found[1])
        newer = newer_run(found[0])   # the run of this line that is more recent than the one shown: definitions are changed there
        rules = repeat_rules(found[0])
        return {'items': items, 'answered': answered, 'settled': settled_definitions(found[0], profiles, enums, rules, {i['id'] for i in items}),
                'bulk': bulk_band_of(found[0], newer),
                'meanings': meanings_of(profiles, enums), 'row_cap': ROW_CAP, 'repeat_rules': rules,
                'review': review_list(found[0], newer), 'newer': newer, **view_state(found[0])}

    def code_labels(row):
        return {e['value']: e['label'] for e in (row['content'] or {}).get('values', []) if e.get('label')}

    def key_columns(ontology, source):
        """The identity columns of the type whose rows `source` describes: what tells one row of the table from another (None: none)."""
        own = describes_rows(ontology)
        for t in normalize_proposal(ontology)['object_types']:
            for pop in t['populated_from']:
                if pop['source'] == source and pop['transform'] == 'none' and not pop.get('where') and own(t['key'], source):
                    return [pop['identity'][k] for k in sorted(pop['identity'])]
        return None

    def earlier_of(previous):
        """(run, rows) of the kept table run a new version is the next of, for what confirmations made before anchors existed were most
        likely confirmed on; None when there is none or its rows are not kept."""
        if not previous:
            return None
        path = output_dir / previous.replace('.json', '.bundle.json')
        run = json.loads((output_dir / previous).read_text(encoding='utf-8'))
        if run['file'].get('kind') == 'document' or not path.exists():
            return None
        return {**run, 'saved_as': previous}, json.loads(path.read_text(encoding='utf-8'))

    def recheck_data_anchors(result, bundle, key, earlier=None):
        """A new version of a file whose definitions were confirmed on the one before: each code meaning and repeat rule is looked at
        again on the rows that came in (anchors.py). One whose anchor is broken moves to "checked" with what changed, so that
        nothing below (the questions of this upload included) reads it as confirmed. Run before the questions are answered. A
        meaning confirmed before anchors existed has none: they are worked out from the earlier run's rows (`earlier`) and kept,
        so that the next version is held against them too. A draft that did not pass verification has no repeated keys to look at;
        its code meanings are looked at all the same."""
        conn = open_workspace(output_dir / 'workspace.sqlite')
        try:
            verified = result['ontology']['status'] == 'auto_built_verified'
            codes, rules = element_rows(conn, f'property:{key}:', 'confirmed'), element_rows(conn, f'repeat_rule:{key}:', 'confirmed') if verified else {}
            against, flips = bundle['file']['name'], []
            if codes:
                profiles = {p['field']: p for p in code_candidates(result, bundle)}
                was = {p['field']: p for p in code_candidates(*earlier)} if earlier and any(r['anchors'] is None for r in codes.values()) else {}
                for field, row in codes.items():
                    table = field.partition('.')[0]
                    legacy = row['anchors'] is None
                    if table not in bundle['sources'] or (legacy and (field not in was or table not in earlier[1]['sources'])):
                        continue
                    if legacy:
                        row = {**row, 'anchors': code_anchor(was[field], earlier[1]['sources'][table]['records'], key_columns(earlier[0]['ontology'], table))}
                    changes = check_code(row['anchors'], code_labels(row), profiles.get(field), bundle['sources'][table]['records'])
                    if changes:
                        flips.append(waiting_change(row, changes, against))
                    elif legacy:
                        store_anchors(conn, row['element_id'], stored_anchors(row['anchors']))
            if rules:
                groups = {g['rule_key']: g for g in repeated_keys(result['ontology'], bundle, build_graph(result['ontology'], bundle))}
                for name, row in rules.items():
                    why = unmet(groups[name], row['content']) if name in groups else None
                    if why:
                        flips.append(waiting_change(row, [why], against))
            if flips:
                set_element_states(conn, flips)
        finally:
            conn.close()

    def recheck_workspace_anchors(result, name, key, earlier=None):
        """The same for what is only known once the new tables are stored: a named view (its rows against its table's rows) and a
        relation judged right (how many rows found their object). Anchors missing from older confirmations are worked out from the
        earlier run's stored tables and checks. A relation that waits no longer starts as right in this run."""
        conn = open_workspace(output_dir / 'workspace.sqlite')
        try:
            views, relations = element_rows(conn, f'view:{key}:', 'confirmed'), element_rows(conn, f'relation:{key}:', 'confirmed')
            checks, against, flips = result['data_checks'], result['file']['name'], []
            versions_of = lambda run: {t['dataset']: t['version'] for t in run['data_checks']['tables'] if t.get('status') == 'ok'}
            if views:
                tables = stored_tables(conn, result)
                now = {v['name']: v for v in views_of_run(conn, key, run_id(name), result['ontology'], tables)}
                before = None
                for vname, row in views.items():
                    v = now.get(vname)
                    if not (v and v['state'] == 'confirmed' and v['source'] in tables):
                        continue
                    legacy = row['anchors'] is None
                    if legacy:
                        if before is None and earlier:
                            old_tables = stored_tables(conn, earlier[0])
                            before = ({x['name']: x for x in views_of_run(conn, key, run_id(earlier[0]['saved_as']), earlier[0]['ontology'], old_tables)}, old_tables, versions_of(earlier[0]))
                        old = before[0].get(vname) if before else None
                        if not (old and old['state'] == 'confirmed' and old['source'] in before[1]):
                            continue
                        row = {**row, 'anchors': view_anchor(old['rows'], before[1][old['source']]['rows'], old['source'], before[2].get(old['source']))}
                    changes = check_view(row['anchors'], v['rows'], tables[v['source']]['rows'], versions_of(result).get(v['source']))
                    if changes:
                        flips.append(waiting_change(row, changes, against))
                    elif legacy:
                        store_anchors(conn, row['element_id'], stored_anchors(row['anchors']))
            if relations:
                found = {r['key']: r for r in checks.get('relations') or []}
                was = {r['key']: r for r in ((earlier or ({},))[0].get('data_checks') or {}).get('relations') or []}
                label = relation_labels(result['ontology'])
                for rkey, row in relations.items():
                    legacy = row['anchors'] is None
                    if rkey not in found or (legacy and rkey not in was):
                        continue
                    if legacy:
                        row = {**row, 'anchors': relation_anchor(was[rkey])}
                    changes = check_relation(row['anchors'], found[rkey], label)
                    if changes:
                        flips.append(waiting_change(row, changes, against))
                    elif legacy:
                        store_anchors(conn, row['element_id'], stored_anchors(row['anchors']))
            if flips:
                set_element_states(conn, flips)
            return set(element_rows(conn, f'relation:{key}:', 'checked'))
        finally:
            conn.close()

    def newer_run(result):
        """The newest run on this file's line of versions that read other rows than this one, else None (names begin with the time they were made)."""
        key = memory_key(result)
        for path in sorted(output_dir.glob('*.json'), reverse=True):
            if path.name <= result['saved_as']:
                break
            if path.name.endswith('.bundle.json') or not SAVED_NAME.match(path.name):
                continue
            try:
                run = json.loads(path.read_text(encoding='utf-8'))
            except (OSError, ValueError):
                continue
            if run['file'].get('kind') != 'document' and memory_key(run) == key and run['file']['sha256'] != result['file']['sha256']:   # the same file again is not a newer version
                return path.name
        return None

    def stale_check(result):
        """Raises ValueError when this is not the line's latest run: a definition is confirmed or changed on the newest rows, not on
        older ones (an anchor taken from old rows would make the newer run read it as confirmed on its own)."""
        newer = newer_run(result)
        if newer:
            raise ValueError(tr(f'有更新的版本（{newer}）：定义请在那一次运行里确认或修改，这里的数据已经过时', f'There is a newer version ({newer}): confirm or change the definitions in that run; the data here is out of date'))

    def relation_labels(ontology):
        types = {t['key']: t.get('label') or t['key'] for t in normalize_proposal(ontology)['object_types']}
        return lambda key: types.get(key, key)

    def review_list(result, newer):
        """What waits for a second look in this file's line of versions: each with what changed, who confirmed it and what depends on it."""
        key = memory_key(result)
        conn = open_workspace(output_dir / 'workspace.sqlite')
        try:
            rows = {prefix: element_rows(conn, f'{prefix}:{key}:', 'checked') for prefix in ('property', 'repeat_rule', 'view', 'relation')}
            named = element_contents(conn, f'view:{key}:')
        finally:
            conn.close()
        types = {t['key']: t.get('label') or t['key'] for t in normalize_proposal(result['ontology'])['object_types']}
        relations = {r['key']: f'{types.get(r["from"], r["from"])} {r.get("label") or r["key"]} {types.get(r["to"], r["to"])}' for r in normalize_proposal(result['ontology'])['relations']}
        return review_items(rows, named, relations, newer)

    def card_for(found):
        """The card of a kept run (see card_run) with what was said on it, the items still open and the ones answered."""
        if found is None:
            return NO_CARD, [], []
        result, bundle, graph = found
        stored = card_file(memory_key(result))
        if graph is None:   # a blocked draft's rows: no graph and no card, but the code columns of its stored tables can be given meanings
            profiles, enums = code_state(result, bundle)
            open_, answered = split_answers(code_meaning_items({'profiles': profiles, 'enums': enums, 'drafts': code_drafts(result), 'waiting': code_waiting(result)}), stored['items'])
            return NO_CARD, with_replies(open_, bundle), with_replies(answered, bundle)
        card = build_card(result['ontology'], bundle, stored['cells'], graph, (result.get('confirmation') or {}).get('decisions'))
        profiles, enums = code_state(result, bundle)
        codes = {'profiles': profiles, 'enums': enums, 'drafts': code_drafts(result), 'waiting': code_waiting(result)}
        items, answered = split_answers(open_items(result, bundle, graph, card, codes), stored['items'])
        return card, with_replies(items, bundle), with_replies(answered, bundle)

    def rules_state(result, bundle, graph=None):
        """The rules offered for this file and the ones a person adopted, checked against this run's data."""
        stored_path = output_dir / 'rules' / f"{memory_key(result)}.json"
        stored = json.loads(stored_path.read_text(encoding='utf-8')) if stored_path.exists() else {'adopted': [], 'declined': []}
        taken = {r['id'] for r in stored['adopted']} | set(stored['declined'])
        return {'candidates': [r for r in discover_rules(result['ontology'], bundle, graph) if r['id'] not in taken],
                'adopted': check_rules(result['ontology'], bundle, stored['adopted'], graph), 'declined': stored['declined']}

    def kept(name):
        """A kept table run with its rows and its graph; KeyError when there is no such run."""
        bundle_path = output_dir / name.replace('.json', '.bundle.json')
        if not SAVED_NAME.match(name) or not (output_dir / name).exists() or not bundle_path.exists():
            raise FileNotFoundError(name)
        result = json.loads((output_dir / name).read_text(encoding='utf-8'))
        if result['file'].get('kind') == 'document':
            raise ValueError(tr('文档没有数据行', 'The document has no data rows'))
        with graphs_lock:
            if name not in graphs:
                raw = json.loads(bundle_path.read_text(encoding='utf-8'))
                graphs[name] = {'rows': raw, 'whole': build_graph(result['ontology'], raw), 'rules': None, 'graph': None, 'calc': {}}
                while len(graphs) > KEPT_RUNS_IN_MEMORY:
                    graphs.popitem(last=False)
            graphs.move_to_end(name)
            kept_run = graphs[name]
            bundle = {**with_meanings(result, kept_run['rows']), 'calc_memo': kept_run['calc'], 'subsets': lambda source: view_subsets(result, source),
                      'views_signature': lambda: views_signature(result)}
            # the graph is where rows are picked, so it follows the rules chosen for repeated keys: built again when they change
            rules = json.dumps(bundle['repeat_rules'], sort_keys=True)
            if kept_run['rules'] != rules:
                kept_run['rules'], kept_run['graph'] = rules, build_graph(result['ontology'], bundle, kept_run['whole'])
        return result, bundle, kept_run['graph']

    def keep_job(job_id, job):
        """The job as it stands, on disk, so a restarted service can still say how it ended. Called under jobs_lock."""
        jobs_dir.mkdir(parents=True, exist_ok=True)
        kept = {'state': job['state'], 'events': job['events'], 'error': job['error'], 'code': job.get('code'),
                'saved_as': (job['result'] or {}).get('saved_as'), 'started_ns': job.get('started_ns')}
        partial = jobs_dir / f'{job_id}.json.part'
        partial.write_text(json.dumps(kept, ensure_ascii=False), encoding='utf-8')
        partial.replace(jobs_dir / f'{job_id}.json')   # a reader never sees half a file

    def job_from_disk(job_id):
        path = jobs_dir / f'{job_id}.json'
        if not path.exists():
            return None
        job = {**json.loads(path.read_text(encoding='utf-8')), 'result': None}
        if job['state'] == 'running':   # nothing in this process is running it: the service restarted in the middle
            return {**job, 'state': 'interrupted', 'error': interrupted()}
        run = output_dir / (job.pop('saved_as') or '')
        if job['state'] == 'done':
            if not SAVED_NAME.match(run.name) or not run.exists():
                return {**job, 'state': 'failed', 'error': tr('这次作业的结果文件已经不在了，请重新上传文件', 'The result file of this job is gone. Upload the file again')}
            job['result'] = json.loads(run.read_text(encoding='utf-8'))
        return job

    def decode_part(part):
        if not isinstance(part.get('content_base64'), str):
            raise SourceFileError(tr('请求缺少 content_base64（文件内容）', 'The request is missing content_base64 (the file content)'))
        try:
            data = base64.b64decode(part['content_base64'], validate=True)
        except (binascii.Error, ValueError):
            raise SourceFileError(tr('文件内容不是有效的 base64', 'The file content is not valid base64')) from None
        filename = str(part.get('filename') or '')
        suffix = Path(filename).suffix.lower()
        if suffix not in DOCUMENT_SUFFIXES + TABLE_SUFFIXES:
            raise SourceFileError(tr(f'只支持数据表（{" / ".join(TABLE_SUFFIXES)}）或文档（{" / ".join(DOCUMENT_SUFFIXES)}），不支持 {suffix or "无扩展名"} 文件', f'Only data tables ({" / ".join(TABLE_SUFFIXES)}) or documents ({" / ".join(DOCUMENT_SUFFIXES)}) are supported, not {suffix or "files without an extension"}'))
        return filename, data, suffix in DOCUMENT_SUFFIXES

    def parse_upload(payload):
        mode = payload.get('mode')
        if mode not in (None, 'org'):
            raise SourceFileError(tr('mode 只能不写，或写 org（组织架构）', 'mode can be left out or be org (organization chart)'))
        files = payload.get('files')
        if not isinstance(files, list):
            filename, data, is_document = decode_part(payload)
            if mode == 'org' and not is_document:
                raise SourceFileError(tr(f'组织架构模式目前只收文档（{" / ".join(DOCUMENT_SUFFIXES)}），不收数据表', f'Organization chart mode takes only documents ({" / ".join(DOCUMENT_SUFFIXES)}), not data tables'))
            bundle = (load_document_file if is_document else load_table_file)(filename, data, payload.get('purpose'))
            return ({**bundle, 'mode': mode} if mode else bundle), is_document
        if mode == 'org':
            raise SourceFileError(tr('组织架构模式一次只收一份文档', 'Organization chart mode takes one document at a time'))
        if not files:
            raise SourceFileError(tr('没有选择文件', 'No file was chosen'))
        parts = []
        for part in files:
            filename, data, is_document = decode_part(part if isinstance(part, dict) else {})
            if is_document:
                raise SourceFileError(tr(f'{Path(filename).name}：一次只能传数据表，或者单独传一份文档，不能混在一起', f'{Path(filename).name}: upload data tables, or a single document, not a mix'))
            parts.append((filename, data))
        return load_table_files(parts, payload.get('purpose')), False

    def previous_run(sha256, mode=None):
        """The latest verified earlier run of the same file in the same mode, so a rerun shows what changed."""
        for path in sorted(output_dir.glob('*.json'), reverse=True):
            if path.name.endswith('.bundle.json') or not SAVED_NAME.match(path.name):
                continue
            earlier = json.loads(path.read_text(encoding='utf-8'))
            if earlier['file']['sha256'] == sha256 and earlier.get('mode') == mode and earlier['ontology']['status'] == 'auto_built_verified':
                return earlier
        return None

    def finish_build(bundle, is_document, progress=None, previous=None, starter=None):
        """starter: the signed-in person who started the build; the datasets it stores are signed by them."""
        if bundle.get('mode') == 'org':
            return save_build(bundle, build_and_evaluate_org(bundle, gateway, progress), progress, previous, starter)
        if is_document:
            return save_build(bundle, build_and_evaluate_document(bundle, gateway, progress), progress, previous, starter)
        # the extra runs start together with the shown one, so three runs take about as long as one
        with ThreadPoolExecutor(max_workers=STABILITY_RUNS - 1) as pool:
            extra = [pool.submit(lang.carry(build_company_ontology), bundle, gateway, None, False) for _ in range(STABILITY_RUNS - 1)]
            result = build_and_evaluate(bundle, gateway, progress)
            if previous:
                # the new version's rows are held against what each earlier confirmation was confirmed on, before any question is answered
                recheck_data_anchors(result, bundle, memory_key(json.loads((output_dir / previous).read_text(encoding='utf-8'))), earlier_of(previous))
            if result['ontology']['status'] == 'auto_built_verified' and bundle['decision'] != DEFAULT_PURPOSE:
                # the person's own question is answered with the draft; the model's round of questions is on request
                if progress:
                    progress('questions', {})
                calls = result['ontology']['attempts']
                if len(calls) >= MAX_MODELER_ATTEMPTS:
                    from_data = sum(1 for a in calls if a.get('data_retry'))
                    used = tr(f'本次建模已用满 {MAX_MODELER_ATTEMPTS} 次调用', f'This modeling run has used all {MAX_MODELER_ATTEMPTS} calls') if not from_data else \
                        tr(f'本次建模已调用模型 {len(calls)} 次（其中 {from_data} 次是按数据检查结果重试），已到 {MAX_MODELER_ATTEMPTS} 次上限', f'This modeling run has called the model {len(calls)} times ({from_data} of them retries after data checks), reaching the limit of {MAX_MODELER_ATTEMPTS}')
                    answered = {'prompt_version': QUESTION_PROMPT_VERSION, 'model': None,
                                'asked_at': datetime.now(timezone.utc).isoformat(timespec='seconds'),
                                'items': [], 'answered': 0, 'total': 0,
                                'error': tr(f'{used}，目的问题尚未回答。可在“智能问答”中单独提问。', f'{used}; the goal question is not answered yet. Ask it on its own in Ask.')}
                else:
                    key = memory_key(json.loads((output_dir / previous).read_text(encoding='utf-8'))) if previous else bundle['file']['sha256']
                    # the person's own question is answered with what was already confirmed for this file: its codes' meanings and its repeated-key rules
                    unsaved = {'file': bundle['file'], 'mode': bundle.get('mode'), 'lineage': key, 'ontology': result['ontology']}
                    answered = ask_questions(result['ontology'], with_meanings(unsaved, bundle), gateway, purpose_only=True, derived=derived_of(key),
                                             card=card_cells(result, bundle, key=key))
                if answered['items'] or answered['error']:
                    result['evaluation']['asked'] = [answered]
            if result['ontology']['status'] == 'auto_built_verified':
                if progress:
                    progress('stability', {'total': STABILITY_RUNS - 1})
                result['evaluation']['stability'] = stability_of(result['ontology'], [extra_result(f) for f in extra])
        return save_build(bundle, result, progress, previous, starter)

    def extra_result(future):
        try:
            return future.result()
        except Exception as exc:   # an extra run is evidence, not the answer: its failure is counted, the upload goes on
            return {'status': 'failed', 'error': f'{type(exc).__name__}: {failure_reason(exc)}'[:200]}

    def data_checks(ontology, bundle, starter=None):
        """Every source table goes into the workspace file beside the runs, and each drafted identity is checked over the
        stored rows. A failed check stays in the result as failed; a check that cannot run is returned as an error the
        person sees, and the upload goes on."""
        try:
            set_actor(starter)   # a build runs in the starter's name even on a job's own thread, which has no request behind it
            act_as(starter)   # and is the starter's work (reader_rows)
            who = starter['display_name'] if starter and starter['id'] is not None else 'system'
            conn = open_workspace(output_dir / 'workspace.sqlite')
            try:
                return check_bundle(conn, ontology, bundle, bundle['file']['name'], who=who)
            finally:
                conn.close()
        except Exception as exc:   # the checks are evidence on top of the build: their failure is shown, not fatal
            return {'tables': [], 'keys': [], 'error': f'{type(exc).__name__}: {failure_reason(exc)}'[:300]}

    def save_build(bundle, result, progress=None, previous_name=None, starter=None):
        stopped = [e for a in result['ontology']['attempts'] for e in a['errors'] if e['code'] == 'model_blocked']
        outage = [e['message'] for a in result['ontology']['attempts'] for e in a['errors'] if e['code'] == 'model_request_failed']
        if result['ontology']['status'] != 'auto_built_verified' and stopped:   # the model was switched off or its month's limit was reached: a 503 in the block's own words
            return 503, {'error': stopped[-1]['message'], **({'code': stopped[-1]['blocked']} if stopped[-1].get('blocked') else {})}
        if result['ontology']['status'] != 'auto_built_verified' and outage:
            return 502, {'error': model_failure_text(outage[-1])}
        now = datetime.now(timezone.utc)
        name = f'{now.strftime("%Y%m%dT%H%M%S")}{now.microsecond // 1000:03d}Z-{bundle["file"]["sha256"][:8]}.json'
        output_dir.mkdir(parents=True, exist_ok=True)
        if previous_name:   # the person said this is the next version of that run: its judgements carry over
            earlier = json.loads((output_dir / previous_name).read_text(encoding='utf-8'))
            result['lineage'] = memory_key(earlier)
            if result['ontology']['status'] == 'auto_built_verified' and earlier['ontology']['status'] == 'auto_built_verified' \
                    and result['file'].get('kind') != 'document' and earlier['file'].get('kind') != 'document':
                earlier_bundle = json.loads((output_dir / previous_name.replace('.json', '.bundle.json')).read_text(encoding='utf-8'))
                result['version'] = version_diff(earlier, earlier_bundle, result, bundle)
        previous = previous_run(bundle['file']['sha256'], bundle.get('mode'))
        if previous and result['ontology']['status'] == 'auto_built_verified':
            result['previous'] = {'saved_as': previous['saved_as'], 'started_at': previous['started_at'], 'purpose': previous.get('purpose'),
                                  'counts': {'types': len(previous['ontology']['object_types']), 'relations': len(previous['ontology']['relations'])},
                                  'diff': compare_ontologies(previous['ontology'], result['ontology'])}
        confirmed = output_dir / 'references' / f"{memory_key(result)}.json"
        if confirmed.exists() and result['ontology']['status'] == 'auto_built_verified':
            # a person confirmed an earlier run of this file: compare against that judgement without being asked
            ref = json.loads(confirmed.read_text(encoding='utf-8'))
            result['evaluation']['reference'] = {'name': tr('你确认过的本体', 'The ontology you confirmed'), 'confirmed': True, 'confirmed_at': ref['confirmed_at'], 'confirmed_by': ref.get('confirmed_by'),
                                                 'purpose': ref.get('purpose'),   # what the judgement was made for; this upload may be for something else
                                                 'compared_at': datetime.now(timezone.utc).isoformat(timespec='seconds'),
                                                 'diff': compare_ontologies(parse_reference(ref['reference']), result['ontology']),
                                                 'suggested': prefill_from_reference(result['ontology'], ref['reference'])}
        accepted = output_dir / 'acceptance' / f"{memory_key(result)}.json"
        if accepted.exists() and result['ontology']['status'] == 'auto_built_verified' and result['file'].get('kind') != 'document':
            # the questions a person fixed for this file: the same queries, so two runs can be judged on the same thing
            with runs_lock:
                saved = json.loads(accepted.read_text(encoding='utf-8'))
                result['evaluation']['acceptance'] = reviewed_acceptance(result, bundle, saved['items'])
                accepted.write_text(json.dumps({**saved, 'items': result['evaluation']['acceptance']['items']}, ensure_ascii=False, indent=1), encoding='utf-8')
        if result['file'].get('kind') != 'document':
            result['data_checks'] = data_checks(result['ontology'], bundle, starter)   # also for a draft that failed the model checks
            if previous_name and result['data_checks'].get('tables'):
                waiting_relations = recheck_workspace_anchors(result, name, result['lineage'], earlier_of(previous_name))
                suggested = (result['evaluation'].get('reference') or {}).get('suggested')
                if suggested and waiting_relations:
                    suggested['relations'] = {k: v for k, v in suggested['relations'].items() if k not in waiting_relations}
        if result['ontology']['status'] == 'auto_built_verified' and result['file'].get('kind') != 'document':
            result['evaluation']['rules'] = rules_state(result, bundle)
            result['evaluation']['derived'] = derived_of(memory_key(result))
            if form_state(result):
                result['evaluation']['form'] = form_state(result)
        result['saved_as'] = name
        write_run((output_dir / name), result)
        # the uploaded rows stay on this machine so later questions can be answered from them
        (output_dir / name.replace('.json', '.bundle.json')).write_text(json.dumps(bundle, ensure_ascii=False), encoding='utf-8')
        return 200, result
    def write_back(path, change):
        """Apply one change to the run as it is on disk now: whatever was saved while the model was thinking stays."""
        with runs_lock:
            result = json.loads(path.read_text(encoding='utf-8'))
            change(result)
            write_run(path, result)
        return result

    ANSWER_PARTS = ('derive', 'reason', 'answer', 'path', 'status', 'evidence', 'refused_by_card', 'reason_from_model', 'unmet', 'upstream', 'understood')   # what answering again replaces

    def answers_again(name, because):
        """After something an answer was worked out from has changed (a code's meaning confirmed, a rule chosen for a
        repeated key), work out again, by code alone, every question of this run that has a query. An answer that comes
        out differently is replaced and carries `rerun`: what changed and what it said before. One that comes out the
        same is left alone. The check's finding that rows of a key disagree is marked settled where "keep the latest"
        now leaves one row. Answers a person accepted as fixed questions are theirs and are not touched. An answer that
        comes out as it first was says nothing of the change."""
        result, bundle, graph = kept(name)
        reviewed = without_wrong(result['ontology'], (result.get('confirmation') or {}).get('decisions'))
        derived, cells = derived_of(memory_key(result)), card_cells(result, bundle, graph)
        settled = settled_by_latest(result['ontology'], bundle, graph)
        answer_with = make_answerer(result, bundle, reviewed, derived, cells, graph)

        def again(item):
            if not isinstance(item.get('query'), dict) or item.get('status') == 'needs_derived':
                return item
            now = answer_with(item['query'], item['question'], item.get('definitions_used'), check=not item.get('edited'), told=item.get('definitions_told') or [])
            said = lambda x: json.dumps([x.get(k) for k in ('status', 'answer', 'reason')], sort_keys=True, ensure_ascii=False)   # what a person reads as the answer
            replaced = {**{k: v for k, v in item.items() if k not in (*ANSWER_PARTS, 'rerun')}, **now}
            was = (item.get('rerun') or {}).get('was') or {k: item[k] for k in ('status', 'answer', 'reason') if k in item}
            if said(now) == said(was):   # unchanged, or back to what it first said: the evidence is kept up to date and nothing is announced
                return replaced if 'rerun' in item or json.dumps(now.get('evidence'), sort_keys=True) != json.dumps(item.get('evidence'), sort_keys=True) else item
            reasons = list(dict.fromkeys([*(item.get('rerun') or {}).get('because', []), because]))
            return {**replaced, 'rerun': {'because': reasons, 'was': was}}

        def round_again(answered):
            items = [again(i) for i in answered.get('items') or []]
            return {**answered, 'items': items, 'answered': sum(i['status'] == 'answered' for i in items)}

        def change(run):
            evaluation = run['evaluation']
            if evaluation.get('questions'):
                evaluation['questions'] = round_again(evaluation['questions'])
            if evaluation.get('asked'):
                evaluation['asked'] = [round_again(r) for r in evaluation['asked']]
            fit = evaluation.get('data_fit')
            if fit and fit.get('identity_conflicts'):
                fit['identity_conflicts'] = [{**{k: v for k, v in c.items() if k != 'settled'}, **({'settled': 'keep_latest'} if (c['type'], c['source'], c['identity']) in settled else {})}
                                             for c in fit['identity_conflicts']]
        return write_back(output_dir / name, change)

    def recompute_warning(name, because):
        """Work the answers out again after something was saved. What was saved stays saved whatever happens here: a failure
        is returned as the words to show beside it, never as a failed save."""
        try:
            if json.loads((output_dir / name).read_text(encoding='utf-8'))['ontology']['status'] != 'auto_built_verified':
                return None   # a blocked draft has no answers to work out again
            answers_again(name, because)
        except Exception as exc:
            return tr(f'已保存，但这次运行里已有的答案没能按它重算：{type(exc).__name__}: {failure_reason(exc)}', f'Saved, but the answers already in this run could not be recomputed with it: {type(exc).__name__}: {failure_reason(exc)}')[:300]
        return None

    gate = Gate(output_dir / 'workspace.sqlite', port, origins, no_auth, trusted_proxies, demo=demo)

    class Handler(BaseHTTPRequestHandler):
        timeout = 15   # seconds the service waits on one read from a client, so a connection that sends nothing does not hold a thread

        def version_string(self):
            return 'ontopoc'   # no software name or version in the Server header

        def log_message(self, format, *args):
            pass

        def end_headers(self):
            for name, value in SECURITY_HEADERS:
                if name == 'Content-Security-Policy' and getattr(self, 'serving_page', False):
                    value = PAGE_CSP
                self.send_header(name, value)
            super().end_headers()

        def page_get(self):
            """A file of the built page, or index.html for a route of the page itself; the page signs in through /api, so these need no session."""
            try:
                path = unquote(urlsplit(self.path).path)
            except (ValueError, UnicodeError):
                path = ''
            target = None
            if '\x00' not in path and path.startswith('/'):
                candidate = (page_dir / path.lstrip('/')).resolve()
                if candidate == page_dir or page_dir in candidate.parents:
                    target = candidate
            if target is not None and target.is_dir():
                target = target / 'index.html'
            if target is None or not target.is_file():
                if target is None or PurePosixPath(path).suffix:   # an asset-like path that is not there is a 404, not the page
                    self.send_error(404)
                    return
                target = page_dir / 'index.html'
                if not target.is_file():
                    self.send_error(404)
                    return
            try:
                body = target.read_bytes()
            except OSError as exc:   # a file of the build this account cannot read: an error reply, not a dropped connection
                print(f'page file {target.name} not served: {exc}', file=sys.stderr, flush=True)
                self.send_error(404)
                return
            self.serving_page = True
            self.send_response(200)
            kind = mimetypes.guess_type(target.name)[0] or 'application/octet-stream'
            self.send_header('Content-Type', kind + '; charset=utf-8' if kind.startswith('text/') or kind.endswith(('javascript', 'json')) else kind)
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control', 'no-cache' if target.suffix == '.html' else 'public, max-age=31536000, immutable' if target.parent.name == 'assets' else 'no-cache')
            self.end_headers()
            self.serving_page = False   # the relaxed policy is for this reply only
            self.wfile.write(body)

        def reply(self, status, payload, headers=None):
            status, payload = rights.refusal_in(status, payload)   # a confirmation a custom role withheld, refused at its writer (rights.withheld)
            if api_v1.owns(urlsplit(self.path).path):
                status, payload = api_v1.wrapped(status, payload)   # a refusal from the gate or the body reader, in v1's error envelope
            if status < 300 and self.command == 'POST' and self.path in LOGGED_WRITES:
                self.note_write()   # before the answer goes out: whoever sees it saved can find its line
            if model_text.ENABLED:   # tests only: model text out only where allowed (model_text.py)
                try:
                    model_text.check('http', f"{self.command} {urlsplit(self.path).path}", payload)
                except model_text.ModelTextLeak:   # a refusal with a reason, never a dropped connection; the leak stays listed, so the test still fails
                    status, payload, headers = 500, {'error': tr('回答里有不能这样显示的文字，没有发出', 'The reply held text that may not be shown this way, so it was not sent')}, None
            if status == 503 and isinstance(payload, dict) and 'code' not in payload and (blocked := blocked_code(payload.get('error'))):
                payload = {**payload, 'code': blocked}   # a refusal in the words of a blocked model call says which block (model_off, model_cap)
            body = json.dumps(payload, ensure_ascii=False).encode('utf-8', 'replace')   # a lone surrogate a request carried, quoted back, is a ?, never a dropped connection
            self.send_response(status)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control', 'no-store')
            for name, value in (headers or {}).items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(body)

        def org_diagrams(self, name, query):
            """/api/ontology/runs/<run>/export/mermaid?years=2016-2022&format=json: the organisation map as Mermaid."""
            path = output_dir / name
            if not SAVED_NAME.match(name) or not path.exists():
                self.reply(404, {'error': tr('找不到这次运行', 'Run not found')})
                return
            result = json.loads(path.read_text(encoding='utf-8'))
            if result.get('mode') != 'org':
                self.reply(400, {'error': tr('只有组织架构模式的运行能导出组织图', 'Only a run in organization chart mode can export an org chart')})
                return
            span = (query.get('years') or [''])[0]
            found = re.fullmatch(r'(\d{4})-(\d{4})', span)
            if span and not found:
                self.reply(400, {'error': tr('years 写成 2016-2022 这样的年份段', 'years must be a span like 2016-2022')})
                return
            files = org_mermaid(result['ontology'], (result.get('confirmation') or {}).get('decisions'),
                                (int(found[1]), int(found[2])) if found else None)
            if (query.get('format') or [''])[0] == 'json':
                self.reply(200, {'files': files})
                return
            packed = io.BytesIO()
            with zipfile.ZipFile(packed, 'w', zipfile.ZIP_DEFLATED) as z:
                for file_name, text in files.items():
                    z.writestr(file_name, text.encode('utf-8'))
            self.reply_file(packed.getvalue(), 'application/zip', tr(f"{name.split('.')[0]}-组织图{('-' + span) if span else ''}.zip", f"{name.split('.')[0]}-org-chart{('-' + span) if span else ''}.zip"))

        def card_page(self, name, tail):
            """/api/ontology/runs/<run>/open-items: what is still to be settled with the client, and what the client has
            answered; /card: the data-meaning card. Both from the kept run; a run with no rows to read has neither."""
            try:
                found = workspace_run(name) if tail == 'open-items' else card_run(name)
                body = code_reply(found) if tail == 'open-items' else card_for(found)[0]
            except FileNotFoundError:
                self.reply(404, {'error': tr('找不到这次运行，可能已经被删掉了', 'Run not found; it may have been deleted')})
                return
            self.reply(200, body)

        def reply_files(self, files, query, name, zip_name):
            """The files of an export as a zip to download, or as JSON with ?format=json."""
            if (query.get('format') or [''])[0] == 'json':
                self.reply(200, {'files': files})
                return
            packed = io.BytesIO()
            with zipfile.ZipFile(packed, 'w', zipfile.ZIP_DEFLATED) as z:
                for file_name, text in files.items():
                    z.writestr(file_name, text.encode('utf-8'))
            self.reply_file(packed.getvalue(), 'application/zip', f"{name.split('.')[0]}-{zip_name}.zip")

        def reply_file(self, body, content_type: str, filename: str, headers: dict | None = None):
            """A file to download: `body` bytes, or an open binary file (a big download written to a temporary file: downloads), sent in pieces and closed.
            The file name without control or format characters (plain_name: a U+202E would turn it around)."""
            try:
                size = len(body) if isinstance(body, (bytes, bytearray)) else body.seek(0, io.SEEK_END)
                if model_text.ENABLED:   # tests only: a zip (an .xlsx is one) member by member, a CSV cell by cell (model_text.file_payload)
                    whole = body if isinstance(body, (bytes, bytearray)) else (body.seek(0), body.read())[1]
                    model_text.check('http', f"{self.command} {urlsplit(self.path).path}", model_text.file_payload(content_type, whole, headers))
                self.send_response(200)
                self.send_header('Content-Type', content_type)
                self.send_header('Content-Length', str(size))
                self.send_header('Content-Disposition', f"attachment; filename*=UTF-8''{url_quote(plain_name(filename))}")
                self.send_header('Cache-Control', 'no-store')
                for key, value in (headers or {}).items():
                    self.send_header(key, value)
                self.end_headers()
                if isinstance(body, (bytes, bytearray)):
                    self.wfile.write(body)
                else:
                    body.seek(0)
                    shutil.copyfileobj(body, self.wfile, 1 << 20)
            finally:
                if not isinstance(body, (bytes, bytearray)):
                    body.close()

        def local_request(self):
            try:
                host = urlsplit('http://' + self.headers.get('Host', '')).hostname
                origin = self.headers.get('Origin')
                parsed = urlsplit(origin) if origin else None
                if host not in {'127.0.0.1', 'localhost'} or (parsed and (
                        parsed.scheme != 'http' or parsed.hostname not in {'127.0.0.1', 'localhost'})):
                    raise ValueError('local only')
                return True
            except ValueError:
                self.reply(403, {'error': tr('仅允许本机请求。', 'Only requests from this machine are allowed.')})
                return False

        def workspace_get(self):
            """/api/workspace/datasets, /api/workspace/datasets/<name>?version=N: the workspace's datasets, which belong to no run;
            /api/workspace/tasks: modelling jobs and dataset uploads, newest first."""
            url = urlsplit(self.path)
            conn = open_workspace(output_dir / 'workspace.sqlite')
            try:
                if url.path == '/api/workspace/datasets':
                    self.reply(200, {'datasets': list_datasets(conn, self.user)})
                    return
                if url.path == '/api/workspace/tasks':
                    with jobs_lock:
                        running = {job_id for job_id, job in jobs.items() if job['state'] == 'running'}
                    tasks, unreadable = list_tasks(conn, jobs_dir, running, self.user)
                    self.reply(200, {'tasks': tasks, 'unreadable': unreadable})
                    return
                if url.path.startswith('/api/workspace/datasets/'):
                    query = parse_qs(url.query)
                    version, page = (query.get('version') or [None])[0], (query.get('page') or ['1'])[0]
                    if any(v is not None and not re.fullmatch(r'[0-9]{1,9}', v) for v in (version, page)):
                        self.reply(400, {'error': tr('版本和页码要写成数字', 'The version and page must be numbers')})
                        return
                    name = unquote(url.path[len('/api/workspace/datasets/'):])
                    if (query.get('format') or [''])[0] in ('csv', 'xlsx'):   # a download of the rows: a CSV, or an Excel workbook that keeps text as text
                        if dataset_hidden(conn, name, self.user):   # not found, before anything is said about what a viewer may do with it
                            self.reply(404, {'error': tr('没有这个数据集或这个版本', 'There is no such dataset or version')})
                            return
                        if self.user['role'] == 'viewer':
                            self.reply(403, {'error': tr('查看者读不到数据集的行：数据要通过你能看到的对象类型来读', 'A viewer cannot read the rows of a dataset: read data through the object types you can see')})
                            return
                        excel = query['format'][0] == 'xlsx'
                        conn.execute('BEGIN')   # one read: the file, the cells it changes and the headers that say what it is, of the same version
                        try:
                            made = (dataset_xlsx if excel else dataset_csv)(conn, name, int(version) if version else None, self.user)
                            changed = xlsx_changes(conn, name, int(version) if version else None, self.user) if excel and made else None   # the cells the workbook could not hold as they are
                            drafted = download_headers(conn, name, int(version) if version else None, self.user)   # a set the case drafter wrote: said in a header too
                        finally:
                            conn.execute('COMMIT')
                        if made is None:
                            self.reply(404, {'error': tr('没有这个数据集或这个版本', 'There is no such dataset or version')})
                        else:
                            self.reply_file(made[1], XLSX_TYPE if excel else 'text/csv; charset=utf-8', made[0], {**drafted, **({
                                'X-OntoPoc-Changed-Cells': str(changed['cells']), 'X-OntoPoc-Changed-Cells-First': url_quote(json.dumps(changed['first'], ensure_ascii=False))} if changed else {})} or None)
                        return
                    conn.execute('BEGIN')   # one read: the version, its rows and the model-written marks it carries (model_written_columns)
                    try:
                        found = dataset_detail(conn, name, int(version) if version else None, int(page), self.user)
                    finally:
                        if conn.in_transaction:
                            conn.execute('COMMIT')
                    self.reply(*((200, found) if found else (404, {'error': tr('没有这个数据集或这个版本', 'There is no such dataset or version')})))
                    return
            finally:
                conn.close()
            self.reply(404, {'error': lang.unknown_endpoint()})

        def workspace_stage(self):
            """POST /api/workspace/datasets/stage: the body is one table file itself (Content-Type application/octet-stream, which no plain form sends), its name
            in X-Filename (percent-encoded UTF-8). Written to the staging directory a chunk at a time, never whole in memory; the answer {staged, filename, bytes}
            is what an upload or its preview names ({staged: id} in place of content_base64). Refused past ONTOPOC_UPLOAD_MAX_BYTES (413, the body read and
            thrown away after the answer: drain) and when the disk has no room (507)."""
            try:
                length = int(self.headers.get('Content-Length', ''))
            except ValueError:
                self.reply(411, {'error': tr('要写明文件的长度（Content-Length）', 'Give the file length (Content-Length)')})
                return
            if length < 0:
                self.reply(400, {'error': tr('文件的长度（Content-Length）不对', 'The file length (Content-Length) is not valid')})
                return
            if self.headers.get('Content-Type', '').split(';')[0].strip().lower() != 'application/octet-stream':
                self.reply(415, {'error': tr('暂存文件要用 application/octet-stream 发送文件本身', 'Send the file itself, as application/octet-stream')})
                return
            handler = self

            class Body:   # what stage_file reads: the request's body, marked read once a byte of it is
                def read(self, n):
                    handler.body_read = True
                    return handler.rfile.read(n)
            conn = open_workspace(output_dir / 'workspace.sqlite')
            try:
                answer = stage_file(conn, Body(), length, unquote(self.headers.get('X-Filename', '')), self.user)
            except StageRefused as exc:
                self.reply(exc.status, {'error': str(exc)})
                return
            finally:
                conn.close()
            self.reply(200, answer)

        def workspace_upload(self, preview: bool = False):
            """POST /api/workspace/datasets/upload {who, files: [{filename, content_base64, target?, mode?, key_columns?, name?} or {staged, target?, mode?, …}]}. With
            preview (/upload/preview) nothing is written: the answer is what the upload would send back to needs another look (upload_preview). A staged file is
            read before the upload lock is taken; one above the old caps then waits for a heavy-work slot, taken before the lock."""
            prepared = None
            try:
                payload = self.read_json()
                if payload is None:
                    return
                parts = payload.get('files')
                if not isinstance(parts, list):
                    raise ValueError(tr('请求里要有 files 列表', 'The request needs a files list'))
                conn = open_workspace(output_dir / 'workspace.sqlite')
                try:
                    prepared = prepare_upload(conn, parts, self.user, preview)   # outside the lock: staged files are read here
                    if preview:
                        with runs_lock:   # no write lands while the file is copied and the upload is tried on the copy
                            answer = moved_by_upload(output_dir / 'workspace.sqlite', parts, self.signer(payload, 'who'), self.user, prepared=prepared)
                        self.reply(200, answer)
                        return
                    busy = lambda exc: heavy_work.TooBusy(exc.retry, exc.mine)
                    with (heavy_work.slot(heavy_work.who_of(self.user), refused=busy) if heavy_upload(prepared) else nullcontext()), runs_lock:
                        results = upload_datasets(conn, parts, self.signer(payload, 'who'), self.user, prepared=prepared)
                finally:
                    release_upload(prepared)
                    conn.close()
            except UploadRefused as exc:
                self.reply(exc.status, {'error': str(exc), 'files': {str(i): m for i, m in exc.files.items()}})
                return
            except rights.RightsRefused as exc:   # a dataset that backs a type this person may not edit (rights.may_write_dataset)
                self.reply(exc.status, {'error': str(exc), **({'code': exc.code} if exc.code else {})})
                return
            except PreviewTooLarge as exc:   # the page says so and asks before the upload, which is still made
                self.reply(400, {'error': str(exc), 'preview_unavailable': True})
                return
            except (ValueError, UnicodeError, RowCountMismatch) as exc:
                self.reply(400, {'error': str(exc)})
                return
            self.reply(200, {'results': results})

        def workspace_stage_discard(self):
            """POST /api/workspace/datasets/stage/discard {staged: [id, …]}: the asker's own staged files among them removed, when the page lets an upload go.
            {discarded: how many}; anyone else's ids are left and not counted."""
            payload = self.read_json()
            if payload is None:
                return
            ids = payload.get('staged')
            if not isinstance(ids, list):
                self.reply(400, {'error': tr('要写明暂存文件的编号列表（staged）', 'Give the list of staged file ids (staged)')})
                return
            conn = open_workspace(output_dir / 'workspace.sqlite')
            try:
                self.reply(200, {'discarded': discard_staged(conn, ids, self.user)})
            finally:
                conn.close()

        def workspace_delete(self):
            """POST /api/workspace/datasets/delete {who, name}: remove a dataset with all its versions, unless something reads it (409, naming what)."""
            try:
                payload = self.read_json()
                if payload is None:
                    return
                name = payload.get('name')
                if not isinstance(name, str) or not name:
                    raise ValueError(tr('要写明数据集的名字（name）', 'Say the dataset name (name)'))
                with runs_lock:
                    conn = open_workspace(output_dir / 'workspace.sqlite')
                    try:
                        if dataset_hidden(conn, name, self.user):   # a dataset they may not see is not there to delete, and its readers are not named to them
                            self.reply(404, {'error': tr('没有这个数据集', 'There is no such dataset')})
                            return
                        verdict = rights.may_write_dataset(conn, self.user, name)   # the rows of a type follow its edit list, before its readers are named
                        if not verdict.ok:
                            self.reply(403, {'error': verdict.text, 'code': verdict.code})
                            return
                        readers = dataset_readers(conn, [p for p in output_dir.glob('*.json') if SAVED_NAME.match(p.name)], name, self.user)
                        try:
                            deleted = delete_dataset(conn, name, self.signer(payload, 'who'), readers)
                        except KeyError:
                            self.reply(404, {'error': tr('没有这个数据集', 'There is no such dataset')})
                            return
                        except ValueError as exc:
                            self.reply(409, {'error': str(exc), 'readers': readers})
                            return
                    finally:
                        conn.close()
            except (ValueError, UnicodeError) as exc:
                self.reply(400, {'error': str(exc)})
                return
            self.reply(200, deleted)

        def workspace_own(self, confirming: bool):
            """POST /api/workspace/datasets/own {who, name, version, columns}: the uploader of a version asks to own the model-written words of named columns they
            changed; POST /api/workspace/datasets/own/confirm {who, name, version}: another builder or an admin confirms, and the mark comes off those columns. Both are
            logged (workspace_datasets.own_words, confirm_own). 403 for the wrong person, 409 when there is nothing to own or confirm."""
            try:
                payload = self.read_json()
                if payload is None:
                    return
                with runs_lock:   # the lock an upload takes: the version owned is the one read
                    conn = open_workspace(output_dir / 'workspace.sqlite')
                    try:
                        if confirming:
                            done = confirm_own(conn, payload.get('name'), payload.get('version'), self.signer(payload, 'who'), self.user)
                        else:
                            done = own_words(conn, payload.get('name'), payload.get('version'), payload.get('columns'), self.signer(payload, 'who'), self.user)
                    except OwnRefused as exc:
                        self.reply(exc.status, {'error': str(exc)})
                        return
                    finally:
                        conn.close()
            except (ValueError, UnicodeError) as exc:
                self.reply(400, {'error': str(exc)})
                return
            cells = done.pop('cells', [])
            if model_text.ENABLED and confirming:   # tests only: words two people said are the uploader's own, by the named act, are theirs from now on (model_text.owned)
                model_text.owned(cells)
            self.reply(200, done)

        def types_get(self):
            """/api/workspace/types, /types/<id>, /types/<id>/objects?page=N, /types/<id>/log: the object types of the workspace (a viewer sees the confirmed ones)."""
            url = urlsplit(self.path)
            parts = [unquote(p) for p in url.path[len('/api/workspace/types'):].split('/') if p]
            page = (parse_qs(url.query).get('page') or ['1'])[0]
            if not re.fullmatch(r'[0-9]{1,9}', page):
                self.reply(400, {'error': tr('页码要写成数字', 'The page must be a number')})
                return
            conn = open_workspace(output_dir / 'workspace.sqlite')
            try:
                if not parts:
                    with needed_questions._one_moment(conn):   # one read: a type is never listed and counted as hidden at once
                        body = {'types': list_types(conn, self.user), 'hidden': hidden_type_count(conn, self.user)}
                elif len(parts) == 1:
                    body = type_page(conn, parts[0], self.user)
                    blocked = rights.blocked(conn, self.user, 'type', parts[0])   # a custom role or an edit list keeps this builder from editing it: said in place of the Edit button
                    if blocked:
                        body = {**body, 'edit_blocked': blocked}
                elif len(parts) == 2 and parts[1] == 'objects':
                    conn.execute('BEGIN')   # one read: the rows and the model-written marks of the same version (model_written_columns)
                    try:
                        with derived_time_limit(conn):
                            body = type_objects(conn, parts[0], int(page), self.user)
                    finally:
                        if conn.in_transaction:   # a read stopped for time has ended it already
                            conn.execute('COMMIT')
                elif len(parts) == 2 and parts[1] == 'log':
                    body = {'log': type_log(conn, parts[0], self.user)}
                elif len(parts) == 2 and parts[1] == 'uses':   # what uses this type, and the data it stands on
                    body = type_uses(conn, parts[0], self.user)
                elif len(parts) == 2 and parts[1] == 'views':   # the views of this type and, for a builder, what a form for a new one offers
                    body = {'views': list_views(conn, parts[0], self.user), 'form': None if self.user is not None and self.user['role'] == 'viewer' or self._kept(conn, parts[0]) else view_form(conn, parts[0], self.user)}
                elif len(parts) == 2 and parts[1] == 'derived':   # the derived properties of this type and, for a builder, what a form for a new one offers
                    with derived_time_limit(conn):
                        listed = list_derived(conn, parts[0], self.user)
                    body = {'derived': listed, 'form': None if self.user is not None and self.user['role'] == 'viewer' or self._kept(conn, parts[0]) else derived_form(conn, parts[0], self.user, llm.model)}
                elif len(parts) == 4 and parts[1] == 'derived' and parts[3] == 'log':   # what happened to one of them and the confirmations it has had
                    body = derived_log(conn, parts[0], parts[2], self.user)
                elif len(parts) == 2 and parts[1] == 'download':   # its rows as .xlsx with a provenance sheet: one read, rolled back; nothing written (downloads)
                    data, kind, filename, headers = downloads.read_once(conn, lambda: downloads.type_file(conn, parts[0], self.user))
                    self.reply_file(data, kind, filename, headers or None)
                    return
                else:
                    self.reply(404, {'error': lang.unknown_endpoint()})
                    return
            except (TypeRefused, downloads.DownloadRefused) as exc:
                self.reply(exc.status, {'error': str(exc)})
                return
            finally:
                conn.close()
            self.reply(200, body)

        def types_post(self):
            """POST /api/workspace/types (create), /types/update, /types/meanings, /types/confirm, /types/key-check, /types/suggest, /types/views (+ /update, /confirm):
            see object_types.py and object_views.py. A refusal
            of who (confirming one's own proposal) is a 403, a stale version a 409, the rest a 400 that says what is wrong."""
            route = self.path[len('/api/workspace/types'):]
            try:
                payload = self.read_json(dbt_import.body_limit() if route == '/dbt-import' else MAX_BODY)   # a dbt manifest is a file of its own size, sent as a JSON string
                if payload is None:
                    return
                who = self.signer(payload, 'who')
                conn = open_workspace(output_dir / 'workspace.sqlite')
                try:
                    edited = self._edited_type(conn, route, payload, self.user)
                    if edited is not None:   # an edit of a type, its views, derived properties or meanings: its edit list decides (rights), on a type this person may open
                        rights.refuse_unless(conn, self.user, 'type', edited, TypeRefused, detail=lambda code: {'code': code})
                    if route == '/dbt-import':   # read outside the lock; the preview (on a copy) and the apply run under it (dbt_import)
                        body = dbt_import.import_manifest(output_dir / 'workspace.sqlite', payload, who, self.user, runs_lock)
                    elif route == '/suggest':   # the model takes up to two minutes: asked without the lock, its answer is written under it (suggest_types)
                        if model_missing(gateway):
                            self.reply(503, {'error': no_key()})
                            return
                        body = suggest_types(conn, gateway, payload.get('datasets'), payload.get('purpose') or '', who, datetime.now(timezone.utc).isoformat(timespec='seconds'),
                                             self.user, runs_lock)
                    elif route == '/meanings-draft':   # the assistant's Meanings mode: one bounded call over counts, nothing saved (type_meaning_draft)
                        if model_missing(gateway):
                            self.reply(503, {'error': no_key()})
                            return
                        body = draft_type_meanings(conn, gateway, payload.get('id'), self.user, payload.get('hint'))
                    elif route in ai_properties.ROUTES:   # an AI-generated derived property: the model is asked without the lock an upload needs, a definition is written under it
                        body = ai_properties.act(conn, route, payload, who, self.user, llm, runs_lock)
                    else:
                        with runs_lock:   # the lock an upload takes: a check and the write that stands on it are not split by new data
                            if route == '':
                                body = create_type(conn, payload, who, self.user)
                            elif route == '/update':
                                body = update_type(conn, payload, who, self.user)
                            elif route == '/meanings':
                                body = propose_meanings(conn, payload, who, self.user)
                            elif route == '/confirm':
                                body = confirm_element(conn, payload, who, self.user)
                            elif route == '/conflict-note':   # "known: asked <who>" on two rules that disagree, for a second person to confirm (cited_rules)
                                body = cited_rules.record_note(conn, payload, who, self.user)
                            elif route == '/conflict-note/confirm':
                                body = cited_rules.confirm_note(conn, payload, who, self.user)
                            elif route == '/views':
                                body = create_view(conn, payload, who, self.user)
                            elif route == '/views/update':
                                body = update_view(conn, payload, who, self.user)
                            elif route == '/views/confirm':
                                body = confirm_view(conn, payload, who, self.user)
                            elif route in ('/derived', '/derived/update', '/derived/confirm', '/derived/trial'):
                                with derived_time_limit(conn):
                                    body = {'/derived': create_derived, '/derived/update': update_derived, '/derived/confirm': confirm_derived,
                                            '/derived/trial': lambda c, p, w, u: trial_payload(c, p, u)}[route](conn, payload, who, self.user)
                            elif route == '/derived/shape':
                                body = derived_shape(conn, payload, self.user)
                            elif route == '/derived/expression':
                                body = check_derived_expression(conn, payload, self.user)
                            elif route == '/key-check':
                                body = key_preview(conn, payload.get('dataset'), payload.get('key'), self.user)
                            elif route == '/privacy':
                                whole_type_row(conn, payload.get('id'), self.user)   # a type this person may not see is not there for them; one with a column kept from them is not theirs to mark
                                body = set_values_hidden(conn, str(payload.get('id')), str(payload.get('column')), payload.get('hide_values'), who)
                            else:
                                self.reply(404, {'error': lang.unknown_endpoint()})
                                return
                finally:
                    conn.close()
            except SelfConfirmation as exc:
                self.reply(403, {'error': str(exc)})
                return
            except TypeRefused as exc:
                self.reply(exc.status, {'error': str(exc), **(exc.detail or {})})
                return
            except (ValueError, UnicodeError) as exc:
                self.reply(400, {'error': str(exc)})
                return
            self.reply(200, body)

        @staticmethod
        def _edited_type(conn, route: str, payload: dict, user: dict | None) -> str | None:
            """The type a POST under /api/workspace/types edits, when it is one this edit-list check covers and the type is there: its own fields, meanings and
            privacy marks ({id}), a new view or derived property ({type}), a view's or a derived property's edit and the AI work on a derived property
            (labelling, recomputing, drawing and reviewing rows: {type}). A type this person
            may not open is left to the route's own refusal, so a refusal never names who edits it."""
            if not isinstance(payload, dict):
                return None
            if route in ('/update', '/meanings', '/privacy'):
                given = payload.get('id')
            elif route in ('/views', '/derived', '/derived/update', '/derived/ai', '/derived/ai/update', '/derived/ai/label', '/derived/ai/recompute', '/derived/ai/draw',
                           '/derived/ai/review'):   # the AI routes name the derived property's type, as its edit does
                given = payload.get('type')
            elif route == '/views/update':
                row = element_row(conn, view_id(payload['id'])) if isinstance(payload.get('id'), str) else None
                given = json.loads(row['content_json'] or '{}').get('type') if row and row.get('content_json') else None
            else:
                return None
            return given if isinstance(given, str) and rights.visible(conn, user, 'type', given) else None

        def editors_route(self, method: str):
            """GET /api/workspace/editors?kind=&id= (who may edit an asset this person may open); POST /api/workspace/editors {kind, id, people, roles} or {kind,
            id, owner} (see rights.py). Writes hold runs_lock."""
            url = urlsplit(self.path)
            try:
                payload = self.read_json(USE_BODY) if method == 'POST' else {}
                if payload is None:
                    return
                conn = open_workspace(output_dir / 'workspace.sqlite')
                try:
                    if method == 'GET':
                        body = rights.read(conn, self.user, parse_qs(url.query))
                    else:
                        with runs_lock:
                            body = rights.set_editors(conn, self.user, payload, self.signer(payload, 'who') if isinstance(payload, dict) else None)
                finally:
                    conn.close()
            except (rights.RightsRefused, agent_profiles.ProfileRefused) as exc:
                self.reply(exc.status, {'error': str(exc), **({'code': exc.code} if getattr(exc, 'code', None) else {})})
                return
            except (ValueError, UnicodeError) as exc:
                self.reply(400, {'error': str(exc)})
                return
            self.reply(200, body)

        def actions_get(self):
            """/api/workspace/actions?type=<id> (the actions of one type, and what a form for a new one offers), /actions/<name> (the definition, its records and its log)."""
            url = urlsplit(self.path)
            parts = [unquote(p) for p in url.path[len('/api/workspace/actions'):].split('/') if p]
            conn = open_workspace(output_dir / 'workspace.sqlite')
            try:
                if not parts:
                    english = (parse_qs(url.query).get('type') or [''])[0]
                    body = {'actions': list_actions(conn, english, self.user), 'form': None if self._kept(conn, english) else action_form(conn, english, self.user)}
                elif len(parts) == 1:
                    body = action_detail(conn, parts[0], self.user)
                else:
                    self.reply(404, {'error': lang.unknown_endpoint()})
                    return
            except TypeRefused as exc:
                self.reply(exc.status, {'error': str(exc)})
                return
            finally:
                conn.close()
            self.reply(200, body)

        def actions_post(self):
            """POST /api/workspace/actions (define), /actions/update, /actions/confirm, /actions/submit, /actions/decide (approve or reject a record), /actions/withdraw:
            see object_actions.py. Refusals are a 403 (of who), a 409 (the data or the version moved, or a rule) or a 400 that says what is wrong; a refused submit or
            approval is also written to the action's log."""
            route = self.path[len('/api/workspace/actions'):]
            try:
                payload = self.read_json()
                if payload is None:
                    return
                who = self.signer(payload, 'who')
                conn = open_workspace(output_dir / 'workspace.sqlite')
                try:
                    with runs_lock:   # the lock an upload takes (see types_post)
                        handlers = {'': create_action, '/update': update_action, '/confirm': confirm_action, '/submit': submit_action, '/decide': decide_record, '/withdraw': withdraw_record, '/undo': undo_record,
                                    '/notify': set_notify, '/notify/preview': notices.preview, '/notify/test': notices.test_send, '/notify/resend': notices.resend, '/batch': action_batches.submit, '/batch/decide': action_batches.decide, '/batch/withdraw': action_batches.withdraw,
                                    '/batch/undo': action_batches.undo}
                        if route not in handlers:
                            self.reply(404, {'error': lang.unknown_endpoint()})
                            return
                        if route == '/submit' and self.user.get('token_id') is not None:   # a token's submit is an agent's request: kept, limited, never its owner's to approve
                            made = agent_requests.submit(conn, payload, who, self.user)
                            body = {'record': made['record'], 'state': 'pending', 'request': made['request']} if not made.get('replayed') else {'record': made['record'], 'state': made['state'], 'request': made['request'], 'replayed': True}
                        elif route == '/undo' and self.user.get('token_id') is not None:   # so is its undo: the only other route a token makes a pending record by
                            body = agent_requests.undo(conn, payload, who, self.user)
                        elif route in ('/batch', '/batch/undo') and self.user.get('token_id') is not None:   # a token's batch is an agent's request too (agent_requests.submit_batch); it undoes none
                            body = agent_requests.submit_batch(conn, payload, who, self.user, undo=route == '/batch/undo', limits=api['limits'])   # charged as /api/v1 calls are
                        else:
                            body = handlers[route](conn, payload, who, self.user)
                finally:
                    conn.close()
            except agent_requests.RequestRefused as exc:
                self.reply(exc.status, {'error': str(exc), 'code': exc.code, **({'request': exc.request} if exc.request is not None else {})})
                return
            except SelfConfirmation as exc:
                self.reply(403, {'error': str(exc)})
                return
            except TypeRefused as exc:
                self.reply(exc.status, {'error': str(exc), **(exc.detail or {})})
                return
            except (ValueError, UnicodeError) as exc:
                self.reply(400, {'error': str(exc)})
                return
            if route in ('/decide', '/batch/decide') and body.get('state') == 'approved':
                writeback.wake(output_dir / 'workspace.sqlite')   # an approved write may have queued a write-back: the sender sends it, not this request
            self.reply(200, body)

        def writeback_route(self, method: str):
            """GET /api/workspace/writeback?action=<name> (the settings and the sends); POST /api/workspace/writeback (save the settings), /writeback/preview (what a
            test send from a row would send), /writeback/test (send it, once), /writeback/resend: see writeback.py. Saving takes the lock action edits take; nothing
            here sends: the service's sender does, after the request."""
            url = urlsplit(self.path)
            try:
                if method == 'GET':
                    payload, who = None, None
                else:
                    payload = self.read_json()
                    if payload is None:
                        return
                    who = self.signer(payload, 'who')
                conn = open_workspace(output_dir / 'workspace.sqlite')
                try:
                    if method == 'GET':
                        body = writeback.detail(conn, (parse_qs(url.query).get('action') or [''])[0], self.user)
                    elif url.path == '/api/workspace/writeback':
                        with runs_lock:
                            body = writeback.save(conn, payload, who, self.user)
                    elif url.path == '/api/workspace/writeback/preview':
                        body = writeback.preview(conn, payload, who, self.user)
                    elif url.path == '/api/workspace/writeback/test':
                        body = writeback.test_send(conn, payload, who, self.user)
                    elif url.path == '/api/workspace/writeback/resend':
                        body = writeback.resend(conn, payload, who, self.user)
                    else:
                        self.reply(404, {'error': lang.unknown_endpoint()})
                        return
                finally:
                    conn.close()
            except TypeRefused as exc:
                self.reply(exc.status, {'error': str(exc), **(exc.detail or {})})
                return
            except (ValueError, UnicodeError) as exc:
                self.reply(400, {'error': str(exc)})
                return
            if method == 'POST' and url.path in ('/api/workspace/writeback/test', '/api/workspace/writeback/resend'):
                writeback.wake(output_dir / 'workspace.sqlite')
            self.reply(200, body)

        def pipelines_get(self):
            """/api/workspace/pipelines (the list), /pipelines/options (operators, functions, aggregations for the editors), /pipelines/<name> (definition, state, outputs),
            /<name>/versions[?from=&to=] (definition versions, and the changed steps between two), /<name>/runs, /<name>/runs/<n>, /<name>/log."""
            url = urlsplit(self.path)
            parts = [unquote(p) for p in url.path[len('/api/workspace/pipelines'):].split('/') if p]
            query = parse_qs(url.query)
            number = lambda key: int(query[key][0]) if query.get(key) and re.fullmatch(r'[0-9]{1,15}', query[key][0]) else None
            conn = open_workspace(output_dir / 'workspace.sqlite')
            try:
                if not parts:
                    body = {'pipelines': list_pipelines(conn, self.user)}
                elif parts == ['options']:
                    body = {**pipeline_options(llm), 'python': pipeline_python.gate(conn, self.user)}
                elif len(parts) == 1:
                    body = pipeline_detail(conn, parts[0], self.user, llm)
                elif parts[1:] == ['versions']:
                    body = pipeline_versions(conn, parts[0], self.user, number('from'), number('to'))
                elif parts[1:] == ['runs']:
                    body = {'runs': run_list(conn, parts[0], self.user)}
                elif len(parts) == 3 and parts[1] == 'runs' and re.fullmatch(r'[0-9]{1,15}', parts[2]):
                    body = run_detail(conn, parts[0], int(parts[2]), self.user)
                elif parts[1:] == ['log']:
                    body = {'log': pipeline_log(conn, parts[0], self.user)}
                else:
                    self.reply(404, {'error': lang.unknown_endpoint()})
                    return
            except TypeRefused as exc:
                self.reply(exc.status, {'error': str(exc)})
                return
            finally:
                conn.close()
            self.reply(200, body)

        def pipelines_post(self):
            """POST /api/workspace/pipelines (define), /update, /confirm, /preview (any node of a saved or a draft pipeline), /run, /review (what a confirm would run on, nothing
            written), /expression/check, /expression/trial, /format-guess: see workspace_pipelines.py. Reading and trying happen on a read-only connection; only a run, a
            save and a confirm write."""
            route = self.path[len('/api/workspace/pipelines'):]
            try:
                payload = self.read_json()
                if payload is None:
                    return
                who = self.signer(payload, 'who')
                conn = open_workspace(output_dir / 'workspace.sqlite')
                engine = readonly_workspace()
                try:
                    writers = {'': create_pipeline, '/update': update_pipeline, '/confirm': confirm_pipeline}
                    readers = {'/preview': pipeline_preview, '/summary': pipeline_summary, '/columns': pipeline_columns, '/review': pipeline_review, '/expression/check': check_expression, '/expression/trial': trial_expression}
                    asks_model = {'/preview', '/summary', '/review', '/expression/trial'}   # these run the pipeline: an LLM step in it answers from what is kept, never from a call
                    model_calls = {'/llm/trial': llm_trial, '/llm/state': llm_state, '/ai/parse': ai_parse, '/ai/draft': ai_draft, '/ai/explain': ai_explain}   # read-only too, but the model may be called: no time limit of the engine's around them
                    model_writes = {'/llm/label': llm_label, '/llm/clear-cache': llm_clear_cache}
                    if route in readers:   # trying reads only, on its own read-only connection and for at most PREVIEW_SECONDS: it does not hold the lock uploads and confirms need
                        with deadline(engine, PREVIEW_SECONDS):
                            body = readers[route](conn, engine, payload, self.user, **({'llm': llm} if route in asks_model else {}))
                    elif route in model_calls:
                        body = model_calls[route](conn, engine, payload, self.user, llm)
                    elif route == '/llm/review':
                        body = llm_review_rerun(conn, engine, payload, who, self.user, llm)   # calls the model: the lock uploads need is not held while it answers
                    elif route in model_writes:
                        with runs_lock:
                            body = model_writes[route](conn, engine, payload, who, self.user)
                    elif route == '/run':
                        filled = fill_pipeline_answers(conn, engine, payload, self.user, llm)   # the model is asked first, without the lock: a slow model holds up nobody's upload
                        with runs_lock:   # the lock an upload takes (see types_post); the run writes from the answers now kept
                            body = run_pipeline_now(conn, engine, payload, who, self.user, llm, filled)
                    elif route in writers:
                        with runs_lock:   # the lock an upload takes (see types_post)
                            with deadline(engine, RUN_SECONDS):
                                body = writers[route](conn, payload, who, self.user, engine, **({'llm': llm} if route == '/confirm' else {}))
                    elif route == '/format-guess':
                        body = format_guess(payload)
                    else:
                        self.reply(404, {'error': lang.unknown_endpoint()})
                        return
                finally:
                    engine.close()
                    conn.close()
            except SelfConfirmation as exc:
                self.reply(403, {'error': str(exc)})
                return
            except TypeRefused as exc:
                self.reply(exc.status, {'error': str(exc), **(exc.detail or {})})
                return
            except (ValueError, UnicodeError) as exc:
                self.reply(400, {'error': str(exc)})
                return
            self.reply(200, body)

        def sources_request(self, writing):
            """/api/workspace/sources and /api/workspace/schedules, read or written: see sources_http.py. A pull reads the database without holding runs_lock and takes
            it only to write the version (the lock an upload takes); setting a source up, testing it and the log are small writes of their own."""
            url = urlsplit(self.path)
            area, _, rest = url.path[len('/api/workspace/'):].partition('/')
            try:
                payload = None
                if writing:
                    payload = self.read_json()
                    if payload is None:
                        return
                who = self.signer(payload, 'who') if writing else None
                conn = open_workspace(output_dir / 'workspace.sqlite')
                try:
                    if area == 'sources':
                        reply = sources_post(conn, '/' + rest if rest else '', payload, who, self.user, runs_lock) if writing else sources_get(conn, [unquote(p) for p in rest.split('/') if p], self.user)
                    else:
                        reply = schedules_post(conn, '/' + rest if rest else '', payload, who, self.user) if writing else schedules_get(conn, [unquote(p) for p in rest.split('/') if p], self.user)
                finally:
                    conn.close()
            except (ValueError, UnicodeError) as exc:
                self.reply(400, {'error': str(exc)})
                return
            except Exception as exc:   # never a dropped connection: the person is told something went wrong, and what it was goes to the service's log
                print(f'{self.path} stopped with {type(exc).__name__}: {exc}', file=sys.stderr, flush=True)   # the log keeps the whole of it; the person gets the fixed phrase below
                self.reply(500, {'error': tr('服务出了内部错误，详情见服务日志', 'The service had an internal error; see the service log for details')})
                return
            self.reply(*reply)

        def ask_get(self):
            """/api/workspace/ask (the scope line and the person's own history), /api/workspace/ask/<id> (one saved answer as it stands now; ?page=N: that page of a
            list, worked out again), /api/workspace/ask/threads (the team's shared threads this reader may read) and /api/workspace/ask/threads/<id> (one, each turn
            as this reader may see it: ask_threads)."""
            parts = [p for p in urlsplit(self.path).path[len('/api/workspace/ask'):].split('/') if p]
            page = (parse_qs(urlsplit(self.path).query).get('page') or [None])[0] if workspace_questions.ROW_ANSWERS else None
            if page is not None and not re.fullmatch(r'[0-9]{1,9}', page):
                self.reply(400, {'error': tr('页码要写成数字', 'The page must be a number')})
                return
            conn = open_workspace(output_dir / 'workspace.sqlite')
            try:
                if not parts:
                    body = {**scope_line(conn, self.user), 'history': question_history(conn, self.user), 'model_ready': not model_missing(gateway)}
                elif parts == ['tally']:
                    body = question_tally(conn, self.user)
                elif len(parts) == 2 and parts[0] == 'tasks' and re.fullmatch(r'[0-9]{1,15}', parts[1]):   # a question run in the background: how far it is (ask_tasks)
                    body = ask_tasks.status(conn, self.user, int(parts[1]))
                elif len(parts) == 1 and re.fullmatch(r'[0-9]{1,15}', parts[0]):   # an id sqlite can hold
                    body = reopen_question(conn, self.user, int(parts[0]), int(page) if page is not None else None)
                elif parts == ['threads']:
                    body = ask_threads.listing(conn, self.user)
                elif len(parts) == 2 and parts[0] == 'threads' and re.fullmatch(r'[0-9]{1,14}', parts[1]):
                    body = ask_threads.read(conn, self.user, int(parts[1]))
                elif len(parts) == 2 and re.fullmatch(r'[0-9]{1,15}', parts[0]) and parts[1] == 'download':   # its table, ?format=csv|xlsx: one read, rolled back (downloads)
                    fmt = (parse_qs(urlsplit(self.path).query).get('format') or [''])[0]
                    data, kind, filename, headers = downloads.read_once(conn, lambda: downloads.answer_file(conn, self.user, int(parts[0]), fmt))
                    self.reply_file(data, kind, filename, headers or None)
                    return
                else:
                    self.reply(404, {'error': lang.unknown_endpoint()})
                    return
            except (QaRefused, downloads.DownloadRefused) as exc:
                self.reply(exc.status, {'error': str(exc)}, retry_after(exc))
                return
            finally:
                conn.close()
            self.reply(200, body)

        def assistant_get(self):
            """/api/workspace/assistant/turns (this person's own builder-mode turns, newest first), /api/workspace/assistant/turns/<id> (one, with its card checked against what they may see now)."""
            parts = [p for p in urlsplit(self.path).path[len('/api/workspace/assistant/turns'):].split('/') if p]
            conn = open_workspace(output_dir / 'workspace.sqlite')
            try:
                if not parts:
                    body = {'turns': assistant_history.listing(conn, self.user)}
                elif len(parts) == 1 and re.fullmatch(r'[0-9]{1,15}', parts[0]):
                    body = assistant_history.fetch(conn, self.user, int(parts[0]))
                else:
                    self.reply(404, {'error': lang.unknown_endpoint()})
                    return
            except QaRefused as exc:
                self.reply(exc.status, {'error': str(exc)}, retry_after(exc))
                return
            finally:
                conn.close()
            self.reply(200, body)

        def assistant_post(self):
            """POST /api/workspace/assistant/turns {mode, message, scope, card, outcome?} keeps a turn; /turns/<id>/outcome {state, name?} says what happened next; /turns/<id>/delete removes it."""
            parts = [p for p in self.path.split('?')[0][len('/api/workspace/assistant/turns'):].split('/') if p]
            payload = self.read_json()
            if payload is None:
                return
            conn = open_workspace(output_dir / 'workspace.sqlite')
            try:
                if not parts:
                    body = assistant_history.record(conn, self.user, payload.get('mode'), payload.get('message'), payload.get('scope'), payload.get('card'), payload.get('outcome'))
                elif len(parts) == 2 and re.fullmatch(r'[0-9]{1,15}', parts[0]) and parts[1] in ('outcome', 'delete'):
                    body = (assistant_history.mark(conn, self.user, int(parts[0]), payload) if parts[1] == 'outcome' else assistant_history.delete(conn, self.user, int(parts[0])))
                else:
                    self.reply(404, {'error': lang.unknown_endpoint()})
                    return
            except QaRefused as exc:
                self.reply(exc.status, {'error': str(exc)}, retry_after(exc))
                return
            finally:
                conn.close()
            self.reply(200, body)

        def documents_route(self, method: str):
            """GET /api/workspace/documents (the documents this person may read, whether the feature is on, its limits), GET /api/workspace/documents/<id> (one, with
            its passages and figures), GET /api/workspace/documents/<id>/figures/<figure> (a figure's image, with its document's access); POST /api/workspace/documents/upload {filename, content_base64, builders_only?} and /confirm {id, version} (see document_answers.py).
            Writes hold runs_lock, as an upload of data does."""
            parts = [unquote(p) for p in urlsplit(self.path).path[len('/api/workspace/documents'):].split('/') if p]
            try:
                payload = self.read_json() if method == 'POST' else {}
                if payload is None:
                    return
                if not isinstance(payload, dict):
                    raise ValueError(tr('请求要是一个 JSON 对象', 'The request must be a JSON object'))
                conn = open_workspace(output_dir / 'workspace.sqlite')
                image = None
                try:
                    if method == 'GET' and not parts:
                        body = document_answers.listing(conn, self.user)
                    elif method == 'GET' and len(parts) == 1:
                        body = document_answers.document(conn, self.user, parts[0])
                    elif method == 'GET' and len(parts) == 3 and parts[1] == 'figures':
                        image = document_answers.figure(conn, self.user, parts[0], parts[2])
                    elif method == 'POST' and parts in (['upload'], ['confirm'], ['send-back'], ['remove']):
                        with runs_lock:
                            act = {'upload': document_answers.upload, 'confirm': document_answers.confirm, 'send-back': document_answers.send_back, 'remove': document_answers.remove}[parts[0]]
                            body = act(conn, self.user, payload, self.signer(payload, 'who'))
                    else:
                        self.reply(404, {'error': lang.unknown_endpoint()})
                        return
                finally:
                    conn.close()
            except document_answers.DocumentRefused as exc:
                self.reply(exc.status, {'error': str(exc)})
                return
            except (ValueError, UnicodeError) as exc:
                self.reply(400, {'error': str(exc)})
                return
            if image is not None:
                self.reply_file(image[1], image[0], f'{parts[2]}.{"png" if image[0] == "image/png" else "jpg"}', {'X-Content-Type-Options': 'nosniff'})
                return
            self.reply(200, body)

        def rule_items_route(self, method: str):
            """GET /api/workspace/rule-items[?document=<id>] (the rule items this person may see), GET /api/workspace/rule-items/<id> (one); POST
            /api/workspace/rule-items (propose one), /confirm {id, version, answered?, started?} and /choose {id, version, reading} (pick one of its written
            readings) (see rule_items.py; levels: rule_levels.py). No model is asked, but by /draft {document, clause | clauses, vocabulary?, states?}: the
            rule drafter, at most 3 model calls, asked without the lock and written under it (rule_drafter.py). Writes hold runs_lock."""
            url = urlsplit(self.path)
            parts = [unquote(p) for p in url.path[len(RULE_ITEMS):].split('/') if p]
            try:
                payload = self.read_json(USE_BODY) if method == 'POST' else {}
                if payload is None:
                    return
                if not isinstance(payload, dict):
                    raise ValueError(tr('请求要是一个 JSON 对象', 'The request must be a JSON object'))
                conn = open_workspace(output_dir / 'workspace.sqlite')
                try:
                    if method == 'GET' and not parts:
                        body = rule_items.listing(conn, self.user, (parse_qs(url.query).get('document') or [None])[0])
                    elif method == 'GET' and parts == ['vocabularies']:   # the pick list of the draft form (a rule item's id is reqrule:..., never this word)
                        body = rule_drafter.vocabularies(conn, self.user)
                    elif method == 'GET' and len(parts) == 1:
                        body = rule_items.read(conn, self.user, parts[0])
                    elif method == 'POST' and url.path == RULE_ITEMS:
                        with runs_lock:
                            body = rule_items.propose(conn, self.user, payload, self.signer(payload, 'who'))
                    elif method == 'POST' and url.path == RULE_ITEMS + '/confirm':
                        with runs_lock:
                            body = rule_items.confirm(conn, self.user, payload, self.signer(payload, 'who'))
                    elif method == 'POST' and url.path == RULE_ITEMS + '/choose':
                        with runs_lock:
                            body = rule_items.choose(conn, self.user, payload, self.signer(payload, 'who'))
                    elif method == 'POST' and url.path == RULE_ITEMS + '/draft':
                        if model_missing(gateway):
                            self.reply(503, {'error': no_key()})
                            return
                        body = rule_drafter.draft(conn, gateway, self.user, payload, self.signer(payload, 'who'), runs_lock)
                    else:
                        self.reply(404, {'error': lang.unknown_endpoint()})
                        return
                finally:
                    conn.close()
            except (rule_items.RuleItemRefused, rule_drafter.DraftRefused) as exc:
                self.reply(exc.status, {'error': str(exc), **({'code': exc.code} if getattr(exc, 'code', None) else {})})
                return
            except (ValueError, UnicodeError) as exc:
                self.reply(400, {'error': str(exc)})
                return
            self.reply(200, body)

        def profiles_route(self, method: str):
            """GET /api/workspace/profiles (the agent profiles this person may see), GET /api/workspace/profiles/<id> (one); POST /api/workspace/profiles (put one
            forward), /update {id, version, ...} (any change puts it forward again) and /confirm {id, version} (see agent_profiles.py); /skills (a SKILL.md folder
            imported onto one) and /skills/delete (see skill_import.py), each an edit of it. No model is asked; writes hold runs_lock."""
            url = urlsplit(self.path)
            parts = [unquote(p) for p in url.path[len(PROFILES):].split('/') if p]
            try:
                payload = self.read_json(skill_import.BODY if url.path == PROFILES + '/skills' else USE_BODY) if method == 'POST' else {}
                if payload is None:
                    return
                conn = open_workspace(output_dir / 'workspace.sqlite')
                try:
                    if method == 'GET' and not parts:
                        body = agent_profiles.listing(conn, self.user)
                    elif method == 'GET' and len(parts) == 1:
                        body = agent_profiles.read(conn, self.user, parts[0])
                    elif method == 'POST' and url.path == PROFILES:
                        with runs_lock:
                            body = agent_profiles.propose(conn, self.user, payload, self.signer(payload, 'who'))
                    elif method == 'POST' and url.path == PROFILES + '/update':
                        with runs_lock:
                            body = agent_profiles.update(conn, self.user, payload, self.signer(payload, 'who'))
                    elif method == 'POST' and url.path == PROFILES + '/confirm':
                        with runs_lock:
                            body = agent_profiles.confirm(conn, self.user, payload, self.signer(payload, 'who'))
                    elif method == 'POST' and url.path == PROFILES + '/skills':
                        with runs_lock:
                            body = skill_import.import_skill(conn, self.user, payload, self.signer(payload, 'who'))
                    elif method == 'POST' and url.path == PROFILES + '/skills/delete':
                        with runs_lock:
                            body = skill_import.delete_skill(conn, self.user, payload, self.signer(payload, 'who'))
                    else:
                        self.reply(404, {'error': lang.unknown_endpoint()})
                        return
                finally:
                    conn.close()
            except agent_profiles.ProfileRefused as exc:
                self.reply(exc.status, {'error': str(exc), **({'code': exc.code} if getattr(exc, 'code', None) else {})})
                return
            except (ValueError, UnicodeError) as exc:
                self.reply(400, {'error': str(exc)})
                return
            self.reply(200, body)

        def agent_requests_route(self, method: str):
            """GET /api/workspace/agent-requests (the log of agents' action requests this person may read), GET /api/workspace/agent-requests/<id> (one); POST
            /api/workspace/agent-requests {action, key, params, reason?, idempotency_key?, profile?} (a token's request: a pending record for a person to approve). See
            agent_requests.py. A refusal is {error, code, request}; the request is kept either way. The POST holds runs_lock, as a submit does."""
            url = urlsplit(self.path)
            parts = [unquote(p) for p in url.path[len(AGENT_REQUESTS):].split('/') if p]
            try:
                payload = self.read_json(USE_BODY) if method == 'POST' else {}
                if payload is None:
                    return
                conn = open_workspace(output_dir / 'workspace.sqlite')
                try:
                    if method == 'GET' and not parts:
                        body = agent_requests.listing(conn, self.user)
                    elif method == 'GET' and len(parts) == 1:
                        body = agent_requests.one(conn, self.user, parts[0])
                    elif method == 'POST' and url.path == AGENT_REQUESTS:
                        with runs_lock:
                            body = agent_requests.submit(conn, payload, self.signer(payload, 'who'), self.user)
                    else:
                        self.reply(404, {'error': lang.unknown_endpoint()})
                        return
                finally:
                    conn.close()
            except agent_requests.RequestRefused as exc:
                self.reply(exc.status, {'error': str(exc), 'code': exc.code, **({'request': exc.request} if exc.request is not None else {})})
                return
            except (ValueError, UnicodeError) as exc:
                self.reply(400, {'error': str(exc)})
                return
            self.reply(200, body)

        def profile_links_route(self, method: str):
            """GET /api/workspace/profile-links (the links that name this person; for a builder every link, its readers and uses); POST
            /api/workspace/profile-links (publish a confirmed profile to named people, or extend a link) and /revoke (see profile_links.py). No model is asked;
            writes hold runs_lock."""
            url = urlsplit(self.path)
            try:
                payload = self.read_json(USE_BODY) if method == 'POST' else {}
                if payload is None:
                    return
                conn = open_workspace(output_dir / 'workspace.sqlite')
                try:
                    if method == 'GET' and url.path == PROFILE_LINKS:
                        body = profile_links.listing(conn, self.user)
                    elif method == 'POST' and url.path == PROFILE_LINKS:
                        with runs_lock:
                            body = profile_links.publish(conn, self.user, payload, self.signer(payload, 'who'))
                    elif method == 'POST' and url.path == PROFILE_LINKS + '/revoke':
                        with runs_lock:
                            body = profile_links.revoke(conn, self.user, payload, self.signer(payload, 'who'))
                    else:
                        self.reply(404, {'error': lang.unknown_endpoint()})
                        return
                finally:
                    conn.close()
            except agent_profiles.ProfileRefused as exc:
                self.reply(exc.status, {'error': str(exc)})
                return
            except (ValueError, UnicodeError) as exc:
                self.reply(400, {'error': str(exc)})
                return
            self.reply(200, body)

        def model_route(self):
            """GET /api/workspace/model: the model page (model_page.snapshot), for an admin at the page. A token, even an admin's, is refused: the page is for
            a person. It reads the gateway's call log and writes nothing, not even an audit line."""
            if self.user.get('token_id') is not None and MODEL in TOKEN_REFUSED_GETS:   # by name, not by role: an admin's token too
                self.reply(403, {'error': tr('模型页只给管理员在页面上看。', 'The model page is for an admin signed in at the page.')})
                return
            self.reply(200, model_page.snapshot(gateway))

        def model_calls_route(self):
            """GET /api/workspace/model/calls?from=&to=&format=csv|json: the record of model calls as a download (model_export), for an admin at the page. A token, even an
            admin's, is refused by name. One read transaction, at most downloads.MAX_ROWS rows (413), one chained line for the export."""
            if self.user.get('token_id') is not None and MODEL + '/calls' in TOKEN_REFUSED_GETS:   # by name, not by role: an admin's token too
                self.reply(403, {'error': tr('模型调用记录只给管理员在页面上下载。', 'The record of model calls is downloaded by an admin signed in at the page.')})
                return
            conn = open_workspace(output_dir / 'workspace.sqlite')
            try:
                data, filename, content_type = model_export.export(conn, self.user, parse_qs(urlsplit(self.path).query))
            except downloads.DownloadRefused as exc:
                self.reply(exc.status, {'error': str(exc)})
                return
            finally:
                conn.close()
            self.reply_file(data, content_type, filename)

        def model_choose_route(self):
            """POST /api/workspace/model/choose {place, model}: an admin at the page picks the active model of a place (model_choice). The gate lets in an admin
            and no token; the choice is one setting and one log line, and no credential is read or written."""
            try:
                payload = self.read_json(USE_BODY)
                if payload is None:
                    return
                if not isinstance(payload, dict):
                    raise ValueError(tr('请求要是一个 JSON 对象', 'The request must be a JSON object'))
                with closing(open_workspace(output_dir / 'workspace.sqlite')) as conn:
                    body = model_choice.choose(conn, gateway, self.user, payload)
            except model_choice.ChoiceRefused as exc:
                self.reply(exc.status, {'error': str(exc)})
                return
            except (ValueError, UnicodeError) as exc:
                self.reply(400, {'error': str(exc)})
                return
            self.reply(200, body)

        def model_limits_route(self):
            """POST /api/workspace/model/limits {cap_tokens, off, share_pct}: an admin at the page sets the month's cap on model tokens (null: none), the off switch and the share
            of the cap one person may use (model_limits). The gate lets in an admin and no token; the changes are one transaction and a chained line each."""
            try:
                payload = self.read_json(USE_BODY)
                if payload is None:
                    return
                with closing(open_workspace(output_dir / 'workspace.sqlite')) as conn:
                    body = model_limits.change(conn, self.user, payload)
            except model_limits.LimitsRefused as exc:
                self.reply(exc.status, {'error': str(exc)})
                return
            except (ValueError, UnicodeError) as exc:
                self.reply(400, {'error': str(exc)})
                return
            self.reply(200, body)

        def audit_route(self):
            """GET /api/workspace/audit (a page of the lines this person may read, newest first: {lines, more}), /audit/export (the same lines, every page, as
            CSV; 413 past downloads.MAX_ROWS), /audit/verify (an admin's chain check). See audit_log.py. Each reads in one transaction and writes nothing."""
            url = urlsplit(self.path)
            query, parts = parse_qs(url.query), url.path[len(AUDIT):].strip('/')
            conn = open_workspace(output_dir / 'workspace.sqlite')
            try:
                if not parts:
                    body = audit_log.listing(conn, self.user, query)
                elif parts == 'export':
                    data, filename, headers = audit_log.export(conn, self.user, query)
                    self.reply_file(data, 'text/csv; charset=utf-8', filename, headers or None)
                    return
                else:
                    body = audit_log.verify(conn)
            except (audit_log.AuditRefused, downloads.DownloadRefused) as exc:
                self.reply(exc.status, {'error': str(exc)})
                return
            finally:
                conn.close()
            self.reply(200, body)

        def outside_route(self, method: str):
            """GET /api/workspace/mcp-servers (the outside MCP servers and their tools; the connection details to an admin only), /mcp-servers/<name> (one),
            /outside-calls (the log of outside tool calls the reader may read); POST /api/workspace/mcp-servers (register), /update, /delete and /test (see
            outside_mcp.py). A test reaches the outside server without holding runs_lock; the other writes are small transactions of their own."""
            url = urlsplit(self.path)
            parts = [unquote(p) for p in url.path[len(MCP_SERVERS):].split('/') if p] if url.path.startswith(MCP_SERVERS) else []
            try:
                payload = self.read_json(USE_BODY) if method == 'POST' else {}
                if payload is None:
                    return
                conn = open_workspace(output_dir / 'workspace.sqlite')
                try:
                    if method == 'GET' and url.path == MCP_SERVERS:
                        body = outside_mcp.listing(conn, self.user)
                    elif method == 'GET' and len(parts) == 1:
                        body = outside_mcp.one(conn, self.user, parts[0])
                        if body is None:
                            self.reply(404, {'error': outside_mcp.reason('no_server')})
                            return
                    elif method == 'GET' and url.path == OUTSIDE_CALLS:
                        from ontology_poc_generator.auth_http import limited_anywhere
                        body = outside_mcp.calls_listing(conn, self.user, limited_anywhere(conn, self.user))
                    elif method == 'POST' and url.path == MCP_SERVERS:
                        body = outside_mcp.create(conn, payload, self.signer(payload, 'who'))
                    elif method == 'POST' and url.path == MCP_SERVERS + '/update':
                        body = outside_mcp.update(conn, payload, self.signer(payload, 'who'))
                    elif method == 'POST' and url.path == MCP_SERVERS + '/delete':
                        body = outside_mcp.delete(conn, payload, self.signer(payload, 'who'))
                    elif method == 'POST' and url.path == MCP_SERVERS + '/test':
                        body = outside_mcp.test(conn, payload, self.signer(payload, 'who'))
                    else:
                        self.reply(404, {'error': lang.unknown_endpoint()})
                        return
                finally:
                    conn.close()
            except outside_mcp.McpRefused as exc:
                self.reply(exc.status, {'error': str(exc)})
                return
            except (ValueError, UnicodeError) as exc:
                self.reply(400, {'error': str(exc)})
                return
            self.reply(200, body)

        def change_walk_route(self, method: str):
            """GET /api/workspace/change-walk?document=<id> (the document's latest change and what it reaches, as this person may see it), GET
            /api/workspace/change-walk/history?document=<id> (the recorded changes of its clauses); POST /api/workspace/change-walk {filename, content_base64}
            (the walk a new version would make, worked out on a copy). No model is asked; nothing is written."""
            url = urlsplit(self.path)
            try:
                payload = self.read_json(USE_BODY) if method == 'POST' else {}
                if payload is None:
                    return
                if not isinstance(payload, dict):
                    raise ValueError(tr('请求要是一个 JSON 对象', 'The request must be a JSON object'))
                document = (parse_qs(url.query).get('document') or [None])[0]
                conn = open_workspace(output_dir / 'workspace.sqlite')
                try:
                    if method == 'GET' and url.path == CHANGE_WALK:
                        body = change_walk.walk(conn, self.user, document)
                    elif method == 'GET' and url.path == CHANGE_WALK + '/history':
                        body = change_walk.history(conn, self.user, document)
                    elif method == 'POST' and url.path == CHANGE_WALK:
                        body = change_walk.preview(conn, self.user, payload, self.signer(payload, 'who'))
                    else:
                        self.reply(404, {'error': lang.unknown_endpoint()})
                        return
                finally:
                    conn.close()
            except (change_walk.WalkRefused, TypeRefused) as exc:
                self.reply(exc.status, {'error': str(exc)})
                return
            except (ValueError, UnicodeError) as exc:
                self.reply(400, {'error': str(exc)})
                return
            self.reply(200, body)

        def case_check_route(self, method: str):
            """GET /api/workspace/case-check[?document=<id>] (the last run, each verdict that moved since shown as needing another look); POST
            /api/workspace/case-check/run {document, cases, records, grammar?, columns?, record_columns?} (run and keep it); GET
            /api/workspace/case-check/change-reach?document=<id>&cases=<dataset> (which cases the document's current version affects, and why: case_reach;
            it reads only). No model is asked."""
            url = urlsplit(self.path)
            try:
                payload = self.read_json(USE_BODY) if method == 'POST' else {}
                if payload is None:
                    return
                if not isinstance(payload, dict):
                    raise ValueError(tr('请求要是一个 JSON 对象', 'The request must be a JSON object'))
                conn = open_workspace(output_dir / 'workspace.sqlite')
                try:
                    if method == 'GET' and url.path == CASE_CHECK:
                        body = case_check.latest(conn, self.user, (parse_qs(url.query).get('document') or [None])[0])
                    elif method == 'GET' and url.path == CHANGE_REACH:
                        query = parse_qs(url.query)
                        body = case_reach.change_reach(conn, self.user, (query.get('document') or [None])[0], (query.get('cases') or [None])[0])
                    elif method == 'POST' and url.path == CASE_CHECK + '/run':
                        with runs_lock:
                            body = case_check.run(conn, self.user, payload, self.signer(payload, 'who'))
                    else:
                        self.reply(404, {'error': lang.unknown_endpoint()})
                        return
                finally:
                    conn.close()
            except case_check.CaseCheckRefused as exc:
                self.reply(exc.status, {'error': str(exc)})
                return
            except (ValueError, UnicodeError) as exc:
                self.reply(400, {'error': str(exc)})
                return
            self.reply(200, body)

        def case_sets_route(self, method: str):
            """GET /api/workspace/case-sets[?document=<id>|?id=<n>] (the last case set the model drafted, or a past one, as it was kept); GET
            /api/workspace/case-sets/history (the past sets, counts only); GET /api/workspace/case-sets/choices?document=<id> (the clauses, vocabularies and
            state maps a draft may pick); GET /api/workspace/case-sets/export?set=<n>&template=<name> (the set in a lab's template, an .xlsx: case_template;
            nothing is written); POST /api/workspace/case-sets/draft {document, records?, clauses?, vocabulary?, states?, record_columns?}: the case drafter,
            at most 3 model calls, asked without the lock; the set checked, kept and run through the case check under it (case_drafter.py)."""
            url = urlsplit(self.path)
            query = parse_qs(url.query)
            try:
                payload = self.read_json(USE_BODY) if method == 'POST' else {}
                if payload is None:
                    return
                if not isinstance(payload, dict):
                    raise ValueError(tr('请求要是一个 JSON 对象', 'The request must be a JSON object'))
                conn = open_workspace(output_dir / 'workspace.sqlite')
                try:
                    if method == 'GET' and url.path == CASE_SETS:
                        body = case_drafter.latest(conn, self.user, (query.get('document') or [None])[0], (query.get('id') or [None])[0])
                    elif method == 'GET' and url.path == CASE_SET_HISTORY:
                        body = case_drafter.history(conn, self.user)
                    elif method == 'GET' and url.path == CASE_SET_CHOICES:
                        body = case_drafter.choices(conn, self.user, (query.get('document') or [None])[0])
                    elif method == 'GET' and url.path == CASE_SET_EXPORT:
                        filename, data, headers = case_template.export(conn, self.user, (query.get('set') or [None])[0], (query.get('template') or [None])[0])
                        self.reply_file(data, XLSX_TYPE, filename, headers or None)   # a drafted set: said in its name and in a header, as its dataset's download
                        return
                    elif method == 'POST' and url.path == CASE_SETS + '/draft':
                        if model_missing(gateway):
                            self.reply(503, {'error': no_key()})
                            return
                        body = case_drafter.draft(conn, gateway, self.user, payload, self.signer(payload, 'who'), runs_lock)
                    else:
                        self.reply(404, {'error': lang.unknown_endpoint()})
                        return
                finally:
                    conn.close()
            except (case_drafter.DraftRefused, case_check.CaseCheckRefused, case_template.TemplateRefused) as exc:
                self.reply(exc.status, {'error': str(exc), **({'next': exc.next} if getattr(exc, 'next', None) else {}), **({'code': exc.code} if getattr(exc, 'code', None) else {})})   # next: where what is missing is made
                return
            except rights.RightsRefused as exc:   # a drafted set that backs a type this person may not edit (rights.may_write_dataset)
                self.reply(exc.status, {'error': str(exc), **({'code': exc.code} if exc.code else {})})
                return
            except (ValueError, UnicodeError) as exc:
                self.reply(400, {'error': str(exc)})
                return
            self.reply(200, body)

        def case_templates_route(self, method: str):
            """GET /api/workspace/case-templates (the lab templates and their column mappings); POST /api/workspace/case-templates {english_name, name?,
            filename, content_base64} (a demo .xlsx read and its mapping proposed, put forward), /update {id, version, sheets} and /confirm {id, version}
            (case_template.py). No model is asked."""
            url = urlsplit(self.path)
            try:
                payload = self.read_json(MAX_BODY if url.path == CASE_TEMPLATES else USE_BODY) if method == 'POST' else {}
                if payload is None:
                    return
                if not isinstance(payload, dict):
                    raise ValueError(tr('请求要是一个 JSON 对象', 'The request must be a JSON object'))
                conn = open_workspace(output_dir / 'workspace.sqlite')
                try:
                    if method == 'GET' and url.path == CASE_TEMPLATES:
                        body = case_template.listing(conn, self.user)
                    elif method == 'POST' and url.path == CASE_TEMPLATES:
                        with runs_lock:
                            body = case_template.upload(conn, self.user, payload, self.signer(payload, 'who'))
                    elif method == 'POST' and url.path == CASE_TEMPLATES + '/update':
                        with runs_lock:
                            body = case_template.update(conn, self.user, payload, self.signer(payload, 'who'))
                    elif method == 'POST' and url.path == CASE_TEMPLATES + '/confirm':
                        with runs_lock:
                            body = case_template.confirm(conn, self.user, payload, self.signer(payload, 'who'))
                    else:
                        self.reply(404, {'error': lang.unknown_endpoint()})
                        return
                finally:
                    conn.close()
            except (case_template.TemplateRefused, case_check.CaseCheckRefused) as exc:
                self.reply(exc.status, {'error': str(exc)})
                return
            except (ValueError, UnicodeError) as exc:
                self.reply(400, {'error': str(exc)})
                return
            self.reply(200, body)

        def functions_route(self, method: str):
            """GET /api/workspace/functions (the functions this person may see), /<id> (one), /runs/<n> (one of their run records); POST /api/workspace/functions
            (put one forward), /update {id, version, ...}, /debug {id} (the draft tried), /confirm {id, version} (published by another person), /call {function,
            profile?} (the published version run over what the caller may read), /rerun {record, profile?}. See published_functions.py. The model is asked only by a
            function's model block, for a person at the page; the writes hold runs_lock, a run does not (the sandbox runs one at a time on its own)."""
            url = urlsplit(self.path)
            parts = [unquote(p) for p in url.path[len(FUNCTIONS):].split('/') if p]
            try:
                payload = self.read_json(USE_BODY) if method == 'POST' else {}
                if payload is None:
                    return
                if not isinstance(payload, dict):
                    raise ValueError(tr('请求要是一个 JSON 对象', 'The request must be a JSON object'))
                conn = open_workspace(output_dir / 'workspace.sqlite')
                try:
                    if method == 'GET' and not parts:
                        body = published_functions.listing(conn, self.user)
                    elif method == 'GET' and len(parts) == 2 and parts[0] == 'runs':
                        body = published_functions.record(conn, self.user, parts[1])
                    elif method == 'GET' and len(parts) == 1:
                        body = published_functions.read(conn, self.user, parts[0])
                    elif method == 'POST' and url.path == FUNCTIONS:
                        with runs_lock:
                            body = published_functions.propose(conn, self.user, payload, self.signer(payload, 'who'))
                    elif method == 'POST' and url.path == FUNCTIONS + '/update':
                        with runs_lock:
                            body = published_functions.update(conn, self.user, payload, self.signer(payload, 'who'))
                    elif method == 'POST' and url.path == FUNCTIONS + '/confirm':
                        with runs_lock:
                            body = published_functions.confirm(conn, self.user, payload, self.signer(payload, 'who'))
                    elif method == 'POST' and url.path == FUNCTIONS + '/debug':
                        body = published_functions.debug(conn, self.user, payload, gateway)
                    elif method == 'POST' and url.path == FUNCTIONS + '/call':
                        body = published_functions.call(conn, self.user, payload, gateway)
                    elif method == 'POST' and url.path == FUNCTIONS + '/rerun':
                        body = published_functions.rerun(conn, self.user, payload, gateway)
                    else:
                        self.reply(404, {'error': lang.unknown_endpoint()})
                        return
                finally:
                    conn.close()
            except published_functions.FunctionRefused as exc:
                self.reply(exc.status, {'error': str(exc), **({'code': exc.code} if exc.code else {})})
                return
            except (ValueError, UnicodeError) as exc:
                self.reply(400, {'error': str(exc)})
                return
            self.reply(200, body)

        def memory_route(self, method: str):
            """GET /api/workspace/memory (the items this person may read, their switch and counts), /<id> (one, with its change log); POST /api/workspace/memory/propose
            {thread} (candidates the model writes from their own thread; asks the model once, without the lock), /edit {id, version, text?, about?, kind?},
            /decide {id, version, decision, against?} (confirm against a document version, reject, replace or keep) and /switch {on}. See memory_items.py."""
            url = urlsplit(self.path)
            parts = [unquote(p) for p in url.path[len(MEMORY):].split('/') if p]
            try:
                payload = self.read_json(USE_BODY) if method == 'POST' else {}
                if payload is None:
                    return
                if not isinstance(payload, dict):
                    raise ValueError(tr('请求要是一个 JSON 对象', 'The request must be a JSON object'))
                conn = open_workspace(output_dir / 'workspace.sqlite')
                try:
                    if method == 'GET' and not parts:
                        body = memory_items.listing(conn, self.user)
                    elif method == 'GET' and len(parts) == 1 and parts[0].isascii() and parts[0].isdigit():
                        body = memory_items.read(conn, self.user, int(parts[0]))
                    elif method == 'POST' and url.path == MEMORY + '/propose':
                        body = memory_items.propose(conn, gateway, self.user, payload)
                    elif method == 'POST' and url.path == MEMORY + '/edit':
                        with runs_lock:
                            body = memory_items.edit(conn, self.user, payload)
                    elif method == 'POST' and url.path == MEMORY + '/decide':
                        with runs_lock:
                            body = memory_items.decide(conn, self.user, payload)
                    elif method == 'POST' and url.path == MEMORY + '/switch':
                        with runs_lock:
                            body = memory_items.switch(conn, self.user, payload)
                    else:
                        self.reply(404, {'error': lang.unknown_endpoint()})
                        return
                finally:
                    conn.close()
            except memory_items.MemoryRefused as exc:
                self.reply(exc.status, {'error': str(exc), **({'code': exc.code} if exc.code else {})})
                return
            except QaRefused as exc:   # the ask allowance spent (429), or the thread's own refusals
                self.reply(exc.status, {'error': str(exc)}, retry_after(exc))
                return
            except (ValueError, UnicodeError) as exc:
                self.reply(400, {'error': str(exc)})
                return
            self.reply(200, body)

        def skills_route(self, method: str):
            """GET /api/workspace/skills (the skills this person may see), /<id> (one: a name, or ~name for their own personal skill), /runs (their run records),
            /runs/<n> (one); POST /api/workspace/skills (put one forward), /update {id, version, ...}, /confirm {id, version} (a space skill, by another person),
            /run {skill, profile?, request?} (the script, by the skill's policy), /decide {request, decision} (a waiting run, by a person who did not ask). See
            skill_library.py. No model is asked; the writes hold runs_lock, a run does not (the sandbox runs one at a time on its own)."""
            url = urlsplit(self.path)
            parts = [unquote(p) for p in url.path[len(SKILLS):].split('/') if p]
            try:
                payload = self.read_json(USE_BODY) if method == 'POST' else {}
                if payload is None:
                    return
                if not isinstance(payload, dict):
                    raise ValueError(tr('请求要是一个 JSON 对象', 'The request must be a JSON object'))
                conn = open_workspace(output_dir / 'workspace.sqlite')
                try:
                    if method == 'GET' and not parts:
                        body = skill_library.listing(conn, self.user)
                    elif method == 'GET' and parts == ['runs']:
                        body = skill_library.runs(conn, self.user)
                    elif method == 'GET' and len(parts) == 2 and parts[0] == 'runs':
                        body = skill_library.run_record(conn, self.user, parts[1])
                    elif method == 'GET' and len(parts) == 1:
                        body = skill_library.read(conn, self.user, parts[0])
                    elif method == 'POST' and url.path == SKILLS:
                        with runs_lock:
                            body = skill_library.propose(conn, self.user, payload, self.signer(payload, 'who'))
                    elif method == 'POST' and url.path == SKILLS + '/update':
                        with runs_lock:
                            body = skill_library.update(conn, self.user, payload, self.signer(payload, 'who'))
                    elif method == 'POST' and url.path == SKILLS + '/confirm':
                        with runs_lock:
                            body = skill_library.confirm(conn, self.user, payload, self.signer(payload, 'who'))
                    elif method == 'POST' and url.path == SKILLS + '/decide':
                        with runs_lock:
                            body = skill_library.decide(conn, self.user, payload, self.signer(payload, 'who'))
                    elif method == 'POST' and url.path == SKILLS + '/run':
                        body = skill_library.run(conn, self.user, payload, self.signer(payload, 'who'))
                    else:
                        self.reply(404, {'error': lang.unknown_endpoint()})
                        return
                finally:
                    conn.close()
            except skill_library.SkillRefused as exc:
                self.reply(exc.status, {'error': str(exc), **({'code': exc.code} if exc.code else {})})
                return
            except (ValueError, UnicodeError) as exc:
                self.reply(400, {'error': str(exc)})
                return
            self.reply(200, body)

        def measures_route(self, method: str):
            """GET /api/workspace/measures (the measures this person may see), /<id> (one); POST /api/workspace/measures (put one forward), /update {id, version, ...},
            /confirm {id, version} (its whole-data value worked out through the engine and kept with it), /delete {id, version}. See measures.py. No model is asked;
            the writes hold runs_lock."""
            url = urlsplit(self.path)
            parts = [unquote(p) for p in url.path[len(MEASURES):].split('/') if p]
            try:
                payload = self.read_json(USE_BODY) if method == 'POST' else {}
                if payload is None:
                    return
                if not isinstance(payload, dict):
                    raise ValueError(tr('请求要是一个 JSON 对象', 'The request must be a JSON object'))
                conn = open_workspace(output_dir / 'workspace.sqlite')
                try:
                    if method == 'GET' and not parts:
                        body = measures.listing(conn, self.user)
                    elif method == 'GET' and len(parts) == 1:
                        body = measures.read(conn, self.user, parts[0])
                    elif method == 'POST' and url.path in (MEASURES, MEASURES + '/update', MEASURES + '/confirm', MEASURES + '/delete'):
                        act = {MEASURES: measures.propose, MEASURES + '/update': measures.update, MEASURES + '/confirm': measures.confirm, MEASURES + '/delete': measures.delete}[url.path]
                        with runs_lock:
                            body = act(conn, self.user, payload, self.signer(payload, 'who'))
                    else:
                        self.reply(404, {'error': lang.unknown_endpoint()})
                        return
                finally:
                    conn.close()
            except TypeRefused as exc:
                self.reply(exc.status, {'error': str(exc), **({'detail': exc.detail} if exc.detail else {})})
                return
            except (ValueError, UnicodeError) as exc:
                self.reply(400, {'error': str(exc)})
                return
            self.reply(200, body)

        def shared_route(self, method: str):
            """GET /api/workspace/shared (the value types and shared properties this person may see, and the unit table), /<id> (one); POST /api/workspace/shared (put
            one forward), /update {id, version, ...}, /confirm {id, version}, /delete {id, version}, /reach {id, ...} (what an edit would do, nothing written). See
            shared_definitions.py. No model is asked; the writes hold runs_lock."""
            url = urlsplit(self.path)
            parts = [unquote(p) for p in url.path[len(SHARED):].split('/') if p]
            try:
                payload = self.read_json(USE_BODY) if method == 'POST' else {}
                if payload is None:
                    return
                if not isinstance(payload, dict):
                    raise ValueError(tr('请求要是一个 JSON 对象', 'The request must be a JSON object'))
                conn = open_workspace(output_dir / 'workspace.sqlite')
                try:
                    if method == 'GET' and not parts:
                        body = shared_definitions.listing(conn, self.user)
                    elif method == 'GET' and len(parts) == 1:
                        body = shared_definitions.read(conn, self.user, parts[0])
                    elif method == 'POST' and url.path == SHARED:
                        with runs_lock:
                            body = shared_definitions.propose(conn, self.user, payload, self.signer(payload, 'who'))
                    elif method == 'POST' and url.path == SHARED + '/update':
                        with runs_lock:
                            body = shared_definitions.update(conn, self.user, payload, self.signer(payload, 'who'))
                    elif method == 'POST' and url.path == SHARED + '/confirm':
                        with runs_lock:
                            body = shared_definitions.confirm(conn, self.user, payload, self.signer(payload, 'who'))
                    elif method == 'POST' and url.path == SHARED + '/delete':
                        with runs_lock:
                            body = shared_definitions.delete(conn, self.user, payload, self.signer(payload, 'who'))
                    elif method == 'POST' and url.path == SHARED + '/reach':
                        body = shared_definitions.reach(conn, self.user, payload)
                    else:
                        self.reply(404, {'error': lang.unknown_endpoint()})
                        return
                finally:
                    conn.close()
            except TypeRefused as exc:
                self.reply(exc.status, {'error': str(exc)})
                return
            except (ValueError, UnicodeError) as exc:
                self.reply(400, {'error': str(exc)})
                return
            self.reply(200, body)

        def questions_route(self, method: str):
            """GET /api/workspace/questions-queue[?document=<id>] (the judgement calls this person may see, open first); POST
            /api/workspace/questions-queue/rule {id, basis, option, reason} or {id, owner} (a ruling, or an owner named). No model is asked."""
            url = urlsplit(self.path)
            try:
                payload = self.read_json(USE_BODY) if method == 'POST' else {}
                if payload is None:
                    return
                if not isinstance(payload, dict):
                    raise ValueError(tr('请求要是一个 JSON 对象', 'The request must be a JSON object'))
                conn = open_workspace(output_dir / 'workspace.sqlite')
                try:
                    if method == 'GET' and url.path == QUESTIONS:
                        body = question_queue.listing(conn, self.user, (parse_qs(url.query).get('document') or [None])[0])
                    elif method == 'POST' and url.path == QUESTIONS + '/rule':
                        with runs_lock:
                            body = question_queue.rule(conn, self.user, payload, self.signer(payload, 'who'))
                    else:
                        self.reply(404, {'error': lang.unknown_endpoint()})
                        return
                finally:
                    conn.close()
            except (question_queue.QuestionRefused, rule_items.RuleItemRefused, change_walk.WalkRefused) as exc:
                self.reply(exc.status, {'error': str(exc)})
                return
            except (ValueError, UnicodeError) as exc:
                self.reply(400, {'error': str(exc)})
                return
            self.reply(200, body)

        def ask_post(self):
            """POST /api/workspace/ask {question}: answered from the confirmed definitions this person may see, or refused with the reason (see workspace_questions.py).
            The model is asked without the lock; the answer is kept under it."""
            try:
                payload = self.read_json(USE_BODY)
            except (ValueError, UnicodeError) as exc:   # the body is not an object: read_json says so in its own words
                self.reply(400, {'error': str(exc)})
                return
            if payload is None:
                return
            try:
                if payload.get('writes', 'json') not in ASK_WRITES:   # said before the budget is spent on a question that would not be asked
                    raise QaRefused(ASK_WRITES_REFUSED())
                if payload.get('links') not in (None, 'question'):
                    raise QaRefused(tr('links 只能是 question：让问题自己决定要不要只算有关联对象的', 'links can only be question: let the question choose whether to count only objects with a link'))
                if payload.get('review') not in (None, 'steps'):
                    raise QaRefused(tr('review 只能是 steps：让模型在分步回答里挑出要先看结果的步', 'review can only be steps: let the model mark a step of a plan in steps whose result it wants to see first'))
                profile = payload.get('profile')   # an agent profile to ask through (agent_profiles); its own test chat with test: true
                link = payload.get('link')   # or an agent link's token (profile_links): the profile it shares, for a person it names
                background = payload.get('background', False)
                if background not in (True, False):
                    raise QaRefused(tr('background 只能是 true 或 false', 'background can only be true or false'))
                if background and (payload.get('writes') != 'steps' or profile is not None or link is not None or payload.get('test') is not None):   # said before the budget is spent
                    raise QaRefused(tr('后台运行只用于分步回答的问题：writes 写 steps，不带 profile、link 和 test', 'Only a question in steps runs in the background: write steps, with no profile, link or test'))
                accepted = None
                conn = open_workspace(output_dir / 'workspace.sqlite')
                try:
                    if link is not None:   # a link that cannot be used here is said before the budget is spent
                        shared = profile_links.for_asking(conn, self.user, link, profile, payload.get('test'))['profile']
                        agent_profiles.writes_for(agent_profiles.for_asking(conn, self.user, shared), payload.get('writes'))
                    elif profile is not None:   # one that cannot be used here is said before the budget is spent, as an unknown writes is
                        agent_profiles.writes_for(agent_profiles.for_asking(conn, self.user, profile, payload.get('test')), payload.get('writes'))
                    elif payload.get('test') is not None:
                        raise QaRefused(tr('test 只和 profile 一起用：试一个智能体配置', 'test goes with profile only: it tries an agent profile'))
                    if payload.get('thread') is not None:   # a team thread: checked before the budget is spent, as a conversation is
                        ask_threads.check_ask(conn, self.user, payload['thread'], payload.get('writes'), payload.get('conversation'), link, profile, payload.get('test'))
                    if payload.get('writes') == 'steps' or ((profile is not None or link is not None) and payload.get('writes') is None):
                        ask_steps.clean_conversation(payload.get('conversation'))
                    task = ask_tasks.begin(conn, self.user, payload.get('question')) if background else None   # its place among the person's two runs: refused (429) before anything is charged
                    try:
                        ask_budget.take(conn, self.user)   # before the model is asked: a token and a person may ask so many questions an hour
                    except BaseException:
                        if task is not None:
                            ask_tasks.cancel(conn, task)   # not charged, so not started
                        raise
                    if background:   # the run is a task of its own: the ask is answered now with its id (ask_tasks)
                        asker = self.user
                        threading.Thread(target=lang.carry(lambda: self.run_ask_task(task, asker, payload)), daemon=True).start()
                        accepted, body = True, {'task': task}
                    else:
                        calls = calls_here()
                        try:
                            body = ask_workspace(conn, gateway, self.user, payload.get('question'), payload.get('writes'), conversation=payload.get('conversation'),
                                                 profile=profile, test=payload.get('test'), link=link, thread=payload.get('thread'), links=payload.get('links'), review=payload.get('review'))
                        except QaRefused as exc:
                            if exc.status == 503 and calls_here() == calls and getattr(exc, 'code', None) != 'model_cap':   # (the cap's refusal is an ask that was made) no model, or no slot before the model was asked: nothing was asked or saved, so the ask is not
                                ask_budget.give_back(conn, self.user)          # counted; refused for a slot after the model answered, it is (the model was asked)
                            raise
                finally:
                    conn.close()
            except QaRefused as exc:
                self.reply(exc.status, {'error': str(exc)}, retry_after(exc))
                return
            self.reply(202 if accepted else 200, body)

        def run_ask_task(self, task, user, payload):
            """The thread of a question run in the background: its own connections, the asker's access, and however it ends the task ends with it (ask_tasks.run)."""
            path = output_dir / 'workspace.sqlite'
            conn, progress_conn = open_workspace(path), open_workspace(path)
            try:
                calls = calls_here()

                def work():
                    try:
                        return ask_workspace(conn, gateway, user, payload.get('question'), 'steps', conversation=payload.get('conversation'), thread=payload.get('thread'), links=payload.get('links'), review=payload.get('review'))
                    except QaRefused as exc:
                        if exc.status == 503 and calls_here() == calls and getattr(exc, 'code', None) != 'model_cap':   # (the cap's refusal is an ask that was made) nothing was asked or saved: the ask is not counted, as for an ask that waits
                            ask_budget.give_back(conn, user)
                        raise
                ask_tasks.run(conn, task, user, work, progress_conn)
            finally:
                conn.close()
                progress_conn.close()
                ask_tasks.landed()

        def thread_delete_post(self):
            """POST /api/workspace/ask/threads/delete {id}: a shared thread deleted by the person who started it or an admin (ask_threads.delete)."""
            try:
                payload = self.read_json(USE_BODY)
            except (ValueError, UnicodeError) as exc:
                self.reply(400, {'error': str(exc)})
                return
            if payload is None:
                return
            conn = open_workspace(output_dir / 'workspace.sqlite')
            try:
                body = ask_threads.delete(conn, self.user, payload.get('id'))
            except QaRefused as exc:
                self.reply(exc.status, {'error': str(exc)}, retry_after(exc))
                return
            finally:
                conn.close()
            self.reply(200, body)

        def board_draft_post(self):
            """POST /api/workspace/dashboards/draft {sentence}: a board drafted by the model and checked by code, nothing saved (board_drafter). The model is asked
            without the lock: the draft only reads."""
            try:
                payload = self.read_json(USE_BODY)
            except (ValueError, UnicodeError) as exc:
                self.reply(400, {'error': str(exc)})
                return
            if payload is None:
                return
            if model_missing(gateway):
                self.reply(503, {'error': no_key()})
                return
            try:
                conn = open_workspace(output_dir / 'workspace.sqlite')
                try:
                    ask_budget.take(conn, self.user)   # one draft is one ask of the person's hourly allowance, however many calls it makes
                    calls = calls_here()
                    try:
                        body = board_drafter.draft(conn, gateway, self.user, payload)
                    except (QaRefused, DashboardRefused) as exc:
                        if exc.status == 503 and calls_here() == calls and getattr(exc, 'code', None) != 'model_cap':   # (the cap's refusal is an ask that was made) no slot before the model was asked: not counted
                            ask_budget.give_back(conn, self.user)
                        raise
                finally:
                    conn.close()
            except ask_budget.AskBudgetSpent as exc:
                self.reply(exc.status, {'error': str(exc)}, {'Retry-After': str(exc.wait)})
                return
            except (QaRefused, DashboardRefused) as exc:   # too many answers worked out at once (workspace_questions.Busy), said with Retry-After
                self.reply(exc.status, {'error': str(exc)}, retry_after(exc))
                return
            except board_drafter.BoardDraftRefused as exc:
                self.reply(exc.status, {'error': str(exc)})
                return
            self.reply(200, body)

        def board_chat_post(self):
            """POST /api/workspace/dashboards/chat/(start|propose|apply): a board made from the chat (board_chat). start and apply ask no model; propose asks once, without
            the lock (it only reads), and is one ask of the person's hourly allowance. Nothing is saved: the person saves the board with the ordinary board save."""
            try:
                payload = self.read_json(USE_BODY)
            except (ValueError, UnicodeError) as exc:
                self.reply(400, {'error': str(exc)})
                return
            if payload is None:
                return
            step = urlsplit(self.path).path.rsplit('/', 1)[-1]
            if step == 'propose' and model_missing(gateway):
                self.reply(503, {'error': no_key()})
                return
            try:
                conn = open_workspace(output_dir / 'workspace.sqlite')
                try:
                    if step == 'propose':
                        ask_budget.take(conn, self.user)
                        calls = calls_here()
                        try:
                            body = board_chat.propose(conn, gateway, self.user, payload)
                        except (QaRefused, DashboardRefused, board_drafter.BoardDraftRefused) as exc:
                            if (exc.status == 503 or isinstance(exc, board_drafter.BoardDraftRefused)) and calls_here() == calls and getattr(exc, 'code', None) != 'model_cap':   # (the cap's refusal is an ask that was made) refused before the model was asked: not counted
                                ask_budget.give_back(conn, self.user)
                            raise
                    else:
                        body = (board_chat.start if step == 'start' else board_chat.apply_change)(conn, self.user, payload)
                finally:
                    conn.close()
            except ask_budget.AskBudgetSpent as exc:
                self.reply(exc.status, {'error': str(exc)}, {'Retry-After': str(exc.wait)})
                return
            except (QaRefused, DashboardRefused) as exc:
                self.reply(exc.status, {'error': str(exc)}, retry_after(exc))
                return
            except board_drafter.BoardDraftRefused as exc:
                self.reply(exc.status, {'error': str(exc)})
                return
            self.reply(200, body)

        def report_run_post(self):
            """POST /api/workspace/report-templates/run {id}: a template filled in for this person (report_templates). Each section is answered under their own access;
            a question section asks the model without the lock and takes one of the person's hourly asks, a query section asks none. Nothing is stored."""
            try:
                payload = self.read_json(USE_BODY)
            except (ValueError, UnicodeError) as exc:
                self.reply(400, {'error': str(exc)})
                return
            if payload is None:
                return
            try:
                conn = open_workspace(output_dir / 'workspace.sqlite')
                try:
                    body = report_templates.run(conn, gateway, self.user, payload)
                finally:
                    conn.close()
            except (QaRefused, DashboardRefused) as exc:
                self.reply(exc.status, {'error': str(exc)}, retry_after(exc))
                return
            self.reply(200, body)

        def needed_route(self, method: str):
            """GET /api/workspace/needed: the team's questions we need, their expectations and the last run's results. POST /needed {question, expect?, note?},
            /needed/update, /needed/delete, /needed/confirm {id, version}, /needed/run {repeats?} (see needed_questions.py). A run is answered as it starts and asks
            the model after, on a connection of its own and without a lock; what it keeps is written in transactions of its own."""
            path = urlsplit(self.path).path
            try:
                payload = self.read_json(USE_BODY) if method == 'POST' else {}
            except (ValueError, UnicodeError) as exc:
                self.reply(400, {'error': str(exc)})
                return
            if payload is None:
                return
            acts = {'/api/workspace/needed': needed_questions.write, '/api/workspace/needed/update': needed_questions.update, '/api/workspace/needed/delete': needed_questions.delete,
                    '/api/workspace/needed/confirm': needed_questions.confirm}
            conn = open_workspace(output_dir / 'workspace.sqlite')
            try:
                if method == 'GET' and path == '/api/workspace/needed':
                    body = needed_questions.listing(conn, self.user, not model_missing(gateway))
                elif method == 'POST' and path == '/api/workspace/needed/run':
                    body = needed_questions.start(conn, gateway, self.user, payload, lambda: open_workspace(output_dir / 'workspace.sqlite'))   # the asking goes on after this answer
                elif method == 'POST' and path in acts:
                    body = acts[path](conn, self.user, payload)
                else:
                    self.reply(404, {'error': lang.unknown_endpoint()})
                    return
            except (QaRefused, TypeRefused) as exc:
                self.reply(exc.status, {'error': str(exc)})
                return
            finally:
                conn.close()
            self.reply(200, body)

        def query_post(self):
            """POST /api/workspace/query {text, params?}: an OntoPoc Query run as this person, by the Q&A engine, with no model (see ontopoc_query.py).
            POST /api/workspace/query/text {query}: a structured query as OntoPoc Query text in this person's names."""
            try:
                payload = self.read_json(USE_BODY)
            except (ValueError, UnicodeError) as exc:
                self.reply(400, {'error': str(exc)})
                return
            if payload is None:
                return
            conn = open_workspace(output_dir / 'workspace.sqlite')
            try:
                if self.path == '/api/workspace/query':
                    body = run_query_text(conn, self.user, payload.get('text'), payload.get('params'), beside=True, rows=True, page=payload.get('page'))   # with the confirmed views beside the number, as a question's answer; a list's page
                else:
                    body = {'text': query_as_text(conn, self.user, payload.get('query'))}
            except QaRefused as exc:
                self.reply(exc.status, {'error': str(exc)}, retry_after(exc))
                return
            finally:
                conn.close()
            self.reply(200, body)

        def relations_get(self):
            """/api/workspace/relations, /relations/<id>, /relations/<id>/log, /relation-form (the types and columns a relation can be made from), /queue (待确认),
            /permissions (admin): what this person may see of them (type_access, relation_visible)."""
            url = urlsplit(self.path)
            parts = [unquote(p) for p in url.path[len('/api/workspace/'):].split('/') if p]
            conn = open_workspace(output_dir / 'workspace.sqlite')
            try:
                if parts == ['relations']:
                    body = {'relations': list_relations(conn, self.user)}
                elif len(parts) == 2 and parts[0] == 'relations':
                    body = relation_detail(conn, parts[1], self.user)
                elif len(parts) == 3 and parts[0] == 'relations' and parts[2] == 'log':
                    body = {'log': relation_log(conn, parts[1], self.user)}
                elif parts == ['relation-form']:   # the types and their columns, and the datasets a many-to-many relation can go through
                    body = {'types': relation_columns(conn, self.user), 'datasets': link_datasets(conn, self.user)}
                elif parts == ['queue']:   # ?count=1: only how many this person may confirm, read from the states (the navigation item asks on every page)
                    with derived_time_limit(conn):
                        body = queue_with_groups(conn, self.user, light='count' in parse_qs(url.query))
                elif parts == ['queue', 'group']:   # ?dataset=订单&version=2: the items one upload moved, in the order they are confirmed in
                    asked = parse_qs(url.query)
                    version = (asked.get('version') or [''])[0]
                    if not asked.get('dataset') or not re.fullmatch(r'[0-9]{1,15}', version):
                        raise TypeRefused(tr('要写明是哪个数据集的哪一版', 'Say which dataset and which version'))
                    with derived_time_limit(conn):
                        body = group_detail(conn, self.user, asked['dataset'][0], int(version))
                elif parts == ['permissions']:
                    body = access_table(conn)
                else:
                    self.reply(404, {'error': lang.unknown_endpoint()})
                    return
            except TypeRefused as exc:
                self.reply(exc.status, {'error': str(exc)})
                return
            finally:
                conn.close()
            self.reply(200, body)

        def graph_get(self):
            """/api/workspace/graph/relations and /graph/lineage: the ontology as nodes and edges, as much of it as this person may see (ontology_graph).
            /graph/relations?group=<id>: the map of one group of types and their neighbours (type_groups)."""
            url = urlsplit(self.path)
            group = (parse_qs(url.query, keep_blank_values=True).get('group') or [None])[0]   # a group's id; ?group= with nothing is no group, not the whole map
            conn = open_workspace(output_dir / 'workspace.sqlite')
            try:
                body = relation_graph(conn, self.user, group) if url.path == '/api/workspace/graph/relations' else lineage_graph(conn, self.user)
            finally:
                conn.close()
            self.reply(200, body)

        def type_groups_route(self, method: str):
            """GET /api/workspace/type-groups (the groups as this person may see them); POST {name, types?, new_name?} (a group set, its types moved into it, or
            renamed; a line of each type's log). A group grants nothing (type_groups.py). No model is asked."""
            try:
                payload = self.read_json(USE_BODY) if method == 'POST' else {}
                if payload is None:
                    return
                conn = open_workspace(output_dir / 'workspace.sqlite')
                try:
                    body = type_groups.listing(conn, self.user) if method == 'GET' else type_groups.set_group(conn, self.user, payload, self.signer(payload, 'who'))
                finally:
                    conn.close()
            except type_groups.GroupRefused as exc:
                self.reply(exc.status, {'error': str(exc)})
                return
            except (ValueError, UnicodeError) as exc:
                self.reply(400, {'error': str(exc)})
                return
            self.reply(200, body)

        def use_route(self, method: str):
            """The use layer (use_layer.py): /api/workspace/explore, /dashboards, /agent. Saving or deleting a board takes the write lock; the rest only reads. A body is a
            few kilobytes (USE_BODY); a field of the wrong type is answered 400 like any other wrong request."""
            url = urlsplit(self.path)
            try:
                payload = self.read_json(LIVE_BODY if url.path == agent_access.LIVE_PATH else USE_BODY) if method == 'POST' else None
            except (ValueError, UnicodeError) as exc:   # the body is not JSON, or not an object: read_json says so in its own words
                self.reply(400, {'error': str(exc)})
                return
            if method == 'POST' and payload is None:
                return
            try:
                conn = open_workspace(output_dir / 'workspace.sqlite')
                try:
                    if method == 'GET':
                        body = use_layer.get(conn, self.user, url.path, parse_qs(url.query))
                    elif use_layer.writes(url.path):
                        with runs_lock:
                            body = use_layer.post(conn, self.user, url.path, payload)
                    else:
                        body = use_layer.post(conn, self.user, url.path, payload)
                finally:
                    conn.close()
            except (TypeRefused, DashboardRefused) as exc:
                self.reply(exc.status, {'error': str(exc), **getattr(exc, 'answer', {})}, retry_after(exc))   # a live skill's refusal also lists what moved (agent_access.LiveRefused);
                return                                                                                          # a board with no slot for its card, when to come back
            except (ValueError, TypeError, AttributeError):   # a field of a type the route does not read, that its own checks did not name: the person is told plainly, the cause is logged
                traceback.print_exc()
                self.reply(400, {'error': tr('请求的内容不对：有字段的类型写错了', 'The request content is wrong: a field has the wrong type')})
                return
            if isinstance(body, tuple):   # a download: (content type, file name, bytes)
                self.reply_file(body[2], body[0], body[1])
            else:
                self.reply(200, body)

        def _kept(self, conn, english) -> bool:
            """Whether a column of this type is kept from the person: no form to define anything on it (whole_type_row refuses the definition too)."""
            return bool(hidden_columns(conn, type_id(str(english)), self.user))

        def relations_post(self):
            """POST /api/workspace/relations (create), /relations/update, /relations/confirm, /queue/confirm, /queue/confirm-group, /queue/send-back, /permissions (admin): see
            object_relations.py, review_queue.py and type_access.py. Refusals are 403 (of who), 409 (the data or the version moved) or a 400 that says what is wrong."""
            route = self.path[len('/api/workspace/'):]
            try:
                payload = self.read_json()
                if payload is None:
                    return
                who = self.signer(payload, 'who')
                conn = open_workspace(output_dir / 'workspace.sqlite')
                try:
                    with runs_lock:   # the lock an upload takes (see types_post)
                        if route == 'relations':
                            body = create_relation(conn, payload, who, self.user)
                        elif route == 'relations/update':
                            body = update_relation(conn, payload, who, self.user)
                        elif route == 'relations/preview':
                            body = preview_relation(conn, payload, self.user)
                        elif route == 'relations/confirm':
                            body = confirm_relation(conn, payload, who, self.user)
                        elif route == 'queue/confirm':
                            body = confirm_item(conn, payload, who, self.user)
                        elif route == 'queue/confirm-group':
                            body = confirm_group(conn, payload, who, self.user)
                        elif route == 'queue/send-back':
                            body = send_back(conn, payload, who, self.user)
                        elif route == 'permissions':
                            body = set_access(conn, str(payload.get('type')), payload.get('visible_to'), who)
                        elif route == 'row-rules':
                            body = set_rules(conn, str(payload.get('type')), payload.get('rules'), who)
                        elif route == 'column-access':
                            body = set_column_access(conn, str(payload.get('type')), str(payload.get('column')), payload.get('visible_to'), who)
                        else:
                            self.reply(404, {'error': lang.unknown_endpoint()})
                            return
                finally:
                    conn.close()
            except SelfConfirmation as exc:
                self.reply(403, {'error': str(exc)})
                return
            except (TypeRefused, AccessRefused, RuleRefused) as exc:
                self.reply(exc.status, {'error': str(exc), **(getattr(exc, 'detail', None) or {})})
                return
            except (ValueError, UnicodeError) as exc:
                self.reply(400, {'error': str(exc)})
                return
            self.reply(200, body)

        def asker(self) -> tuple:
            """Whom a slot of heavy_work taken during this request counts for: the signed-in person and their token (known once auth_http read them)."""
            return heavy_work.who_of(getattr(self, 'user', None))

        def do_GET(self):
            lang.use(lang.from_header(self.headers.get('Accept-Language')))
            with heavy_work.request(self.asker):   # a whole table read during the request takes a slot, kept until the answer is out (heavy_work.need)
                try:
                    self.get_route()
                except OverflowError as exc:   # a number in the address that no table can hold: answered, whichever route it reached
                    print(f'GET {self.path.split("?")[0]}: {exc}', file=sys.stderr, flush=True)
                    self.reply(400, {'error': tr('地址里有一个数字太大。', 'A number in the address is too large.')})
                except heavy_work.TooBusy as exc:   # no slot for a read of a whole table: 503 and when to ask again, whichever route it reached
                    self.reply(503, {'error': str(exc)}, {'Retry-After': str(exc.wait)})
                except schema_version.SchemaError as exc:   # the file changed under a running service (a newer build opened it): the words, not a 500
                    self.schema_refused(exc)

        def get_route(self):
            self.serving_page = False
            if page_dir is not None and not (urlsplit(self.path).path + '/').startswith(API_PREFIX):
                self.page_get()
                return
            if not gate.admit(self, 'GET') or gate.handle(self, 'GET'):
                return
            if api_v1.owns(urlsplit(self.path).path):
                api_v1.handle(self, 'GET', api)
                return
            if use_layer.owns(self.path):
                self.use_route('GET')
                return
            if self.path.split('?')[0] == '/api/workspace/ask' or self.path.startswith('/api/workspace/ask/'):
                self.ask_get()
                return
            if urlsplit(self.path).path == '/api/workspace/documents' or self.path.startswith('/api/workspace/documents/'):
                self.documents_route('GET')
                return
            if urlsplit(self.path).path == RULE_ITEMS or self.path.startswith(RULE_ITEMS + '/'):
                self.rule_items_route('GET')
                return
            if urlsplit(self.path).path == PROFILES or self.path.startswith(PROFILES + '/'):
                self.profiles_route('GET')
                return
            if urlsplit(self.path).path == EDITORS:
                self.editors_route('GET')
                return
            if urlsplit(self.path).path == AGENT_REQUESTS or self.path.startswith(AGENT_REQUESTS + '/'):
                self.agent_requests_route('GET')
                return
            if urlsplit(self.path).path == PROFILE_LINKS:
                self.profile_links_route('GET')
                return
            if urlsplit(self.path).path in (MCP_SERVERS, OUTSIDE_CALLS) or self.path.startswith(MCP_SERVERS + '/'):
                self.outside_route('GET')
                return
            if urlsplit(self.path).path in (AUDIT, AUDIT + '/export', AUDIT + '/verify'):
                self.audit_route()
                return
            if urlsplit(self.path).path == MODEL:
                self.model_route()
                return
            if urlsplit(self.path).path == MODEL + '/calls':
                self.model_calls_route()
                return
            if urlsplit(self.path).path in (CHANGE_WALK, CHANGE_WALK + '/history'):
                self.change_walk_route('GET')
                return
            if urlsplit(self.path).path in (CASE_CHECK, CHANGE_REACH):
                self.case_check_route('GET')
                return
            if urlsplit(self.path).path in (CASE_SETS, CASE_SET_HISTORY, CASE_SET_CHOICES, CASE_SET_EXPORT):
                self.case_sets_route('GET')
                return
            if urlsplit(self.path).path == CASE_TEMPLATES:
                self.case_templates_route('GET')
                return
            if urlsplit(self.path).path == FUNCTIONS or self.path.startswith(FUNCTIONS + '/'):
                self.functions_route('GET')
                return
            if urlsplit(self.path).path == SKILLS or self.path.startswith(SKILLS + '/'):
                self.skills_route('GET')
                return
            if urlsplit(self.path).path == MEMORY or self.path.startswith(MEMORY + '/'):
                self.memory_route('GET')
                return
            if urlsplit(self.path).path == TYPE_GROUPS:
                self.type_groups_route('GET')
                return
            if urlsplit(self.path).path == SHARED or self.path.startswith(SHARED + '/'):
                self.shared_route('GET')
                return
            if urlsplit(self.path).path == MEASURES or self.path.startswith(MEASURES + '/'):
                self.measures_route('GET')
                return
            if urlsplit(self.path).path == QUESTIONS:
                self.questions_route('GET')
                return
            if self.path.split('?')[0].startswith('/api/workspace/assistant/turns'):
                self.assistant_get()
                return
            if urlsplit(self.path).path == '/api/workspace/needed':
                self.needed_route('GET')
                return
            if urlsplit(self.path).path == '/api/workspace/writeback':
                self.writeback_route('GET')
                return
            if self.path.split('?')[0] == '/api/workspace/actions' or self.path.startswith('/api/workspace/actions/'):
                self.actions_get()
                return
            if urlsplit(self.path).path == READINESS:   # what this server is set up for, from the checks the routes refuse with (readiness.py)
                conn = open_workspace(output_dir / 'workspace.sqlite')
                try:
                    body = readiness.report(conn, self.user, gateway)
                finally:
                    conn.close()
                self.reply(200, body)
                return
            if self.path.split('?')[0] == '/api/workspace/notices':
                conn = open_workspace(output_dir / 'workspace.sqlite')
                try:
                    body = list_notices(conn, self.user)
                finally:
                    conn.close()
                self.reply(200, body)
                return
            if urlsplit(self.path).path in ('/api/workspace/graph/relations', '/api/workspace/graph/lineage'):
                self.graph_get()
                return
            if self.path.split('?')[0] == '/api/workspace/pipelines' or self.path.startswith('/api/workspace/pipelines/'):
                self.pipelines_get()
                return
            if self.path.split('?')[0] in ('/api/workspace/relations', '/api/workspace/relation-form', '/api/workspace/queue', '/api/workspace/queue/group', '/api/workspace/permissions') \
                    or self.path.startswith('/api/workspace/relations/'):
                self.relations_get()
                return
            if self.path == '/api/workspace/types' or self.path.startswith('/api/workspace/types/') or self.path.startswith('/api/workspace/types?'):
                self.types_get()
                return
            if SOURCE_PATH.fullmatch(self.path.split('?')[0]):
                self.sources_request(False)
                return
            if self.path.startswith('/api/workspace/'):
                self.workspace_get()
                return
            if self.path == '/api/ontology/library' or self.path.startswith('/api/ontology/library/'):
                try:
                    self.reply(200, library_catalogue() if self.path == '/api/ontology/library'
                               else library_definition(unquote(self.path[len('/api/ontology/library/'):])))
                except KeyError:
                    self.reply(404, {'error': tr('本体库里没有这一项。', 'The ontology library has no such item.')})
                except (ValueError, OSError) as exc:
                    self.reply(400, {'error': str(exc)})
                return
            if self.path.startswith('/api/ontology/jobs/'):
                job_id = self.path.rsplit('/', 1)[1]
                if JOB_ID.match(job_id):
                    self.job_status(job_id)
                else:
                    self.reply(404, {'error': tr('找不到这个任务', 'Job not found')})
                return
            if self.path == '/api/ontology/runs':
                self.list_runs()
                return
            if self.path.startswith('/api/ontology/runs/') and self.path.endswith('/reference'):
                self.reference_context(self.path.split('/')[-2])
                return
            if self.path.startswith('/api/ontology/runs/') and self.path.count('/') > 4:
                self.object_page()
                return
            if self.path.startswith('/api/ontology/runs/'):
                self.open_run(self.path.rsplit('/', 1)[1])
                return
            if self.path != '/api/ontology/health':
                self.reply(404, lang.unknown_ontology_endpoint())
                return
            extra = {'demo': True, 'demo_ask': not model_missing(gateway)} if gate.demo else {}
            if gate.demo and feedback_url() != DEFAULT_FEEDBACK_URL:   # a public demo's "Request access" is for the people at the door; elsewhere a stranger learns only that the service is up
                extra['feedback_url'] = feedback_url()
            if self.user is None:   # a stranger learns only that the service is up
                self.reply(200, {'ok': True, **extra})
                return
            if self.user.get('provider') == 'demo':   # a guest is one anonymous request from a stranger: no build fingerprint for them either
                self.reply(200, {'model_ready': not model_missing(gateway), **extra})
                return
            on_disk = code_fingerprint(code_dir)
            self.reply(200, {'model_ready': not model_missing(gateway), 'running': running, 'on_disk': on_disk, 'stale': on_disk != running, **extra})

        def list_runs(self):
            """Every run kept on this machine, newest first, so a closed tab or another day does not lose one."""
            runs = []
            for path in sorted(output_dir.glob('*.json'), reverse=True):
                if not SAVED_NAME.match(path.name):
                    continue
                try:
                    run = json.loads(path.read_text(encoding='utf-8'))
                except (OSError, ValueError):
                    continue   # a file cut short by a crash is not a run anyone can open
                ontology = run.get('ontology') or {}
                runs.append({'saved_as': path.name, 'file': (run.get('file') or {}).get('name'), 'kind': (run.get('file') or {}).get('kind'),
                             'purpose': run.get('purpose'), 'started_at': run.get('started_at'), 'status': ontology.get('status'),
                             'types': len(ontology.get('object_types') or []), 'relations': len(ontology.get('relations') or []),
                             'confirmed': bool(run.get('confirmation'))})
            self.reply(200, {'runs': runs})

        def object_page(self):
            """/api/ontology/runs/<run>/objects/<type>?page=N|all=1, /instances/<type>?q=, /graph?node=<id>, /suggestions"""
            url = urlsplit(self.path)
            rest = url.path[len('/api/ontology/runs/'):]
            name, _, tail = rest.partition('/')
            query = parse_qs(url.query)
            if tail == 'export/mermaid':   # an organisation map is a document: no rows, so not through kept()
                self.org_diagrams(name, query)
                return
            if tail in ('open-items', 'card'):
                self.card_page(name, tail)
                return
            try:
                result, bundle, graph = kept(name)
                if tail.startswith('objects/'):
                    type_key = unquote(tail[len('objects/'):])
                    page = int((query.get('page') or ['1'])[0])
                    size = None if query.get('all') == ['1'] else 20   # all=1: every row, for a download
                    self.reply(200, object_rows(result['ontology'], bundle, type_key, page, size, graph))
                elif tail.startswith('instances/'):
                    type_key = unquote(tail[len('instances/'):])
                    self.reply(200, find_instances(result['ontology'], bundle, type_key, (query.get('q') or [''])[0], graph=graph))
                elif tail == 'export/ttl':
                    handover = result['evaluation'].get('handover') or handover_form(result['ontology'], bundle)
                    form = form_state({**result, 'evaluation': {**result['evaluation'], 'handover': handover}})
                    decisions = (result.get('confirmation') or {}).get('decisions')
                    reviewed = without_wrong(result['ontology'], decisions)   # the export carries what the person kept
                    kept_types = {t['key'] for t in reviewed['object_types']}
                    handover = {**handover, 'types': [t for t in handover.get('types', []) if t['type'] in kept_types]}
                    files, zip_name = ttl_files(reviewed, bundle, handover, form, decisions,
                                                rules_state(result, bundle, graph)['adopted'], f'urn:ontopoc:{memory_key(result)}/', graph), 'TTL'
                    self.reply_files(files, query, name, zip_name)
                elif tail == 'rules':
                    self.reply(200, rules_state(result, bundle, graph))
                elif tail == 'suggestions':
                    self.reply(200, {'suggestions': suggest_relations(result['ontology'], bundle, graph)})
                elif tail == 'graph':
                    self.reply(200, neighbourhood(result['ontology'], bundle, (query.get('node') or [''])[0], graph=graph))
                else:
                    self.reply(404, lang.unknown_ontology_endpoint())
            except FileNotFoundError:
                self.reply(404, {'error': tr('找不到这次运行，可能已经被删掉了', 'Run not found; it may have been deleted')})
            except KeyError as exc:
                self.reply(404, {'error': tr(f'这份本体里没有 {exc.args[0]}', f'This ontology has no {exc.args[0]}')})
            except ValueError as exc:
                self.reply(400, {'error': str(exc)})

        def open_run(self, name):
            path = output_dir / name
            if not SAVED_NAME.match(name) or not path.exists():
                self.reply(404, {'error': tr('找不到这次运行，可能已经被删掉了', 'Run not found; it may have been deleted')})
                return
            self.reply(200, json.loads(path.read_text(encoding='utf-8')))

        def reference_context(self, name):
            try:
                path = self.load_run({'saved_as': name})
                result = json.loads(path.read_text(encoding='utf-8'))
                record = result.get('evaluation', {}).get('domain_reference')
                definition, stale = None, []
                if record:
                    try:
                        definition = library_definition(record['reference_id'])
                        stale = stale_reasons(definition, result, record)
                    except (KeyError, ValueError, OSError):
                        stale = [tr('参考版本已不可用，请重新选择本体库参考。', 'The reference version is no longer available. Choose a reference from the ontology library again.')]
                blocked = None if result['ontology']['status'] == 'auto_built_verified' else blocked_text(result, tr('不能对照领域参考', 'cannot be compared with a domain reference'))
                self.reply(200, {'run_sha256': run_fingerprint(result), 'local': local_schema(result),
                                 'record': record, 'definition': definition, 'stale': stale, 'blocked': blocked})
            except FileNotFoundError:
                self.reply(404, {'error': tr('找不到这次运行，请重新打开。', 'Run not found. Open it again.')})
            except ValueError as exc:
                self.reply(400, {'error': str(exc)})

        def signer(self, payload, field='confirmed_by', required=False, raw=False):
            """Who a write is signed by. A signed-in person: their display name, whatever the request says in `field` (a name typed into a request
            is a claim, not an identity). With --no-auth, what the request says: at most 40 characters, None when it says nothing (the three
            routes that need a name refuse then); `raw` leaves it exactly as sent, for the one route that checks it itself."""
            if self.user['id'] is not None:
                return self.user['display_name']
            value = payload.get(field)
            if raw:
                return value
            if required:
                if not isinstance(value, str) or not value.strip() or len(value.strip()) > 40:
                    raise ValueError(tr('要写确认人，最多 40 个字', 'Write who confirms, at most 40 characters'))
            elif value is not None and (not isinstance(value, str) or len(value.strip()) > 40):
                raise ValueError(tr('确认人最多写 40 个字', 'The confirmer name is at most 40 characters'))
            return (value or '').strip() or None

        def read_json(self, limit=MAX_BODY):
            try:
                length = int(self.headers.get('Content-Length', '0'))
            except ValueError:
                self.reply(400, {'error': tr('请求的长度（Content-Length）不是数字，读不了这个 JSON。', 'The request length (Content-Length) is not a number, so this JSON cannot be read.')})
                return None
            if not 0 < length <= limit:
                self.reply(413, {'error': tr(f'文件太大，上限 {MAX_BYTES // 1024 // 1024} MB。', f'The file is too large; the limit is {MAX_BYTES // 1024 // 1024} MB.') if limit == MAX_BODY else tr('请求太大。', 'The request is too large.')})
                return None
            if self.headers.get('Content-Type', '').split(';')[0] != 'application/json':
                self.reply(415, {'error': tr('请求要用 application/json', 'Expected application/json')})
                return None
            self.body_read = True
            try:
                payload = json.loads(self.rfile.read(length))
            except RecursionError:
                raise ValueError(tr('请求的嵌套层数太多', 'The request is nested too deeply')) from None
            except ValueError:   # not JSON, or not UTF-8: answered here, whichever route asked
                self.reply(400, {'error': tr('请求不是有效的 JSON。', 'The request is not valid JSON.')})
                return None
            if not isinstance(payload, dict):
                raise ValueError(tr('请求必须是 JSON 对象', 'The request must be a JSON object'))
            self.payload = payload
            if model_text.ENABLED:   # tests only: what a person typed is theirs from here on (model_text.py)
                model_text.typed(payload)
            return payload

        def do_POST(self):
            lang.use(lang.from_header(self.headers.get('Accept-Language')))
            self.payload = None
            self.body_read = False
            try:
                with heavy_work.request(self.asker):   # as in do_GET
                    try:
                        self.post_route()
                    except OverflowError as exc:   # a number in the body that no table can hold: answered, whichever route it reached
                        print(f'POST {self.path}: {exc}', file=sys.stderr, flush=True)
                        self.reply(400, {'error': tr('请求里有一个数字太大。', 'A number in the request is too large.')})
                    except heavy_work.TooBusy as exc:
                        self.reply(503, {'error': str(exc)}, {'Retry-After': str(exc.wait)})
                    except schema_version.SchemaError as exc:   # as in do_GET
                        self.schema_refused(exc)
            finally:
                self.drain()

        def schema_refused(self, exc):
            """A refusal to open the file, to the caller: one plain 503 that names nothing (the caller may be anyone: no versions, build, folder or SQLite text).
            The detail goes to the service's log once, not once for every request that meets it."""
            with schema_said_lock:
                first = exc.en not in schema_said
                schema_said.add(exc.en)
            if first:
                print(f'{self.command} {self.path.split("?")[0]}: {exc.en}', file=sys.stderr, flush=True)
            self.reply(503, {'error': tr('工作区文件现在打不开，详情见服务日志', 'The workspace file cannot be opened now; see the service log for details')})

        def drain(self):
            """After the answer to a request whose body was not read (too large, the wrong type, refused at the gate): read the body and throw it away, up to
            DRAIN_BYTES and DRAIN_SECONDS in all, so the connection closes after all of it was received. Closed with bytes unread, the socket is reset, and a client still sending (any
            script: the body first, then the answer) sees a broken pipe and never reads the answer. A body past DRAIN_BYTES is not read: the answer is written
            all the same, and such a client may miss it."""
            if self.body_read:
                return
            try:
                left = int(self.headers.get('Content-Length', '0'))
            except ValueError:
                return
            if not 0 < left <= DRAIN_BYTES:
                return
            ends = time.monotonic() + DRAIN_SECONDS   # one deadline for the whole body, however slowly it comes
            try:
                while left > 0:
                    wait = ends - time.monotonic()
                    if wait <= 0:
                        return
                    self.connection.settimeout(wait)
                    got = self.rfile.read1(min(left, 64 * 1024))
                    if not got:
                        return
                    left -= len(got)
            except OSError:   # the client stopped sending or went away: nothing more to do for it
                return

        def note_write(self):
            """A write that keeps its data in a file of its own (a rule, a form, a derived measure, an acceptance question, a reference,
            a card) leaves a line in the log: the signed-in person, what, and which run it was about."""
            what = LOGGED_WRITES[self.path]
            run = (self.payload or {}).get('saved_as')
            try:
                conn = open_workspace(output_dir / 'workspace.sqlite')
                try:
                    log_write(conn, self.user['display_name'], f'write:{what}', 'saved', {'saved_as': run[:80]} if isinstance(run, str) else None)
                finally:
                    conn.close()
            except sqlite3.Error as exc:   # the answer has gone out; the failure is not lost
                print(f'log line for {what} not written: {exc}', file=sys.stderr, flush=True)

        def post_route(self):
            if not gate.admit(self, 'POST') or gate.handle(self, 'POST'):
                return
            if api_v1.owns(urlsplit(self.path).path):
                api_v1.handle(self, 'POST', api)
                return
            if self.path == '/api/workspace/dashboards/draft':   # under the use layer's prefix, but it asks the model
                self.board_draft_post()
                return
            if self.path in ('/api/workspace/dashboards/chat/start', '/api/workspace/dashboards/chat/propose', '/api/workspace/dashboards/chat/apply'):   # a board from the chat
                self.board_chat_post()
                return
            if self.path == '/api/workspace/report-templates/run':   # under the use layer's prefix, but a question section asks the model
                self.report_run_post()
                return
            if use_layer.owns(self.path):
                self.use_route('POST')
                return
            if self.path == '/api/workspace/types' or self.path.startswith('/api/workspace/types/'):
                self.types_post()
                return
            if self.path == '/api/workspace/ask':
                self.ask_post()
                return
            if self.path == '/api/workspace/ask/threads/delete':
                self.thread_delete_post()
                return
            if self.path in ('/api/workspace/documents/upload', '/api/workspace/documents/confirm', '/api/workspace/documents/send-back', '/api/workspace/documents/remove'):
                self.documents_route('POST')
                return
            if self.path in (RULE_ITEMS, RULE_ITEMS + '/confirm', RULE_ITEMS + '/choose', RULE_ITEMS + '/draft'):
                self.rule_items_route('POST')
                return
            if self.path in (PROFILES, PROFILES + '/update', PROFILES + '/confirm', PROFILES + '/skills', PROFILES + '/skills/delete'):
                self.profiles_route('POST')
                return
            if self.path == EDITORS:
                self.editors_route('POST')
                return
            if self.path == AGENT_REQUESTS:
                self.agent_requests_route('POST')
                return
            if self.path == TYPE_GROUPS:
                self.type_groups_route('POST')
                return
            if self.path in (PROFILE_LINKS, PROFILE_LINKS + '/revoke'):
                self.profile_links_route('POST')
                return
            if self.path == MODEL + '/limits':
                self.model_limits_route()
                return
            if self.path == MODEL + '/choose':
                self.model_choose_route()
                return
            if self.path in (MCP_SERVERS, MCP_SERVERS + '/update', MCP_SERVERS + '/delete', MCP_SERVERS + '/test'):
                self.outside_route('POST')
                return
            if self.path == CHANGE_WALK:
                self.change_walk_route('POST')
                return
            if self.path == CASE_CHECK + '/run':
                self.case_check_route('POST')
                return
            if self.path == CASE_SETS + '/draft':
                self.case_sets_route('POST')
                return
            if self.path in (CASE_TEMPLATES, CASE_TEMPLATES + '/update', CASE_TEMPLATES + '/confirm'):
                self.case_templates_route('POST')
                return
            if self.path in (SHARED, SHARED + '/update', SHARED + '/confirm', SHARED + '/delete', SHARED + '/reach'):
                self.shared_route('POST')
                return
            if self.path in (MEASURES, MEASURES + '/update', MEASURES + '/confirm', MEASURES + '/delete'):
                self.measures_route('POST')
                return
            if self.path in (SKILLS, SKILLS + '/update', SKILLS + '/confirm', SKILLS + '/decide', SKILLS + '/run'):
                self.skills_route('POST')
                return
            if self.path in (MEMORY + '/propose', MEMORY + '/edit', MEMORY + '/decide', MEMORY + '/switch'):
                self.memory_route('POST')
                return
            if self.path in (FUNCTIONS, FUNCTIONS + '/update', FUNCTIONS + '/confirm', FUNCTIONS + '/debug', FUNCTIONS + '/call', FUNCTIONS + '/rerun'):
                self.functions_route('POST')
                return
            if self.path == QUESTIONS + '/rule':
                self.questions_route('POST')
                return
            if self.path.split('?')[0].startswith('/api/workspace/assistant/turns'):
                self.assistant_post()
                return
            if self.path in ('/api/workspace/query', '/api/workspace/query/text'):
                self.query_post()
                return
            if self.path in ('/api/workspace/needed', '/api/workspace/needed/update', '/api/workspace/needed/delete', '/api/workspace/needed/confirm', '/api/workspace/needed/run'):
                self.needed_route('POST')
                return
            if self.path in ('/api/workspace/relations', '/api/workspace/relations/update', '/api/workspace/relations/preview', '/api/workspace/relations/confirm', '/api/workspace/queue/confirm',
                             '/api/workspace/queue/confirm-group', '/api/workspace/queue/send-back', '/api/workspace/permissions', '/api/workspace/row-rules', '/api/workspace/column-access'):
                self.relations_post()
                return
            if self.path == '/api/workspace/pipelines' or self.path.startswith('/api/workspace/pipelines/'):
                self.pipelines_post()
                return
            if urlsplit(self.path).path in ('/api/workspace/writeback', '/api/workspace/writeback/preview', '/api/workspace/writeback/test', '/api/workspace/writeback/resend'):
                self.writeback_route('POST')
                return
            if self.path == '/api/workspace/actions' or self.path.startswith('/api/workspace/actions/'):
                self.actions_post()
                return
            if self.path == '/api/workspace/notices/read':
                try:
                    payload = self.read_json(USE_BODY)
                except (ValueError, UnicodeError) as exc:
                    self.reply(400, {'error': str(exc)})
                    return
                if payload is None:
                    return
                conn = open_workspace(output_dir / 'workspace.sqlite')
                try:
                    body = mark_read(conn, self.user, payload)
                except TypeRefused as exc:
                    self.reply(exc.status, {'error': str(exc)})
                    return
                finally:
                    conn.close()
                self.reply(200, body)
                return
            if SOURCE_PATH.fullmatch(self.path):
                self.sources_request(True)
                return
            if self.path == '/api/workspace/datasets/stage/discard':
                self.workspace_stage_discard()
                return
            if self.path == '/api/workspace/datasets/stage':
                self.workspace_stage()
                return
            if self.path == '/api/workspace/datasets/upload':
                self.workspace_upload()
                return
            if self.path == '/api/workspace/datasets/upload/preview':
                self.workspace_upload(preview=True)
                return
            if self.path == '/api/workspace/datasets/delete':
                self.workspace_delete()
                return
            if self.path in ('/api/workspace/datasets/own', '/api/workspace/datasets/own/confirm'):
                self.workspace_own(self.path.endswith('/confirm'))
                return
            if self.path in ('/api/ontology/reference/preview', '/api/ontology/reference/confirm'):
                with runs_lock:
                    self.domain_reference(self.path.endswith('/confirm'))
                return
            if self.path == '/api/ontology/library/import':
                try:
                    payload = self.read_json()
                    if payload is not None:
                        self.reply(200, import_definition(payload))
                except (ValueError, UnicodeError) as exc:
                    self.reply(400, {'error': str(exc)})
                return
            if self.path == '/api/ontology/ask':
                self.ask()
                return
            # compare, confirm, acceptance and requery read, change and write one run without a model call: they hold
            # runs_lock throughout; ask and variants wait on the model first and take it only to write (see write_back)
            if self.path == '/api/ontology/compare':
                with runs_lock:
                    self.compare()
                return
            if self.path == '/api/ontology/jobs':
                self.start_job()
                return
            if self.path == '/api/ontology/preview':
                self.preview()
                return
            if self.path == '/api/ontology/confirm':
                with runs_lock:
                    self.confirm()
                return
            if self.path == '/api/ontology/acceptance':
                with runs_lock:
                    self.acceptance()
                return
            if self.path == '/api/ontology/card':
                with runs_lock:
                    self.save_card()
                return
            if self.path == '/api/ontology/derived':
                with runs_lock:
                    self.confirm_derived()
                return
            if self.path == '/api/ontology/code-meanings':
                self.save_code_meanings()
                return
            if self.path == '/api/ontology/code-meanings/dismiss':
                self.dismiss_code_column()
                return
            if self.path == '/api/ontology/code-meanings/withdraw':
                self.withdraw_code_decision()
                return
            if self.path == '/api/ontology/bulk-approve':
                self.bulk_approve()
                return
            if self.path == '/api/ontology/code-meanings/draft':
                self.draft_code_meanings()
                return
            if self.path == '/api/ontology/repeat-rules':
                self.save_repeat_rule()
                return
            if self.path == '/api/ontology/review/confirm':
                self.confirm_again()
                return
            if self.path == '/api/ontology/views':
                self.save_view()
                return
            if self.path == '/api/ontology/pipelines/run':
                self.run_pipeline_request()
                return
            if self.path == '/api/ontology/requery':
                with runs_lock:
                    self.requery()
                return
            if self.path == '/api/ontology/rules':
                with runs_lock:
                    self.rules()
                return
            if self.path == '/api/ontology/form/draft':
                self.draft_form()
                return
            if self.path == '/api/ontology/form':
                with runs_lock:
                    self.save_form()
                return
            if self.path == '/api/ontology/variants':
                self.variants()
                return
            if self.path != '/api/ontology/build':
                self.reply(404, lang.unknown_ontology_endpoint())
                return
            try:
                payload = self.read_json()
                if payload is None:
                    return
                bundle, is_document = parse_upload(payload)
                previous = previous_version(payload)
            except (ValueError, UnicodeError) as exc:
                self.reply(400, {'error': str(exc)})
                return
            if model_missing(gateway):
                self.reply(503, {'error': no_key()})
                return
            self.reply(*finish_build(bundle, is_document, None, previous, self.user))

        def preview(self):
            try:
                payload = self.read_json()
                if payload is None:
                    return
                bundle, _ = parse_upload(payload)
            except (ValueError, UnicodeError) as exc:
                self.reply(400, {'error': str(exc)})
                return
            self.reply(200, model_preview(bundle))

        def start_job(self):
            try:
                payload = self.read_json()
                if payload is None:
                    return
                bundle, is_document = parse_upload(payload)
                previous = previous_version(payload)
            except (ValueError, UnicodeError) as exc:
                self.reply(400, {'error': str(exc)})
                return
            if model_missing(gateway):
                self.reply(503, {'error': no_key()})
                return
            job_id = uuid.uuid4().hex[:12]
            job = {'state': 'running', 'events': [], 'result': None, 'error': None, 'started_ns': time.time_ns()}   # orders the jobs of one second (workspace_tasks)
            with jobs_lock:
                jobs[job_id] = job
                keep_job(job_id, job)

            def report(stage, detail):
                with jobs_lock:
                    job['events'].append({'stage': stage, 'detail': detail,
                                          'at': datetime.now(timezone.utc).isoformat(timespec='seconds')})
                    keep_job(job_id, job)
            report('read', {'file': bundle['file']['name'], 'kind': bundle['file']['kind']})
            starter = self.user

            def run():
                try:
                    with model_ledger.acting(job_kind='build', job_id=job_id):   # the model calls of this build are its starter's, under its job (model_ledger)
                        status, body = finish_build(bundle, is_document, report, previous, starter)
                except Exception as exc:  # the job must end in a state the page can show; the server log keeps the rest
                    status, body = 500, {'error': tr(f'建模时出错：{failure_reason(exc)}', f'An error happened while modeling: {failure_reason(exc)}')}
                report('done' if status == 200 else 'failed', {})
                with jobs_lock:
                    job['state'] = 'done' if status == 200 else 'failed'
                    job['result' if status == 200 else 'error'] = body if status == 200 else body['error']
                    if status != 200 and body.get('code'):   # a block's code (model_off, model_cap), for the page and any poller
                        job['code'] = body['code']
                    keep_job(job_id, job)
            threading.Thread(target=lang.carry(run), daemon=True).start()   # in the request's context: its language (a new thread starts with none)
            self.reply(202, {'job_id': job_id})

        def job_status(self, job_id):
            with jobs_lock:
                job = jobs.get(job_id)
                snapshot = job_from_disk(job_id) if job is None else json.loads(json.dumps(job))
            if snapshot is None:
                self.reply(404, {'error': tr('找不到这个任务', 'Job not found')})
                return
            snapshot.pop('started_ns', None)   # only for the order of the task list
            self.reply(200, snapshot)

        def load_run(self, payload):
            name = str(payload.get('saved_as') or '')
            if not SAVED_NAME.match(name):
                raise ValueError(tr('saved_as 不是这个服务保存的结果名', 'saved_as is not a result name this service saved'))
            return output_dir / name

        def compare(self):
            try:
                payload = self.read_json()
                if payload is None:
                    return
                result_path = self.load_run(payload)
                reference = parse_reference(payload.get('reference'))
            except (ValueError, UnicodeError) as exc:
                self.reply(400, {'error': str(exc)})
                return
            if not result_path.exists():
                self.reply(404, {'error': tr('找不到这次上传的结果，请重新上传文件', 'The result of this upload was not found. Upload the file again')})
                return
            result = json.loads(result_path.read_text(encoding='utf-8'))
            if result['ontology']['status'] != 'auto_built_verified':
                self.reply(400, {'error': blocked_text(result, tr('不能对照参考本体', 'cannot be compared with a reference ontology'))})
                return
            result['evaluation']['reference'] = {
                'name': str(payload.get('reference_name') or tr('参考本体', 'Reference ontology'))[:120],
                'compared_at': datetime.now(timezone.utc).isoformat(timespec='seconds'),
                'diff': compare_ontologies(reference, result['ontology'])}
            write_run(result_path, result)
            self.reply(200, result)

        def domain_reference(self, save):
            try:
                payload = self.read_json()
                if payload is None:
                    return
                path = self.load_run(payload)
                result = json.loads(path.read_text(encoding='utf-8'))
                if result['ontology']['status'] != 'auto_built_verified':
                    raise ValueError(blocked_text(result, tr('不能对照领域参考', 'cannot be compared with a domain reference')))
                definition = library_definition(payload.get('reference_id'))
                stale = stale_reasons(definition, result, payload)
                if stale:
                    self.reply(409, {'error': ' '.join(stale)})
                    return
                if save and payload.get('confirmed') is not True:
                    raise ValueError(tr('请先人工确认本次对应关系，再保存。', 'Confirm this mapping by hand first, then save.'))
                mappings = payload.get('mappings')
                diff = compare_definition(definition, result, mappings)
                if not save:
                    self.reply(200, {'diff': diff})
                    return
                result.setdefault('evaluation', {})['domain_reference'] = {
                    'reference_id': definition['entry']['id'], 'reference_title': definition['entry']['title'],
                    'reference_sha256': definition['sha256'], 'source_url': definition['entry']['source_url'],
                    'source_commit': definition['entry']['commit'], 'run_sha256': run_fingerprint(result),
                    'mappings': mappings, 'diff': diff,
                    'confirmed_at': datetime.now(timezone.utc).isoformat(timespec='seconds')}
                write_run(path, result)
                self.reply(200, result)
            except FileNotFoundError:
                self.reply(404, {'error': tr('找不到这次运行，请重新打开。', 'Run not found. Open it again.')})
            except KeyError:
                self.reply(404, {'error': tr('本体库里没有这一项。', 'The ontology library has no such item.')})
            except (ValueError, UnicodeError) as exc:
                self.reply(400, {'error': str(exc)})

        def variants(self):
            try:
                payload = self.read_json()
                if payload is None:
                    return
                result_path = self.load_run(payload)
            except (ValueError, UnicodeError) as exc:
                self.reply(400, {'error': str(exc)})
                return
            bundle_path = output_dir / result_path.name.replace('.json', '.bundle.json')
            if not result_path.exists() or not bundle_path.exists():
                self.reply(404, {'error': tr('找不到这次上传的结果，请重新上传文件', 'The result of this upload was not found. Upload the file again')})
                return
            if model_missing(gateway):
                self.reply(503, {'error': no_key()})
                return
            result = json.loads(result_path.read_text(encoding='utf-8'))
            if result['ontology']['status'] != 'auto_built_verified':
                self.reply(400, {'error': blocked_text(result, tr('先看退回的原因', 'look at the reason it was sent back first'))})
                return
            bundle = with_rules(result, json.loads(bundle_path.read_text(encoding='utf-8')))
            found = propose_name_variants(result['ontology'], bundle, gateway)
            if found.get('blocked'):   # switched off or at the cap: nothing is saved, and the run keeps what it had
                self.reply(503, {'error': found['error'], 'code': found['blocked']})
                return
            if found['error'] and found['error'].startswith('模型请求失败'):
                self.reply(502, {'error': found['error']})
                return
            self.reply(200, write_back(result_path, lambda r: r['evaluation'].update(variants=found)))

        def acceptance(self):
            try:
                payload = self.read_json()
                if payload is None:
                    return
                result_path = self.load_run(payload)
                if not result_path.exists():
                    self.reply(404, {'error': tr('找不到这次上传的结果，请重新上传文件', 'The result of this upload was not found. Upload the file again')})
                    return
                result = json.loads(result_path.read_text(encoding='utf-8'))
                bundle_path = output_dir / result['saved_as'].replace('.json', '.bundle.json')
                if not bundle_path.exists():
                    self.reply(404, {'error': tr('找不到这次上传的数据，请重新上传文件', 'The data of this upload was not found. Upload the file again')})
                    return
                items = parse_acceptance(payload.get('items')) if payload.get('items') else []
                existing = {item['question']: item for item in (result['evaluation'].get('acceptance') or {}).get('items', [])}
                # the file's line keeps one list: an older run opened from the library may hold an agreement made since replaced
                shared_path = output_dir / 'acceptance' / f"{memory_key(result)}.json"
                latest = {i['question']: i for i in json.loads(shared_path.read_text(encoding='utf-8'))['items']} if shared_path.exists() else {}
                accepted_now = set()   # what the person agrees to in this request; the rest of the list was agreed earlier
                for item in items:
                    old = existing.get(item['question'])
                    same = isinstance(item.get('query'), dict) and old and item['query'] == old.get('query')
                    if item['question'] == payload.get('replace_question'):
                        item['snapshot'] = None   # explicitly accepting this query again uses the current ontology
                        accepted_now.add(item['question'])   # and is a new agreement, on the answer in front of the person now
                        continue
                    if same and old.get('snapshot') is not None:
                        # A list edit keeps server-held identity evidence; accepting a new query is a separate decision.
                        item.update({key: old.get(key) for key in ('snapshot', 'status', 'answer', 'path')})
                    # the line's list is written last by every save, so it wins a tie (agreements are stamped to the second); an
                    # agreement is made for one query, so it lends its own only when it holds this question on the same query
                    lent = latest.get(item['question']) or {}
                    agreements = [c for c in (lent.get('confirmed') if lent.get('query') == item['query'] else None, old.get('confirmed') if old else None) if c]
                    if same and agreements:
                        item['confirmed'] = max(agreements, key=lambda c: c['at'])   # the page never holds it: an edit gives back the latest agreement
                    elif not same:
                        accepted_now.add(item['question'])
            except (ValueError, UnicodeError) as exc:
                self.reply(400, {'error': str(exc)})
                return
            stored = output_dir / 'acceptance' / f"{memory_key(result)}.json"
            if not items:   # the last question was removed: this file has no fixed questions again
                result['evaluation'].pop('acceptance', None)
                stored.unlink(missing_ok=True)
            else:
                bundle = with_rules(result, json.loads(bundle_path.read_text(encoding='utf-8')))
                result['evaluation']['acceptance'] = record_confirmed(reviewed_acceptance(result, bundle, items), accepted_now,
                                                                      result['file']['sha256'], result['saved_as'])
                saved = {'saved_at': datetime.now(timezone.utc).isoformat(timespec='seconds'), 'file': result['file'],
                         'purpose': result.get('purpose'), 'items': result['evaluation']['acceptance']['items']}
                stored.parent.mkdir(parents=True, exist_ok=True)
                stored.write_text(json.dumps(saved, ensure_ascii=False, indent=1), encoding='utf-8')
            write_run(result_path, result)
            self.reply(200, result)

        def save_card(self):
            """What the client said, written down by the consultant: answers on the data-meaning card and on the open items,
            kept with the file. This run's own fixed questions are then asked again of the data, since the card may stop one;
            the file's shared list, which the next upload inherits, is not touched. Nothing is written unless every answer
            in the request is valid."""
            try:
                payload = self.read_json()
                if payload is None:
                    return
                name = str(payload.get('saved_as') or '')
                found = card_run(name)
                card, items, answered = card_for(found)
                cells_raw, items_raw = payload.get('cells') or [], payload.get('items') or []
                if not cells_raw and not items_raw:
                    raise ValueError(tr('cells、items 至少要给一样', 'Give at least one of cells and items'))
                if items_raw:
                    stale_check(found[0])   # an answer keeps what the item was about on these rows: not older ones, and a reopen must not wipe the newest run's
                now = datetime.now(timezone.utc).isoformat(timespec='seconds')
                by = payload.get('by')   # who gave the answer: the client or whoever spoke to them, said by the person writing it down; data, not a signature
                cells = check_cells(card, cells_raw, by, now)
                answers = check_answers([*items, *answered], items_raw, by, now)
            except FileNotFoundError:
                self.reply(404, {'error': tr('找不到这次运行，可能已经被删掉了', 'Run not found; it may have been deleted')})
                return
            except (ValueError, UnicodeError) as exc:
                self.reply(400, {'error': str(exc)})
                return
            result, bundle, graph = found   # a run with no card has no cell or item to answer: the checks above refused it
            key = memory_key(result)
            stored = card_file(key)
            # an unlinked item answered "incomplete" marks the other end's object as only partly in the data; a cell the request sets itself wins
            cells = self.recorded({**linked_cells([*items, *answered], answers, stored['cells'], now), **cells})
            answers = self.recorded(answers)
            kept_card = output_dir / 'cards' / f'{key}.json'
            kept_card.parent.mkdir(parents=True, exist_ok=True)
            partial = kept_card.with_name(f'{key}.json.part')
            partial.write_text(json.dumps(with_changes(stored, cells, answers, now), ensure_ascii=False, indent=1), encoding='utf-8')
            partial.replace(kept_card)   # a reader never sees half a file
            if result['evaluation'].get('acceptance'):
                checked = reviewed_acceptance(result, bundle, result['evaluation']['acceptance']['items'])
                result = {**result, 'evaluation': {**result['evaluation'], 'acceptance': checked}}
                write_run((output_dir / name), result)
            card, items, answered = card_for((result, bundle, graph))
            self.reply(200, {'card': card, 'items': items, 'answered': answered})

        def recorded(self, entries):
            """Answers as they are kept: `by` stays whoever gave the answer, and who wrote it down, the signed-in account, goes in `recorded_by`
            (and `recorded_by_id`). With --no-auth there is no account and nothing is added."""
            if self.user['id'] is None:
                return entries
            return {k: v and {**v, 'recorded_by': self.user['display_name'], 'recorded_by_id': self.user['id']} for k, v in entries.items()}

        def code_column_request(self):
            """The run, the code column and the signer a code-meanings request is about; replies and returns None when it cannot be read."""
            try:
                payload = self.read_json()
                if payload is None:
                    return None
                found = workspace_run(str(payload.get('saved_as') or ''))
                if found is None:
                    raise ValueError(tr('这份运行没有数据表，没有代码列', 'This run has no data tables, so there are no code columns'))
                profiles, enums = code_state(found[0], found[1])
                profile = next((p for p in profiles if p['id'] == payload.get('id')), None)
                if profile is None:
                    raise ValueError(tr('这一列已经不在清单上了', 'This column is no longer on the list'))
                signer = self.signer(payload)
                check_mode(payload)
                return found, profile, enums, signer, payload
            except FileNotFoundError:
                self.reply(404, {'error': tr('找不到这次运行，可能已经被删掉了', 'Run not found; it may have been deleted')})
            except (ValueError, UnicodeError) as exc:
                self.reply(400, {'error': str(exc)})
            return None

        def keep_code_state(self, found, change, what, because):
            """Write one property's element_state, work the run's answers out again, and answer with the lists as they now stand."""
            try:
                conn = open_workspace(output_dir / 'workspace.sqlite')
                try:
                    set_element_states(conn, [change])
                finally:
                    conn.close()
            except SelfConfirmation as exc:
                self.reply(403, {'error': str(exc)})
                return
            except Exception as exc:
                self.reply(500, {'error': tr(f'{what}没有保存：{type(exc).__name__}: {failure_reason(exc)}', f'{what} was not saved: {type(exc).__name__}: {failure_reason(exc)}')[:300]})
                return
            warning = recompute_warning(found[0]['saved_as'], because) or views_warning(sync_run_views(found[0]))
            self.reply(200, {**code_reply(found), **({'warning': warning} if warning else {})})

        def save_code_meanings(self):
            """A person says what some values of one code column mean: the labels are kept on the property (element_state,
            confirmed, with the open item as its evidence) over what was kept before, and every place that shows the code
            reads them from there. A blank label takes a value's meaning back; none left takes the whole confirmation back."""
            request = self.code_column_request()
            if request is None:
                return
            found, profile, enums, signer, payload = request
            try:
                stale_check(found[0])
                posted = check_enum(profile, payload.get('values'))
            except ValueError as exc:
                self.reply(400, {'error': str(exc)})
                return
            merged = merge_enum((enums.get(profile['field']) or {}).get('values') or [], posted)
            element = f'property:{memory_key(found[0])}:{profile["field"]}'
            anchors = stored_anchors(code_anchor(profile, found[1]['sources'][profile['source']]['records'], key_columns(found[0]['ontology'], profile['source'])))   # what the person looked at: the next version is held against it
            change = (element, 'confirmed', f'open_item:{profile["id"]}', signer, {'values': merged, 'mode': check_mode(payload)}, anchors) if merged else (element, 'proposed', None, signer)
            given = [f'{e["value"]} = {e["label"]}' for e in posted if e['label']]
            held = {e['value'] for e in (enums.get(profile['field']) or {}).get('values', []) if e['label']}
            taken = [e['value'] for e in posted if not e['label'] and e['value'] in held]   # a blank for a value never confirmed takes nothing back
            what = tr('，', ', ').join([*([tr(f'已确认（{tr("、", ", ").join(given)}）', f'confirmed ({", ".join(given)})')] if given else []), *([tr(f'已收回（{tr("、", ", ").join(taken)}）', f'taken back ({", ".join(taken)})')] if taken else [])])
            self.keep_code_state(found, change, tr('含义', 'meanings'), tr(f'「{profile["column"]}」的含义{what}', f'The meanings of "{profile["column"]}": {what}'))

        def save_repeat_rule(self):
            """A person says how the rows of a repeated key are read: both kept, the latest by a column, or a data error.
            Kept as a confirmed element_state with the open item as its evidence and the person who chose; {"rule": null}
            takes the choice back. Answers with the lists as they now stand."""
            try:
                payload = self.read_json()
                if payload is None:
                    return
                name = str(payload.get('saved_as') or '')
                found = card_run(name)
                if found is None:
                    raise ValueError(tr('这份运行没有数据表', 'This run has no data tables'))
                result, bundle, graph = found
                names = {t['key']: t.get('label') or t['key'] for t in normalize_proposal(result['ontology'])['object_types']}
                group = next((g for g in repeated_keys(result['ontology'], bundle, graph) if g['id'] == payload.get('id')), None)
                if group is None:
                    raise ValueError(tr('这个重复的编号已经不在清单上了', 'This repeated key is no longer on the list'))
                signer = self.signer(payload)
                element = f'repeat_rule:{memory_key(result)}:{group["rule_key"]}'
                stale_check(result)
                if 'rule' in payload and payload['rule'] is None:
                    change = (element, 'proposed', None, signer)
                    because = tr(f'{names[group["type"]]}（{group["source"]}表）重复编号的处理办法已收回', f'The way to treat repeated keys of {names[group["type"]]} (table {group["source"]}) was taken back')
                else:
                    change = (element, 'confirmed', f'open_item:{group["id"]}', signer, {**check_rule(group, payload), 'mode': check_mode(payload)})
                    said = {'keep_both': tr('每一行都留', 'Keep every row'), 'data_error': tr('当作数据错误', 'Treat it as a data error'), 'keep_latest': tr(f'只留「{change[4].get("column")}」最新的一行', f'Keep only the latest row by "{change[4].get("column")}"')}[change[4]['rule']]
                    because = tr(f'{names[group["type"]]}（{group["source"]}表）重复的编号已选「{said}」', f'The repeated keys of {names[group["type"]]} (table {group["source"]}) were set to "{said}"')
            except FileNotFoundError:
                self.reply(404, {'error': tr('找不到这次运行，可能已经被删掉了', 'Run not found; it may have been deleted')})
                return
            except (ValueError, UnicodeError) as exc:
                self.reply(400, {'error': str(exc)})
                return
            try:
                conn = open_workspace(output_dir / 'workspace.sqlite')
                try:
                    set_element_states(conn, [change])
                finally:
                    conn.close()
                found = card_run(name)   # read again: the rule is part of what every reader of the rows sees
            except SelfConfirmation as exc:
                self.reply(403, {'error': str(exc)})
                return
            except Exception as exc:
                self.reply(500, {'error': tr(f'处理办法没有保存：{type(exc).__name__}: {failure_reason(exc)}', f'The way of treating them was not saved: {type(exc).__name__}: {failure_reason(exc)}')[:300]})
                return
            warning = recompute_warning(name, because) or views_warning(sync_run_views(found[0]))
            self.reply(200, {**code_reply(found), **({'warning': warning} if warning else {})})

        def confirm_again(self):
            """{"saved_as", "id": "review:<property|repeat_rule|view|relation>:<name>", "confirmed_by"}: a person looked again at a definition
            that waited for a second look (anchors.py) and keeps it as it is. It is confirmed again, by them, on the rows of this run:
            its anchors are taken from these rows now. A definition that cannot be kept as it is (its column is no longer a code, the
            column it orders by is gone, a view that reads a meaning still waiting) is refused with the reason."""
            try:
                payload = self.read_json()
                if payload is None:
                    return
                found = workspace_run(str(payload.get('saved_as') or ''))
                if found is None:
                    raise ValueError(tr('这份运行没有数据表', 'This run has no data tables'))
                signer = self.signer(payload)
                asked = re.fullmatch(r'review:(property|repeat_rule|view|relation):(.+)', str(payload.get('id') or ''), re.S)
                if asked is None:
                    raise ValueError(tr('这一项不在“需要再看一眼”的清单上', 'This item is not on the "needs another look" list'))
                prefix, name = asked.groups()
                result, bundle, graph = found
                stale_check(result)
                conn = open_workspace(output_dir / 'workspace.sqlite')
                try:
                    row = element_rows(conn, f'{prefix}:{memory_key(result)}:', 'checked').get(name)
                    if row is None:
                        raise ValueError(tr('这一项已经不在“需要再看一眼”的清单上了', 'This item is no longer on the "needs another look" list'))
                    content, anchors = row['content'], None
                    if prefix == 'property':
                        profile = next((p for p in code_candidates(result, bundle) if p['field'] == name), None)
                        if profile is None:
                            raise ValueError(tr('这一列现在不再像一列代码，没法照旧确认；要改就去改它的含义', 'This column no longer looks like a code column, so it cannot be confirmed as before; to change it, change its meanings'))
                        anchors = code_anchor(profile, bundle['sources'][profile['source']]['records'], key_columns(result['ontology'], profile['source']))
                    elif prefix == 'repeat_rule':
                        group = next((g for g in repeated_keys(result['ontology'], bundle, graph or build_graph(result['ontology'], bundle)) if g['rule_key'] == name), None)
                        content = {**content, 'covers': sorted(o['identity'] for o in group['objects']) if group else []}
                        why = unmet(group, content) if group else None
                        if why:
                            raise ValueError(tr(f'{why}没法照旧确认，请重新选一种处理办法', f'{why}, so it cannot be confirmed as before. Pick a way of treating them again'))
                    elif prefix == 'view':
                        versions = {t['dataset']: t['version'] for t in (result.get('data_checks') or {}).get('tables', []) if t.get('status') == 'ok'}
                        anchors = view_anchor_now(conn, memory_key(result), run_id(result['saved_as']), result['ontology'], stored_tables(conn, result), name, content, versions)
                    else:
                        now = next((r for r in (result.get('data_checks') or {}).get('relations') or [] if r['key'] == name), None)
                        if now is None:
                            raise ValueError(tr('这次的数据里查不出这条关系，没法照旧确认', 'This relation cannot be found in this data, so it cannot be confirmed as before'))
                        anchors = relation_anchor(now)
                finally:
                    conn.close()
            except FileNotFoundError:
                self.reply(404, {'error': tr('找不到这次运行，可能已经被删掉了', 'Run not found; it may have been deleted')})
                return
            except (ValueError, UnicodeError) as exc:
                self.reply(400, {'error': str(exc)})
                return
            except sqlite3.Error as exc:
                self.reply(500, {'error': tr(f'再确认没有保存：{type(exc).__name__}: {failure_reason(exc)}', f'Confirming again was not saved: {type(exc).__name__}: {failure_reason(exc)}')[:300]})
                return
            self.keep_code_state(found, (row['element_id'], 'confirmed', row['evidence_ref'], signer, content, stored_anchors(anchors)), tr('再确认', 'confirmed again'), tr(f'「{name}」的定义照旧再确认了', f'The definition of "{name}" was confirmed again as before'))

        def save_view(self):
            """A person defines a named view from confirmed meanings ("有效订单": 状态码 is not 已取消) or for the latest row per key
            ("最新快照"), or takes one back ({"name", "remove": true}). Kept as a confirmed element_state with the person who
            defined it; answers with the lists, the views among them, as they now stand."""
            try:
                payload = self.read_json()
                if payload is None:
                    return
                found = workspace_run(str(payload.get('saved_as') or ''))
                if found is None:
                    raise ValueError(tr('这份运行没有数据表', 'This run has no data tables'))
                signer = self.signer(payload)
                stale_check(found[0])
                conn = open_workspace(output_dir / 'workspace.sqlite')
                try:
                    versions = {t['dataset']: t['version'] for t in (found[0].get('data_checks') or {}).get('tables', []) if t.get('status') == 'ok'}
                    message = save_definition(conn, memory_key(found[0]), payload, stored_tables(conn, found[0]), found[0]['ontology'], signer,
                                              run_id(found[0]['saved_as']), versions,
                                              propose=self.user['id'] is not None and two_person(conn)['active'])   # a person's own view waits for a second person
                finally:
                    conn.close()
            except FileNotFoundError:
                self.reply(404, {'error': tr('找不到这次运行，可能已经被删掉了', 'Run not found; it may have been deleted')})
                return
            except SelfConfirmation as exc:
                self.reply(403, {'error': str(exc)})
                return
            except StaleProposal as exc:
                self.reply(409, {'error': str(exc)})
                return
            except (ValueError, UnicodeError) as exc:
                self.reply(400, {'error': str(exc)})
                return
            except sqlite3.Error as exc:
                self.reply(500, {'error': tr(f'视图没有保存：{type(exc).__name__}: {failure_reason(exc)}', f'The view was not saved: {type(exc).__name__}: {failure_reason(exc)}')[:300]})
                return
            warning = views_warning(sync_run_views(found[0]))
            self.reply(200, {**code_reply(found), 'message': message, **({'warning': warning} if warning else {})})

        def run_pipeline_request(self):
            """{"saved_as", "pipeline": {"steps": [...]}}: the pipeline run on the tables this run stored and on its views
            (an input may name either), read-only. Answers with each node's rows in and out and, for a join, what it did (see
            pipelines.py). Nothing is written: not the workspace, not the run."""
            try:
                payload = self.read_json()
                if payload is None:
                    return
                name = str(payload.get('saved_as') or '')
                if not SAVED_NAME.match(name) or not (output_dir / name).exists():
                    raise FileNotFoundError(name)
                result = json.loads((output_dir / name).read_text(encoding='utf-8'))
                if not (result.get('data_checks') or {}).get('tables'):
                    raise ValueError(tr('这次运行没有存进工作区的表，没有数据可以编排', 'This run has no tables stored in the workspace, so there is no data to build a pipeline on'))
                found = card_run(name)   # None when the draft did not pass the checks: its tables are still stored and can be joined, but it has no definitions to read
                listed, codes = [], frozenset()
                if found is not None:
                    profiles, enums = code_state(found[0], found[1])
                    codes = {p['field'] for p in profiles} | set(enums)   # columns that are codes, confirmed or not: a sum of them means nothing
                    listed = view_context(result)['views']
                conn = readonly_workspace()   # read-only: a pipeline cannot change a table
                try:
                    tables = stored_tables(conn, result)
                    read_views(conn, run_id(name), listed)
                    reply = run_pipeline(conn, payload.get('pipeline'), tables, workspace_views(listed), codes)
                finally:
                    conn.close()
            except FileNotFoundError:
                self.reply(404, {'error': tr('找不到这次运行，可能已经被删掉了', 'Run not found; it may have been deleted')})
                return
            except (ValueError, UnicodeError) as exc:
                self.reply(400, {'error': str(exc)})
                return
            self.reply(200, reply)

        def dismiss_code_column(self):
            """A person says this column is not a code list ("不是代码"): kept as rejected on the property, so it is not offered again."""
            request = self.code_column_request()
            if request is None:
                return
            found, profile, _, signer, payload = request
            try:
                stale_check(found[0])
            except ValueError as exc:
                self.reply(400, {'error': str(exc)})
                return
            self.keep_code_state(found, (f'property:{memory_key(found[0])}:{profile["field"]}', 'rejected', f'open_item:{profile["id"]}', signer, {'mode': check_mode(payload)}), tr('“不是代码”', '"not a code"'),
                                 tr(f'「{profile["column"]}」被说成不是代码列', f'"{profile["column"]}" was said not to be a code column'))

        def withdraw_code_decision(self):
            """{"saved_as", "id": "code_meaning:<table>.<column>", "confirmed_by"}: take back what was decided about a code column, whether its
            meanings were confirmed or it was said not to be a code; the column is a question again. Answers with the lists as they now stand."""
            try:
                payload = self.read_json()
                if payload is None:
                    return
                found = workspace_run(str(payload.get('saved_as') or ''))
                if found is None:
                    raise ValueError(tr('这份运行没有数据表，没有代码列', 'This run has no data tables, so there are no code columns'))
                signer = self.signer(payload)
                stale_check(found[0])
                prefix = f'property:{memory_key(found[0])}:'
                field = str(payload.get('id') or '').removeprefix('code_meaning:')
                conn = open_workspace(output_dir / 'workspace.sqlite')
                try:
                    decided = {*element_contents(conn, prefix), *element_rejected(conn, prefix)}
                finally:
                    conn.close()
                if field not in decided:
                    raise ValueError(tr('这一列没有定过什么，没有可收回的', 'Nothing was set for this column, so there is nothing to take back'))
            except FileNotFoundError:
                self.reply(404, {'error': tr('找不到这次运行，可能已经被删掉了', 'Run not found; it may have been deleted')})
                return
            except (ValueError, UnicodeError) as exc:
                self.reply(400, {'error': str(exc)})
                return
            column = field.partition('.')[2]
            self.keep_code_state(found, (f'{prefix}{field}', 'proposed', None, signer), tr('收回', 'taken back'), tr(f'「{column}」的判断已收回', f'The judgement on "{column}" was taken back'))

        def bulk_approve(self):
            """{"saved_as", "ids", "confirmed_by"}: approve together what is in the clean band (review_stack.relation_band): relations code
            verifies completely. The band is worked out again from the stored run, and once more inside the write; an id that is not in it
            refuses the whole request and writes nothing. What is written is the approved relations only, each marked bulk and signed by
            the confirmer; what others judged before (their signatures, versions, the run's own confirmer) is left as it is. Answers with the
            lists as they now stand."""
            try:
                payload = self.read_json()
                if payload is None:
                    return
                name = str(payload.get('saved_as') or '')
                found = workspace_run(name)
                if found is None:
                    raise ValueError(tr('这份运行没有数据表', 'This run has no data tables'))
                if payload.get('mode', 'bulk') != 'bulk':
                    raise ValueError(tr('一起通过的 mode 只能是 bulk', 'The mode for approving together can only be bulk'))
                signer = self.signer(payload, required=True)
                ids = payload.get('ids')
                if not isinstance(ids, list) or not ids or len(ids) > MAX_BULK or not all(isinstance(i, str) for i in ids):
                    raise ValueError(tr(f'ids 要写成列表，至少一项，最多 {MAX_BULK} 项', f'ids must be a list of 1 to {MAX_BULK} items'))
                stale_check(found[0])
                ids = list(dict.fromkeys(ids))
                in_band = {b['id'] for b in bulk_band_of(found[0], None)}
                outside = [i for i in ids if i not in in_band]
                if outside:
                    raise ValueError(tr(f'有 {len(outside)} 件不在可以一起通过的范围里（有检查没通过，或已经定了）：{tr("、", ", ").join(i[:60] for i in outside[:5])}{"等" if len(outside) > 5 else ""}', f'{len(outside)} items are outside what can be approved together (a check failed, or they are already decided): {", ".join(i[:60] for i in outside[:5])}{" and more" if len(outside) > 5 else ""}'))
            except FileNotFoundError:
                self.reply(404, {'error': tr('找不到这次运行，可能已经被删掉了', 'Run not found; it may have been deleted')})
                return
            except (ValueError, UnicodeError) as exc:
                self.reply(400, {'error': str(exc)})
                return
            try:
                self.keep_bulk_relations(name, [i.partition(':')[2] for i in ids], ids, signer)
                found = workspace_run(name)   # read again: what was kept is part of what every reader sees
            except RunChanged as exc:
                self.reply(409, {'error': str(exc)})
                return
            except SelfConfirmation as exc:
                self.reply(403, {'error': str(exc)})
                return
            except Exception as exc:
                self.reply(500, {'error': tr(f'批量通过没有保存：{type(exc).__name__}: {failure_reason(exc)}', f'The bulk approval was not saved: {type(exc).__name__}: {failure_reason(exc)}')[:300]})
                return
            warning = views_warning(sync_run_views(found[0]))
            self.reply(200, {**code_reply(found), **({'warning': warning} if warning else {})})

        def keep_bulk_relations(self, name, keys, ids, signer):
            """Judge these relations right, in bulk, and nothing else. Inside the write lock the run is read again and the band worked out
            again from it: if a relation is no longer in it (someone judged or changed something meanwhile) nothing is written. The run's
            decisions get the approved relations added to what they were; the run's own confirmer and time, the signature and version of
            every other judgement, stay as they are."""
            path = output_dir / name
            earlier = json.loads(path.read_text(encoding='utf-8'))
            seen = {r['key']: r for r in (earlier.get('data_checks') or {}).get('relations') or []}
            changes = [(f'relation:{memory_key(earlier)}:{k}', 'confirmed', None, signer, {'mode': 'bulk'}, stored_anchors(relation_anchor(seen[k]))) for k in keys]
            conn = open_workspace(output_dir / 'workspace.sqlite')
            try:
                with element_state_writes(conn, changes) as rows:
                    result = json.loads(path.read_text(encoding='utf-8'))   # as it is now, with the write lock held
                    if newer_run(result) or not set(ids) <= {b['id'] for b in bulk_band_of(result, None)}:
                        raise RunChanged(tr('这期间清单变了，什么都没有通过；请再看一遍清单', 'The list changed in the meantime and nothing was approved. Look at the list again'))
                    confirmation = result['confirmation']
                    decisions = {**confirmation['decisions'], 'relations': {**(confirmation['decisions'].get('relations') or {}), **{k: {'verdict': 'ok'} for k in keys}}}
                    reference = confirmed_reference(result['ontology'], decisions)
                    refs = output_dir / 'references'
                    stored = refs / f"{memory_key(result)}.json"
                    if stored.exists():   # the reference the next upload is compared with has these relations too; whose it is does not change
                        self.archive_reference(refs, stored, result)
                        stored.write_text(json.dumps({**json.loads(stored.read_text(encoding='utf-8')), 'reference': reference}, ensure_ascii=False, indent=1), encoding='utf-8')
                    elements = {**(confirmation.get('elements') or {}), **{f'relations:{k}': {c: rows[change[0]][c] for c in ('state', 'evidence_ref', 'confirmed_by', 'confirmed_at', 'version')}
                                                                           for k, change in zip(keys, changes)}}
                    shown = result['evaluation'].get('reference')
                    write_run(path, {**result, 'confirmation': {**confirmation, 'decisions': decisions, 'reference': reference, 'elements': elements},
                                     'evaluation': {**result['evaluation'], **({'reference': {**shown, 'diff': compare_ontologies(parse_reference(reference), result['ontology'])}} if shown else {})}})
            finally:
                conn.close()

        def draft_code_meanings(self):
            """One call to the 字段释义员 for the code columns whose meanings nobody confirmed. The guesses are kept with
            the file and shown with the open item, each marked as strong only when the data backs it."""
            try:
                payload = self.read_json()
                if payload is None:
                    return
                found = workspace_run(str(payload.get('saved_as') or ''))
                if found is None:
                    raise ValueError(tr('这份运行没有数据表，没有代码列', 'This run has no data tables, so there are no code columns'))
            except FileNotFoundError:
                self.reply(404, {'error': tr('找不到这次运行，可能已经被删掉了', 'Run not found; it may have been deleted')})
                return
            except (ValueError, UnicodeError) as exc:
                self.reply(400, {'error': str(exc)})
                return
            if model_missing(gateway):
                self.reply(503, {'error': no_key()})
                return
            result, bundle, graph = found
            profiles, enums = code_state(result, bundle)
            open_columns = [p for p in profiles if any(v['value'] not in {e['value'] for e in (enums.get(p['field']) or {}).get('values', [])} for v in p['values'])]
            drafted = draft_meanings(open_columns, gateway, result.get('purpose') or '')
            if drafted['error']:
                self.reply(503 if drafted.get('blocked') else 502, {'error': drafted['error'], **({'code': drafted['blocked']} if drafted.get('blocked') else {})})
                return
            path = output_dir / 'code_meanings' / f'{memory_key(result)}.json'
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({'columns': {**code_drafts(result), **drafted['columns']}, 'model': drafted['model'],
                                        'asked_at': datetime.now(timezone.utc).isoformat(timespec='seconds')}, ensure_ascii=False, indent=1), encoding='utf-8')
            self.reply(200, {**code_reply(found), 'rejected': drafted['rejected']})

        def draft_form(self):
            """One call to the 字段释义员; what a person already wrote is kept."""
            try:
                payload = self.read_json()
                if payload is None:
                    return
                name = str(payload.get('saved_as') or '')
                result, bundle, _ = kept(name)
            except FileNotFoundError:
                self.reply(404, {'error': tr('找不到这次运行，可能已经被删掉了', 'Run not found; it may have been deleted')})
                return
            except (ValueError, UnicodeError) as exc:
                self.reply(400, {'error': str(exc)})
                return
            if model_missing(gateway):
                self.reply(503, {'error': no_key()})
                return
            handover = result['evaluation'].get('handover') or handover_form(result['ontology'], bundle)
            drafted = draft_descriptions(result['ontology'], bundle, handover, gateway, result.get('purpose') or '')
            if drafted['error']:
                self.reply(503 if drafted.get('blocked') else 502, {'error': drafted['error'], **({'code': drafted['blocked']} if drafted.get('blocked') else {})})
                return

            def keep_person(was, new):
                """The draft fills in what nobody wrote yet; an object's or field's text a person wrote stays."""
                if was is None:
                    return new
                head = new if was.get('drafted') else was
                fields = dict(was['fields'])
                for path, f in new['fields'].items():
                    if fields.get(path, {}).get('drafted', True):
                        fields[path] = f
                return {**head, 'fields': fields}

            def merge(run):
                run['evaluation'].setdefault('handover', handover)
                old = form_state(run) or {'types': {}}
                types = {key: keep_person(old['types'].get(key), new) for key, new in drafted['types'].items()}
                stored = {'types': {**old['types'], **types}, 'model': drafted['model'], 'prompt_version': drafted['prompt_version']}
                form_path(run).parent.mkdir(parents=True, exist_ok=True)
                form_path(run).write_text(json.dumps(stored, ensure_ascii=False, indent=1), encoding='utf-8')
                run['evaluation']['form'] = {**form_state(run), 'rejected': drafted['rejected']}
            self.reply(200, write_back(output_dir / name, merge))

        def save_form(self):
            try:
                payload = self.read_json()
                if payload is None:
                    return
                name = str(payload.get('saved_as') or '')
                result, bundle, _ = kept(name)
                handover = result['evaluation'].get('handover') or handover_form(result['ontology'], bundle)
                form = parse_form(payload.get('form'), handover)
            except FileNotFoundError:
                self.reply(404, {'error': tr('找不到这次运行，可能已经被删掉了', 'Run not found; it may have been deleted')})
                return
            except (ValueError, UnicodeError) as exc:
                self.reply(400, {'error': str(exc)})
                return
            old = form_state(result) or {}
            stored = {**{k: v for k, v in old.items() if k != 'types'}, 'types': {**old.get('types', {}), **form['types']}}
            form_path(result).parent.mkdir(parents=True, exist_ok=True)
            form_path(result).write_text(json.dumps(stored, ensure_ascii=False, indent=1), encoding='utf-8')
            result['evaluation'].setdefault('handover', handover)
            result['evaluation']['form'] = form_state(result)
            write_run((output_dir / name), result)
            self.reply(200, result)

        def rules(self):
            """Adopt or decline rules for this file: {saved_as, adopted: [rule ids], declined: [rule ids]}, each the whole list."""
            try:
                payload = self.read_json()
                if payload is None:
                    return
                name = str(payload.get('saved_as') or '')
                result, bundle, graph = kept(name)
                adopted, declined = payload.get('adopted') or [], payload.get('declined') or []
                if not all(isinstance(x, str) for x in [*adopted, *declined]):
                    raise ValueError(tr('adopted 和 declined 要写规则 id', 'adopted and declined must be rule ids'))
            except FileNotFoundError:
                self.reply(404, {'error': tr('找不到这次运行，可能已经被删掉了', 'Run not found; it may have been deleted')})
                return
            except (ValueError, UnicodeError) as exc:
                self.reply(400, {'error': str(exc)})
                return
            now = rules_state(result, bundle, graph)
            known = {r['id']: {k: v for k, v in r.items() if k != 'violations'} for r in now['candidates'] + now['adopted']}
            missing = [x for x in adopted if x not in known]
            if missing:
                self.reply(400, {'error': tr(f'这份数据里没有这条规则：{missing[0]}', f'This data has no such rule: {missing[0]}')})
                return
            stored = output_dir / 'rules' / f"{memory_key(result)}.json"
            stored.parent.mkdir(parents=True, exist_ok=True)
            stored.write_text(json.dumps({'adopted': [known[x] for x in adopted], 'declined': sorted(set(declined) - set(adopted))},
                                         ensure_ascii=False, indent=1), encoding='utf-8')
            result['evaluation']['rules'] = rules_state(result, bundle, graph)
            write_run((output_dir / name), result)
            self.reply(200, result)

        def confirm(self):
            try:
                payload = self.read_json()
                if payload is None:
                    return
                result_path = self.load_run(payload)
                if not result_path.exists():
                    self.reply(404, {'error': tr('找不到这次上传的结果，请重新上传文件', 'The result of this upload was not found. Upload the file again')})
                    return
                result = json.loads(result_path.read_text(encoding='utf-8'))
                reference = confirmed_reference(result['ontology'], payload.get('decisions'))
                signer = self.signer(payload)
                if payload['decisions'].get('relations'):   # a relation judged right keeps what its check found: only the newest run's
                    stale_check(result)
                cleared = payload.get('cleared') or []   # relations the page held a verdict on (as kept) and clicked off: a verdict taken back, not silence
                if not isinstance(cleared, list) or not all(isinstance(k, str) for k in cleared):
                    raise ValueError(tr('cleared 要写成关系编号的列表', 'cleared must be a list of relation ids'))
                kept_bulk = bulk_judged(result)   # a page that loaded before a bulk approval does not have it: its silence about it is not a verdict
                silent = {k for k in kept_bulk if k not in cleared and not ((payload['decisions'].get('relations') or {}).get(k) or {}).get('verdict')}
                if silent:
                    payload = {**payload, 'decisions': {**payload['decisions'], 'relations': {**(payload['decisions'].get('relations') or {}), **{k: {'verdict': 'ok'} for k in silent}}}}
                    reference = confirmed_reference(result['ontology'], payload['decisions'])
            except (ValueError, UnicodeError) as exc:
                self.reply(400, {'error': str(exc)})
                return
            earlier = result.get('confirmation') or {}
            if earlier.get('decisions') == payload.get('decisions') and earlier.get('confirmed_by') == signer and 'elements' in earlier:
                self.reply(200, result)   # the same judgement again (a retried call): nothing new to keep
                return
            try:   # the workspace rows are written first but kept only once the run files are written too: the two never disagree
                rules = repeat_rules(result)   # read before the write below holds the workspace
                conn = open_workspace(output_dir / 'workspace.sqlite')
                try:
                    on_file = element_ids(conn, 'object_type:') + element_ids(conn, 'relation:')
                    changes = element_changes(memory_key(result), payload['decisions'], (result.get('data_checks') or {}).get('keys') or [], signer, on_file)
                    seen = {r['key']: r for r in (result.get('data_checks') or {}).get('relations') or []}
                    for name, change in list(changes.items()):   # a relation judged right keeps what the check found when it was judged
                        kind, _, rkey = name.partition(':')
                        if kind == 'relations' and change[1] == 'confirmed' and rkey in seen:
                            changes[name] = (*change, None, stored_anchors(relation_anchor(seen[rkey])))
                    for k in silent & seen.keys():   # the bulk approval stays as it was: its signer, its mark, its version
                        changes[f'relations:{k}'] = (changes[f'relations:{k}'][0], 'confirmed', None, kept_bulk[k]['confirmed_by'], {'mode': 'bulk'}, stored_anchors(relation_anchor(seen[k])))
                    with element_state_writes(conn, list(changes.values())) as rows:
                        if json.loads(result_path.read_text(encoding='utf-8')).get('confirmation') != result.get('confirmation'):   # read again with the write lock held
                            raise RunChanged(tr('这期间这次运行的确认有了变化（比如别人批量通过了关系），什么都没有保存；请刷新页面后再确认', 'The confirmations of this run changed in the meantime (for example someone approved relations in bulk) and nothing was saved. Refresh the page and confirm again'))
                        result = self.keep_confirmation(result, result_path, payload, reference, signer, rules, {
                            name: {k: rows[change[0]][k] for k in ('state', 'evidence_ref', 'confirmed_by', 'confirmed_at', 'version')}
                            for name, change in changes.items()})
                finally:
                    conn.close()
            except RunChanged as exc:
                self.reply(409, {'error': str(exc)})
                return
            except SelfConfirmation as exc:
                self.reply(403, {'error': str(exc)})
                return
            except Exception as exc:   # whatever failed, the person is told and nothing of the confirmation is kept
                self.reply(500, {'error': tr(f'确认没有保存：{type(exc).__name__}: {failure_reason(exc)}', f'The confirmation was not saved: {type(exc).__name__}: {failure_reason(exc)}')[:300]})
                return
            self.reply(200, result)

        def archive_reference(self, refs, stored, result):
            """A changed judgement replaces the old one; keep the old one so it can still be read."""
            if stored.exists():
                old = json.loads(stored.read_text(encoding='utf-8'))
                (refs / 'history').mkdir(exist_ok=True)
                (refs / 'history' / f"{result['file']['sha256'][:8]}-{old['confirmed_at'].replace(':', '')}.json").write_text(
                    json.dumps(old, ensure_ascii=False, indent=1), encoding='utf-8')

        def keep_confirmation(self, result, result_path, payload, reference, signer, rules, elements):
            """Write what a saved confirmation changes in the run files; returns the run as it now stands."""
            now = datetime.now(timezone.utc).isoformat(timespec='seconds')
            refs = output_dir / 'references'
            refs.mkdir(parents=True, exist_ok=True)
            stored = refs / f"{memory_key(result)}.json"
            self.archive_reference(refs, stored, result)
            stored.write_text(json.dumps(
                {'confirmed_at': now, 'confirmed_by': signer, 'purpose': result.get('purpose'), 'saved_as': result['saved_as'], 'file': result['file'], 'reference': reference}, ensure_ascii=False, indent=1), encoding='utf-8')
            result['confirmation'] = {'confirmed_at': now, 'confirmed_by': signer, 'decisions': payload['decisions'], 'reference': reference, 'elements': elements}
            result['evaluation']['reference'] = {'name': tr('你确认过的本体', 'The ontology you confirmed'), 'confirmed': True, 'confirmed_at': now, 'confirmed_by': signer, 'purpose': result.get('purpose'), 'compared_at': now,
                                                 'diff': compare_ontologies(parse_reference(reference), result['ontology'])}
            acceptance = result['evaluation'].get('acceptance')
            bundle_path = output_dir / result['saved_as'].replace('.json', '.bundle.json')
            if acceptance and result['file'].get('kind') != 'document' and bundle_path.exists():
                bundle = {**json.loads(bundle_path.read_text(encoding='utf-8')), 'repeat_rules': rules}
                # only this run's own copy: the file's shared list may be newer than this run, and the next upload inherits it as it is
                result['evaluation']['acceptance'] = reviewed_acceptance(result, bundle, acceptance['items'])
            write_run(result_path, result)
            return result

        def confirm_derived(self):
            """A person confirms a derived measure: code checks the formula again, keeps it with the file, and answers
            again every question of this run that was waiting for it."""
            try:
                payload = self.read_json()
                if payload is None:
                    return
                result_path = self.load_run(payload)
                if not result_path.exists():
                    self.reply(404, {'error': tr('找不到这次上传的结果，请重新上传文件', 'The result of this upload was not found. Upload the file again')})
                    return
                result = json.loads(result_path.read_text(encoding='utf-8'))
                if result['file'].get('kind') == 'document':
                    raise ValueError(tr('文档没有数据行，不能定义指标', 'The document has no data rows, so no measure can be defined'))
                formula, why = parse_derived(result['ontology'], payload.get('derive'))
                if formula is None:
                    raise ValueError(why)
            except (ValueError, UnicodeError) as exc:
                self.reply(400, {'error': str(exc)})
                return
            key = memory_key(result)
            kept = [d for d in derived_of(key) if (d['type'], d['label']) != (formula['type'], formula['label'])]
            measures = kept + [{**formula, 'confirmed_at': datetime.now(timezone.utc).isoformat(timespec='seconds')}]
            (output_dir / 'derived').mkdir(parents=True, exist_ok=True)
            (output_dir / 'derived' / f'{key}.json').write_text(json.dumps({'measures': measures}, ensure_ascii=False, indent=1), encoding='utf-8')
            bundle = with_rules(result, json.loads((output_dir / result['saved_as'].replace('.json', '.bundle.json')).read_text(encoding='utf-8')))
            reviewed = without_wrong(result['ontology'], (result.get('confirmation') or {}).get('decisions'))
            graph = build_graph(result['ontology'], bundle)
            cells = card_cells(result, bundle, graph)
            answer_with = make_answerer(result, bundle, reviewed, measures, cells, graph)
            rounds = [*(result['evaluation'].get('asked') or []), *([result['evaluation']['questions']] if result['evaluation'].get('questions') else [])]
            for answered in rounds:
                for i, item in enumerate(answered.get('items') or []):
                    wanted = ((item.get('query') or {}).get('measure') or {}).get('derived') if isinstance(item.get('query'), dict) else None
                    if wanted != formula['label'] or item.get('query', {}).get('start') != formula['type']:
                        continue
                    again = answer_with(item['query'], item['question'], item.get('definitions_used'), check=not item.get('edited'), told=item.get('definitions_told') or [])
                    answered['items'][i] = {**{k: v for k, v in item.items() if k not in ('derive', 'reason', 'answer', 'path', 'status', 'evidence', 'unmet', 'upstream', 'understood')}, **again}
                answered['answered'] = sum(x['status'] == 'answered' for x in answered.get('items') or [])
            result['evaluation']['derived'] = measures
            write_run(result_path, result)
            self.reply(200, result)

        def requery(self):
            """A question asked again with one of its conditions taken off, answered by code alone (so with no model key
            too). The answer is kept as a new round beside the others; the page can accept it in place of the old one."""
            try:
                payload = self.read_json()
                if payload is None:
                    return
                result_path = self.load_run(payload)
                question, drop = payload.get('question'), payload.get('drop')
                if not isinstance(question, str) or not isinstance(drop, dict) or not {'field', 'equals'} <= drop.keys():
                    raise ValueError(tr('要写清题目原文，和要去掉的条件 {"field": …, "equals": …}', 'Give the original question and the condition to remove {"field": …, "equals": …}'))
            except (ValueError, UnicodeError) as exc:
                self.reply(400, {'error': str(exc)})
                return
            bundle_path = output_dir / result_path.name.replace('.json', '.bundle.json')
            if not result_path.exists() or not bundle_path.exists():
                self.reply(404, {'error': tr('找不到这次上传的结果，请重新上传文件', 'The result of this upload was not found. Upload the file again')})
                return
            result = json.loads(result_path.read_text(encoding='utf-8'))
            if result['file'].get('kind') == 'document':
                self.reply(400, {'error': tr('文档没有数据行可以查询；评测二只对数据表可用', 'The document has no data rows to query; evaluation two works only on data tables')})
                return
            if result['ontology']['status'] != 'auto_built_verified':
                self.reply(400, {'error': blocked_text(result, tr('不能出题', 'cannot set questions'))})
                return
            evaluation = result['evaluation']
            accepted = (evaluation.get('acceptance') or {}).get('items') or []
            # the questions asked one by one, newest first; then the model's own round, which the page offers this for too
            asked = [i for r in reversed(evaluation.get('asked') or []) for i in reversed(r['items']) if i['question'] == question]
            own_round = [i for i in (evaluation.get('questions') or {}).get('items') or [] if i['question'] == question]
            candidates = asked + own_round + [i for i in accepted if i['question'] == question]
            if not candidates:
                self.reply(404, {'error': tr('找不到这道题，可能已经被删掉了', 'Question not found; it may have been deleted')})
                return
            queried = [i for i in candidates if isinstance(i.get('query'), dict)]
            if not queried:
                self.reply(400, {'error': tr('这道题没有查询，不能去掉条件重算', 'This question has no query, so a condition cannot be removed and recomputed')})
                return
            where_of = lambda i: i['query'].get('where') if isinstance(i['query'].get('where'), list) else []
            # the check pack names a field without its table, the query may carry it ("orders.地区")
            same = lambda w: isinstance(w, dict) and drop['field'] in (w.get('field'), str(w.get('field')).partition('.')[2]) \
                and w.get('equals') == drop['equals']
            # the latest version still holding the condition: an accepted question keeps it after the ask was edited
            found = next((i for i in queried if any(map(same, where_of(i)))), None)
            if found is None:
                self.reply(400, {'error': tr('这道题的查询里没有这个条件', 'The query of this question has no such condition')})
                return
            query = {**found['query'], 'where': [w for w in where_of(found) if not same(w)]}
            reviewed = without_wrong(result['ontology'], (result.get('confirmation') or {}).get('decisions'))
            bundle = with_meanings(result, json.loads(bundle_path.read_text(encoding='utf-8')))
            answer = make_answerer(result, bundle, reviewed, derived_of(memory_key(result)), card_cells(result, bundle))(query, question, check=False)   # the person took a condition off on purpose
            dropped = [*((found.get('edited') or {}).get('dropped') or []), {'field': drop['field'], 'equals': drop['equals']}]
            evaluation.setdefault('asked', []).append({
                'prompt_version': None, 'model': None, 'asked_at': datetime.now(timezone.utc).isoformat(timespec='seconds'),
                'items': [{'question': question, 'reasoning': '', 'query': query, **answer, 'asked': True, 'edited': {'dropped': dropped}}],
                'answered': int(answer['status'] == 'answered'), 'total': 1, 'error': None})
            write_run(result_path, result)
            self.reply(200, result)

        def ask(self):
            try:
                payload = self.read_json()
                if payload is None:
                    return
                name = str(payload.get('saved_as') or '')
                if not SAVED_NAME.match(name):
                    raise ValueError(tr('saved_as 不是这个服务保存的结果名', 'saved_as is not a result name this service saved'))
                question = payload.get('question')
                if question is not None and (not isinstance(question, str) or not 0 < len(question.strip()) <= 300):
                    raise ValueError(tr('问题要写 1–300 个字', 'The question must be 1 to 300 characters'))
            except (ValueError, UnicodeError) as exc:
                self.reply(400, {'error': str(exc)})
                return
            result_path, bundle_path = output_dir / name, output_dir / name.replace('.json', '.bundle.json')
            if not result_path.exists() or not bundle_path.exists():
                self.reply(404, {'error': tr('找不到这次上传的结果，请重新上传文件', 'The result of this upload was not found. Upload the file again')})
                return
            if model_missing(gateway):
                self.reply(503, {'error': no_key()})
                return
            with runs_lock:
                result = json.loads(result_path.read_text(encoding='utf-8'))
            if result['file'].get('kind') == 'document':
                self.reply(400, {'error': tr('文档没有数据行可以查询；评测二只对数据表可用', 'The document has no data rows to query; evaluation two works only on data tables')})
                return
            if result['ontology']['status'] != 'auto_built_verified':
                self.reply(400, {'error': blocked_text(result, tr('不能出题', 'cannot set questions'))})
                return
            bundle = with_meanings(result, json.loads(bundle_path.read_text(encoding='utf-8')))
            reviewed = without_wrong(result['ontology'], (result.get('confirmation') or {}).get('decisions'))
            cells = card_cells(result, bundle)
            answerer = make_answerer(result, bundle, reviewed, derived_of(memory_key(result)), cells)
            answered = ask_questions(reviewed, bundle, gateway, question.strip() if question else None, derived=derived_of(memory_key(result)), card=cells,
                                     answerer=answerer, definitions=answerer.definitions)
            if answered.get('blocked'):   # switched off or at the cap: nothing is saved, and the run keeps the answers it had
                self.reply(503, {'error': answered['error'], 'code': answered['blocked']})
                return
            if answered['error'] and answered['error'].startswith('模型请求失败'):
                self.reply(502, {'error': answered['error']})
                return
            keeps = self.user['role'] != 'viewer'   # a viewer reads: the answer comes back and nothing is written into the run
            with runs_lock:
                latest = json.loads(result_path.read_text(encoding='utf-8'))
                if (latest.get('confirmation') or {}).get('decisions') != (result.get('confirmation') or {}).get('decisions'):
                    self.reply(409, {'error': tr('等待回答期间，本体的人工确认已改变。这次回答没有保存，请按最新确认重新提问。', 'The ontology confirmations changed while waiting for the answer. This answer was not saved; ask again on the latest confirmations.')})
                    return
                if keeps:
                    answered = {**answered, 'asked_by': self.user['display_name'], 'asked_by_id': self.user['id']}   # who put the question to the run
                if question:
                    latest['evaluation'].setdefault('asked', []).append(answered)
                else:
                    latest['evaluation']['questions'] = answered
                if keeps:
                    write_run(result_path, latest)
                    conn = open_workspace(output_dir / 'workspace.sqlite')
                    try:
                        log_write(conn, self.user['display_name'], 'write:ask', 'saved', {'saved_as': name[:80]})
                    finally:
                        conn.close()
            self.reply(200, latest)

    def run_schedules(now=None):
        """Run every schedule that is due (workspace_schedules.tick); main() calls it once a minute, a test calls it with the time it wants."""
        schedule_conn = open_workspace(output_dir / 'workspace.sqlite')
        try:
            ran = schedule_tick(schedule_conn, runs_lock, readonly_workspace, llm, now)
            ask_schedules.tick(schedule_conn, now)   # the scheduled questions and boards: each subscriber's own answer, pushed (ask_schedules)
            return ran
        finally:
            schedule_conn.close()

    if (output_dir / 'workspace.sqlite').exists():   # a data directory that has no workspace yet is not given one by starting
        startup = open_workspace(output_dir / 'workspace.sqlite')
        try:
            interrupted_runs(startup)   # a pull or run left "running" by a process that is gone
            import_staging.sweep_tables(startup)   # and a staging table its copy in pieces left behind
        finally:
            startup.close()
    server = _WorkspaceHTTPServer(('127.0.0.1', port), Handler)
    server.settled = threading.Event()   # set once the start-up judgement of value rules is done
    server.writeback = writeback.Sender(output_dir / 'workspace.sqlite').start()   # sends approved write-backs, outside every request and lock
    close_server = server.server_close

    def server_close():
        close_server()
        server.writeback.stop()
    server.server_close = server_close

    def settle_at_start():
        """A confirmed type whose value rules are not known to hold on its data (an older version confirmed it, or took an upload) is judged once the port is
        open, so a slow count does not hold up the start; until it is done, the first question or readout that would use the type waits for it."""
        try:
            if (output_dir / 'workspace.sqlite').exists():
                conn = open_workspace(output_dir / 'workspace.sqlite')
                try:
                    settle_rules(conn)
                finally:
                    conn.close()
        except Exception as exc:   # never a reason for the service not to run: the readers judge again when they use a type
            print(f'value rules were not judged at start: {type(exc).__name__}', file=sys.stderr, flush=True)
        finally:
            server.settled.set()
    threading.Thread(target=settle_at_start, name='value-rules-at-start', daemon=True).start()
    server.run_schedules = run_schedules
    server.gate = gate
    server.mailer = notice_email.Sender(output_dir / 'workspace.sqlite').start()   # sends what notices queued, outside every request and lock
    gate.origins |= {f'http://{h}:{server.server_port}' for h in LOOPBACK}   # the port is known only now when port=0
    return server


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, default=8767)
    parser.add_argument('--data-dir', type=Path, default=ROOT / 'output/ontology-runs',
                        help='where runs, confirmations and rules are kept; point a trial run elsewhere')
    parser.add_argument('--origin', action='append', default=[], metavar='URL',
                        help='an address people reach the service at besides http://127.0.0.1:<port> (the https address of the proxy in front, or a dev server); repeat for several')
    parser.add_argument('--trusted-proxy', action='append', default=None, metavar='ADDRESS',
                        help='the address of the proxy in front, whose X-Forwarded-For is believed (default with an https --origin: this machine); repeat for several')
    parser.add_argument('--page-dir', type=Path, default=None, metavar='PATH',
                        help='serve the built page (landing-page/dist/client) from this service, so one process and one address are the whole install')
    parser.add_argument('--no-auth', action='store_true', help='no sign-in: every request is the local admin. Only for a trial on your own machine; needs ONTOPOC_DEV=1, and refuses --origin and proxied requests')
    parser.add_argument('--demo', action='store_true', help='public demo: POST /api/auth/demo gives each visitor a read-only guest account (also on with ONTOPOC_DEMO=1); not with --no-auth')
    args = parser.parse_args(argv)
    demo_on = args.demo or os.environ.get('ONTOPOC_DEMO') == '1'
    if demo_on and args.no_auth:
        parser.error('--demo 不能和 --no-auth 一起用：演示要有访客账号，不能关登录 / --demo cannot be used with --no-auth')
    gateway = gateway_from_env()
    os.umask(0o077)   # files the service makes (runs, confirmations, the model log, the workspace) are this account's only
    try:
        server = make_server(args.port, gateway, output_dir=args.data_dir, no_auth=args.no_auth, origins=args.origin, trusted_proxies=args.trusted_proxy, page_dir=args.page_dir, demo=demo_on)
    except ValueError as exc:
        parser.error(str(exc))
    except schema_version.SchemaError as exc:   # a file this build must not open (newer, or an upgrade that cannot be made safely): said once, in both languages, no server
        for language in ('zh', 'en'):
            print(schema_version.message_in(exc, language), file=sys.stderr, flush=True)
        raise SystemExit(1)
    print(f'Ontology API: http://127.0.0.1:{server.server_port}'
          + ('' if gateway else '  (no model key: set DEEPSEEK_API_KEY or OPENROUTER_API_KEY to build ontologies)'), flush=True)
    problem = model_setting_problem()
    if problem:
        print(f'Model setting: {problem}', flush=True)
    if args.no_auth:
        print('Sign-in is OFF (--no-auth): every request is the local admin. Do not use this on a shared machine.', flush=True)
    elif server.gate.needs_first_admin():
        if server.gate.setup_code:   # the one-time setup code: here in the log and in its file, never over HTTP (auth_http)
            print(f'No accounts yet. Open the page and make the first admin with this one-time setup code: {server.gate.setup_code}\n'
                  f'  It is also in {server.gate.setup_file()} (readable by this account only). It works once, for {SETUP_TTL // 60} minutes, and only until this service restarts.', flush=True)
        print('Or make the first admin on this machine:  python -m ontology_poc_generator.accounts create-admin'
              + ('' if args.data_dir == ROOT / 'output/ontology-runs' else f' --data-dir {args.data_dir}'), flush=True)
    stop = threading.Event()
    threading.Thread(target=schedule_loop, args=(server.run_schedules, stop), name='schedules', daemon=True).start()
    if demo_on:
        from ontology_poc_generator import demo
        print('Demo mode is ON: visitors get read-only guest accounts (POST /api/auth/demo).', flush=True)
        threading.Thread(target=demo.cleanup_loop, args=(server.gate.connect, stop), name='demo-cleanup', daemon=True).start()
    if not args.no_auth:   # old addresses erased and the log's head printed here, once a day (audit_log.daily)
        threading.Thread(target=audit_log.daily_loop, args=(server.gate.connect, stop), name='audit-daily', daemon=True).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        server.server_close()


if __name__ == '__main__':
    main()
