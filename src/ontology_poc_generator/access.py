"""Which role a route needs, and which capability. One table, default deny: a route that is not in it needs an admin, and tests/test_access.py fails when the
server has a route the table does not list. Row and field rules (a later round) hang off the same lookup.

Each row also names the capability (rights.CAPS) a POST uses: what a custom role may withdraw from its base role (rights.py). The built-in roles hold every
capability of the routes their rank allows (rights.BUILTIN, derived from this table), so for them the column decides nothing the role does not already decide;
a POST with none says why in NO_CAP. One pattern that holds both an edit and its confirmation names the confirmation's path apart (by_path)."""
from __future__ import annotations

import re

from ontology_poc_generator.accounts import RANK

PUBLIC = 'public'    # no sign-in needed
SESSION = 'session'  # any signed-in person, whatever the role
UNLIMITED = 'unlimited'   # a builder or an admin whom no type list and no row rule limits (auth_http.limited_anywhere): the early screen's runs hold whole tables

_RUNS = r'/api/ontology/runs(/.+)?'
_UPLOAD_AND_DELETE = r'/api/workspace/datasets/(upload(/preview)?|delete)'



class by_path:
    """The capability of a route pattern that holds several acts: `default`, or the one named for an exact path (its confirmation, mostly)."""

    def __init__(self, default: str, exact: dict[str, str]):
        self.default, self.exact = default, dict(exact)

    def of(self, path: str) -> str:
        return self.exact.get(path, self.default)

    def __repr__(self) -> str:
        return f'by_path({self.default!r}, {self.exact!r})'


# (method, pattern, role, capability): the role as before; the capability a custom role may withdraw (None: a read, or a reason in NO_CAP)
TABLE: list[tuple[str, str, str, object]] = [
    ('GET', r'/api/ontology/health', PUBLIC, None),   # the service answers {ok} to a stranger and the code fingerprint only to a signed-in person
    ('POST', r'/api/auth/login', PUBLIC, None),
    ('POST', r'/api/auth/demo', PUBLIC, None),   # demo mode only: a guest viewer account for a visitor
    # the first admin, made from the page before any account exists: unauthenticated by design, guarded by the one-time setup code the service writes to its log and
    # to first-admin-code in the data folder (never served), counted like sign-in tries, Origin-checked like every POST; once any account exists it answers 404 (auth_http)
    ('POST', r'/api/auth/setup', PUBLIC, None),
    ('GET', r'/api/auth/me', SESSION, None),
    ('POST', r'/api/auth/(logout|password)', SESSION, None),
    ('GET', r'/api/auth/tokens', SESSION, None),
    ('GET', r'/api/workspace/readiness', SESSION, None),   # what this server is set up for: per capability a boolean and a reason code; the setting's name to an admin only (readiness)
    ('POST', r'/api/auth/tokens(/revoke)?', SESSION, None),
    # read
    # downloads with provenance (downloads, V3): a type's rows as .xlsx, a kept answer's table as CSV or .xlsx; GETs that write nothing (one read, rolled back),
    # holding only the rows and columns the reader (or the person a token acts as) may read, with a provenance sheet naming them; past MAX_ROWS refused (413)
    ('GET', r'/api/workspace/types/[^/]+/download', 'viewer', None),
    ('GET', r'/api/workspace/ask/[0-9]+/download', 'viewer', None),
    ('GET', r'/api/workspace/(datasets|types|relations)(/.+)?', 'viewer', None),   # what a person sees of types and relations is filtered by who they are (type_access); a dataset's rows (?format=csv or xlsx) are refused to a viewer and to whom it is hidden (dataset_hidden)
    ('GET', r'/api/workspace/graph/(relations|lineage)', 'viewer', None),   # the drawings leave out what this person may not see, like the pages they are made of (ontology_graph)
    ('GET', r'/api/workspace/type-groups', 'viewer', None),   # groups on object types, only the types the reader may see; a group grants nothing (type_groups)
    ('POST', r'/api/workspace/type-groups', 'builder', 'edit_types'),   # a group set, its types moved in (a line of each moved type's log), renamed (a line of the group's); only types the writer may see (type_groups)
    ('GET', r'/api/workspace/(tasks|relation-form|queue(/group)?)', 'builder', None),   # the task list quotes keys and the reasons the model's suggestions were dropped, which carry values
    ('GET', r'/api/workspace/actions(/.+)?', 'builder', None),   # actions are for builders: a viewer runs and reads none (object_actions.action_visible)
    ('GET', r'/api/workspace/agent-requests(/[^/]+)?', 'viewer', None),   # agents' action requests: every call for a builder or an admin at the page, a token's own calls only, a viewer's own; values kept from the reader left out (agent_requests)
    ('POST', r'/api/workspace/agent-requests', 'viewer', 'edit_actions'),   # an agent's action request (agent_requests.submit): a pending record for a person to approve; a viewer's token is refused there, with its reason code, and the call kept (BELOW_RANK)
    ('GET', r'/api/workspace/writeback', 'builder', None),   # ?action=: its write-back settings (a secret header only says it is set) and the sends the reader may read (writeback.detail)
    ('POST', r'/api/workspace/writeback(/(preview|test|resend))?', 'builder', 'edit_actions'),   # set up, show and test-send, resend: a person signed in only (WRITEBACK_POSTS)
    ('GET', r'/api/workspace/pipelines(/.+)?', 'builder', None),   # pipelines are for builders: their steps and previews quote the data (workspace_pipelines.pipeline_visible)
    ('GET', r'/api/workspace/(sources|schedules)(/.+)?', 'builder', None),   # a builder picks a source's tables and sets schedules; the connection details are shown to an admin only (workspace_sources.public_source)
    ('GET', r'/api/workspace/ask/+tally/?', 'builder', None),   # the team's questions counted by outcome: no question, no asker (workspace_questions.tally)
    ('GET', r'/api/workspace/ask/threads(/[0-9]+)?', 'viewer', None),   # the team's shared threads: every member's list (a token its own, a demo guest theirs), each turn as the reader may see it (ask_threads)
    ('GET', r'/api/workspace/ask(/.+)?', 'viewer', None),   # a person's own questions and answers, within what they may see (workspace_questions)
    ('GET', r'/api/workspace/explore/.+', 'viewer', None),   # the explorer reads through type visibility, viewer visibility and row rules like the objects tab (explorer)
    ('POST', r'/api/workspace/explore/(table|chart)', 'viewer', None),   # a POST only because the query is long; nothing is written
    ('GET', r'/api/workspace/dashboards(/.+)?', 'viewer', None),   # which boards a person may open follows the board's scope (dashboards._may_open)
    ('POST', r'/api/workspace/dashboards/data', 'viewer', None),   # a board worked out for whoever opens it, over what they may see
    ('POST', r'/api/workspace/dashboards(/(update|delete|preview))?', 'builder', 'edit_boards'),
    ('POST', r'/api/workspace/dashboards/chat/(start|propose|apply)', 'builder', 'edit_boards'),   # a board made from the chat: start and apply ask no model, propose asks once; nothing is saved here; a person at the page only (board_chat; SIGNED_IN_POSTS)
    ('POST', r'/api/workspace/dashboards/draft', 'builder', 'edit_boards'),   # a board drafted from one sentence: at most 3 model calls, nothing saved; a person at the page only (board_drafter; SIGNED_IN_POSTS)
    ('GET', r'/api/workspace/pages/parts', 'builder', None),   # what a page is composed from: the boards the builder opens, the confirmed actions they may see (app_pages.parts)
    ('GET', r'/api/workspace/pages(/[^/]+)?', 'viewer', None),   # low-code pages: which a person may open follows the page's scope; each part worked out for them, over what they may read (app_pages)
    ('POST', r'/api/workspace/pages(/(update|delete|submit))?', 'builder', by_path('edit_boards', {'/api/workspace/pages/submit': 'edit_actions'})),   # compose a page, and press its button (a pending action record): a person at the page (SIGNED_IN_POSTS)
    ('GET', r'/api/workspace/agent/(definitions|unconfirmed)', 'viewer', None),   # what an outside agent reads, as the token's person (agent_access)
    ('GET', r'/api/workspace/agent/standing', 'viewer', None),   # whether each definition the person may see is confirmed, by whom, on which data; ?id= one, ?format=csv the confirmed ones (agent_access.standing)
    ('GET', r'/api/workspace/agent/schema', 'viewer', None),   # the same confirmed definitions as OWL and SHACL files, schema only; ?file=ontology or shapes for one (owl_export)
    ('GET', r'/api/workspace/agent/derived', 'viewer', None),   # answered 405 with the way to ask: it is a POST now
    ('POST', r'/api/workspace/agent/derived', 'viewer', None),   # a POST so that the key of the object read is not in an address a proxy logs; nothing is written
    ('GET', r'/api/workspace/agent(/skill)?', 'builder', None),   # the page of what an agent can call, and the skill download (?mode=live: pins only, agent_access.live_files)
    ('POST', r'/api/workspace/agent/skill/live', 'viewer', None),   # a live skill's pins checked against the standing, as the person: the definitions while all hold, else a refusal naming what moved (agent_access.live_check)
    ('GET', _RUNS, UNLIMITED, None),   # the early screen reads its runs with no type list, row rule or kept-back value applied
    ('GET', r'/api/ontology/jobs/[^/]+', UNLIMITED, None),
    ('GET', r'/api/ontology/library(/.+)?', 'viewer', None),   # reference ontologies, no company data
    ('POST', r'/api/ontology/ask', UNLIMITED, 'ask'),
    ('POST', r'/api/workspace/ask', 'viewer', 'ask'),   # {profile?, test?}: through an agent profile, its scope cut to the asker's (agent_profiles.for_asking); {thread}: in a shared thread (ask_threads)
    ('POST', r'/api/workspace/ask/threads/delete', 'viewer', 'ask'),   # by the person who started the thread, or an admin; a read token may not (ask_threads.delete)
    ('GET', r'/api/workspace/profiles(/[^/]+)?', 'viewer', None),   # agent profiles: every one for a builder, a confirmed one for a viewer; what each covers cut to what the reader may see (agent_profiles)
    ('POST', r'/api/workspace/profiles(/(update|confirm))?', 'builder', by_path('edit_profiles', {'/api/workspace/profiles/confirm': 'confirm'})),   # put forward and edited by a person at the page (SIGNED_IN_POSTS), confirmed by another (PERSON_ONLY_POSTS)
    ('GET', r'/api/workspace/functions(/.+)?', 'viewer', None),   # published functions: the published ones a person may read every input of; for a builder also drafts and code; runs/<n>: one's own run record (published_functions)
    ('POST', r'/api/workspace/functions(/(update|confirm|debug))?', 'builder', by_path('edit_functions', {'/api/workspace/functions/confirm': 'confirm'})),   # written, edited and tried by a builder at the page (SIGNED_IN_POSTS), published by another (PERSON_ONLY_POSTS)
    ('GET', r'/api/workspace/skills(/.+)?', 'viewer', None),   # the skill library: a builder every space skill and their own personal ones, anyone else the confirmed space skills their use list lets them use and their own; runs/<n>: one's own run record (skill_library)
    ('POST', r'/api/workspace/skills(/(update|confirm))?', 'builder', by_path('edit_profiles', {'/api/workspace/skills/confirm': 'confirm'})),   # a skill, space or personal, put forward and edited by a builder at the page (SIGNED_IN_POSTS), a space skill confirmed by another (PERSON_ONLY_POSTS)
    ('POST', r'/api/workspace/skills/run', 'viewer', 'ask'),   # a skill's script asked to run under its policy (off, ask, allowed) or an approved request run: a person only (SIGNED_IN_POSTS: a token is refused), as that person reads
    ('POST', r'/api/workspace/skills/decide', 'builder', 'confirm'),   # a waiting script run of a space skill approved or rejected by a builder who did not ask for it: a person only (SIGNED_IN_POSTS: a token is refused)
    ('GET', r'/api/workspace/memory(/[0-9]+)?', 'viewer', None),   # memory items (memory_items): the items this reader may read, with their own switch, and one with its change log; a token has none
    ('POST', r'/api/workspace/memory/propose', 'viewer', 'ask'),   # candidates written by the model from the person's own thread (one ask of the hourly allowance): a person only (SIGNED_IN_POSTS)
    ('POST', r'/api/workspace/memory/edit', 'viewer', 'ask'),   # an item edited by its proposer while it waits, or by a builder: it goes back to a candidate (SIGNED_IN_POSTS)
    ('POST', r'/api/workspace/memory/switch', 'viewer', None),   # one's own switch: nothing of the team's is written
    ('POST', r'/api/workspace/memory/decide', 'builder', 'confirm'),   # confirmed against a document version, rejected, replaced or kept by a builder who did not write it (SIGNED_IN_POSTS)
    ('GET', r'/api/workspace/shared(/[^/]+)?', 'viewer', None),   # value types and shared properties: every one for a builder, a confirmed one a column they may see uses for a viewer; types kept from the reader not named (shared_definitions)
    ('POST', r'/api/workspace/shared(/(update|confirm|delete|reach))?', 'builder', by_path('edit_types', {'/api/workspace/shared/confirm': 'confirm'})),   # put forward, edited and deleted by a person at the page (SIGNED_IN_POSTS), confirmed by another (PERSON_ONLY_POSTS); reach writes nothing
    ('GET', r'/api/workspace/measures(/[^/]+)?', 'viewer', None),   # confirmed measures: every one for a builder, a confirmed one for a viewer, none that reads a column kept from the reader; the whole-data value only to one no rule limits (measures)
    ('POST', r'/api/workspace/measures(/(update|confirm|delete))?', 'builder', by_path('edit_types', {'/api/workspace/measures/confirm': 'confirm'})),   # put forward, edited and deleted by a person at the page (SIGNED_IN_POSTS), confirmed by another (PERSON_ONLY_POSTS)
    ('POST', r'/api/workspace/functions/(call|rerun)', 'viewer', 'ask'),   # a published function run over what the caller may read, kept as a run record; a token only through a profile that grants it
    ('GET', r'/api/workspace/mcp-servers(/[^/]+)?', 'builder', None),   # outside MCP servers and their tools, for a builder to pick from; the connection details for an admin only (outside_mcp)
    ('POST', r'/api/workspace/mcp-servers(/(update|delete|test))?', 'admin', 'admin'),   # register, change, delete and test one: an admin at the page (SIGNED_IN_POSTS); test reaches the outside server
    ('GET', r'/api/workspace/audit(/export)?', 'viewer', None),   # the workspace log: every line to an admin, a builder the elements they may open and their own, a viewer their own, a token its own; the export is the same lines as CSV (audit_log)
    ('GET', r'/api/workspace/audit/verify', 'admin', None),   # the chain check over every line of the log (audit_log.verify)
    ('GET', r'/api/workspace/model/calls', 'admin', None),   # the record of model calls as CSV or JSON, for an admin at the page (a token is refused by the handler: TOKEN_REFUSED_GETS); model_export
    ('POST', r'/api/workspace/model/limits', 'admin', 'admin'),   # an admin sets the month's cap on model tokens, the share of it one person may use and the off switch (a token is refused: SIGNED_IN_POSTS); model_limits
    ('POST', r'/api/workspace/model/choose', 'admin', 'admin'),   # an admin chooses the active model of a place from the configured list (a token is refused: SIGNED_IN_POSTS); no credential is touched (model_choice)
    ('GET', r'/api/workspace/model', 'admin', None),   # the Model page: the model each place uses, the service state, the limits, the recent calls; an admin at the page (a token is refused by the handler), never a key (model_page)
    ('GET', r'/api/workspace/outside-calls', 'viewer', None),   # the log of outside tool calls: every line for a builder at the page (inputs of others' only to one no rule limits), a token's own, a viewer's own (outside_mcp)
    ('POST', r'/api/workspace/profiles/skills(/delete)?', 'builder', 'edit_profiles'),   # a SKILL.md folder imported onto a profile, replaced or deleted: an edit of it, by a person at the page (skill_import; SIGNED_IN_POSTS)
    ('GET', r'/api/workspace/profile-links', 'viewer', None),   # agent links: the ones that name the reader; for a builder every link, its readers and uses, never a secret (profile_links)
    ('POST', r'/api/workspace/profile-links(/revoke)?', 'builder', 'edit_profiles'),   # publish a confirmed profile to named people or extend a link (its publisher or an admin), revoke one: a person at the page (SIGNED_IN_POSTS)
    ('GET', r'/api/workspace/documents(/[^/]+)?', 'viewer', None),   # the documents a person may read: a viewer only confirmed ones not kept for builders (document_answers.may_read)
    ('GET', r'/api/workspace/documents/[^/]+/figures/[^/]+', 'viewer', None),   # a Word document's figure, read only with its document: any other is the same 404 (document_answers.figure)
    ('POST', r'/api/workspace/documents/(upload|confirm|send-back|remove)', 'builder', by_path('edit_rules', {'/api/workspace/documents/confirm': 'confirm'})),   # send back or remove one that turned out wrong (with a reason, logged)   # a document is put forward by one builder and confirmed by another (document_answers)
    ('GET', r'/api/workspace/rule-items/vocabularies', 'builder', None),   # the confirmed vocabulary types the rule drafter may use, the draft form's pick list (rule_drafter.vocabularies)
    ('GET', r'/api/workspace/rule-items(/[^/]+)?', 'viewer', None),   # rule items a person may see: a viewer only confirmed ones citing a document they may read (rule_items.visible); each with its level (rule_levels)
    ('POST', r'/api/workspace/rule-items(/(confirm|choose))?', 'builder', by_path('edit_rules', {'/api/workspace/rule-items/confirm': 'confirm'})),   # put forward by one builder, confirmed by another; choose: one of its written readings, in the picker's name (rule_items)
    ('POST', r'/api/workspace/rule-items/draft', 'builder', 'edit_rules'),   # the rule drafter: at most 3 model calls, the drafts put forward in the presser's name (rule_drafter; PERSON_ONLY_POSTS)
    ('GET', r'/api/workspace/change-walk(/history)?', 'viewer', None),   # a document's new version, clause by clause, and its recorded changes: for whoever may read the document, with only the rule items they may see (change_walk)
    ('POST', r'/api/workspace/change-walk', 'builder', 'edit_rules'),   # the walk a new version would make, worked out on a copy of the workspace: nothing is written (change_walk.preview)
    ('GET', r'/api/workspace/case-check', 'builder', None),   # the last case check: verdicts on a case set made elsewhere; refused to a builder a rule limits, and a run resting on a rule item the reader cannot see is not shown (case_check)
    ('GET', r'/api/workspace/case-check/change-reach', 'builder', None),   # which cases of a set a document's new version affects, and why: as the case check, for a builder no rule limits; nothing is written (case_reach)
    ('POST', r'/api/workspace/case-check/run', 'builder', 'edit_rules'),   # run a case check and keep it: no model call (case_check.run)
    ('GET', r'/api/workspace/case-sets', 'builder', None),   # the last case set the model drafted: as the case check, for a builder no rule limits (case_drafter)
    ('POST', r'/api/workspace/case-sets/draft', 'builder', 'edit_rules'),   # the case drafter: at most 3 model calls, the set kept in the presser's name and checked at once (case_drafter; PERSON_ONLY_POSTS)
    ('GET', r'/api/workspace/case-sets/(history|choices|export)', 'builder', None),   # past sets (counts only), what a draft may pick, a set in a lab's template (.xlsx, nothing written): as the case check (case_drafter, case_template)
    ('GET', r'/api/workspace/case-templates', 'builder', None),   # the lab templates and their column mappings: as the case check (case_template)
    ('POST', r'/api/workspace/case-templates(/(update|confirm))?', 'builder', by_path('edit_rules', {'/api/workspace/case-templates/confirm': 'confirm'})),   # a demo .xlsx read and its mapping put forward, edited, confirmed by another person (case_template; PERSON_ONLY_POSTS)
    ('GET', r'/api/workspace/questions-queue', 'viewer', None),   # the judgement calls to rule on: only on documents the reader may read and rule items they may see; case check questions only to a builder no rule limits (question_queue)
    ('POST', r'/api/workspace/questions-queue/rule', 'builder', 'confirm'),   # a ruling (who, when, option, reason), or an owner named; a two-reading question through choose (question_queue.rule)
    ('GET', r'/api/workspace/assistant/turns(/[0-9]+)?', 'builder', None),   # a builder's own assistant turns (assistant_history): nobody else's
    ('POST', r'/api/workspace/assistant/turns(/[0-9]+/(outcome|delete))?', 'builder', None),
    ('POST', r'/api/workspace/query(/text)?', 'viewer', None),   # OntoPoc Query: run a text, or read a structured query back as text, within what the person may see (no model)
    # change data, start model work, write definitions
    ('POST', _UPLOAD_AND_DELETE, 'builder', 'manage_sources'),   # and, on the dataset, the edit list of every type it backs (rights.may_write_dataset)
    ('POST', r'/api/workspace/datasets/stage/discard', 'builder', 'manage_sources'),   # the asker's own staged files, removed when the page lets an upload go
    ('POST', r'/api/workspace/datasets/stage', 'builder', 'manage_sources'),   # a table file kept on disk for the person who sent it, until their upload names it (workspace_datasets.stage_file)
    ('POST', r'/api/workspace/datasets/own', 'builder', 'manage_sources'),   # the uploader of a version asks to own the model-written words of columns they changed (workspace_datasets.own_words)
    ('POST', r'/api/workspace/datasets/own/confirm', 'builder', 'confirm'),   # another builder or an admin confirms it, never the one who asked (confirm_own)
    ('POST', r'/api/workspace/types(/(update|meanings|meanings-draft|confirm|key-check|suggest|privacy|views(/(update|confirm))?|derived(/(update|confirm|trial|shape|expression))?|conflict-note(/confirm)?))?', 'builder', by_path('edit_types', {'/api/workspace/types/confirm': 'confirm', '/api/workspace/types/views/confirm': 'confirm', '/api/workspace/types/derived/confirm': 'confirm', '/api/workspace/types/conflict-note/confirm': 'confirm'})),
    ('POST', r'/api/workspace/types/derived/ai(/(update|draw|label|review|recompute))?', 'builder', 'edit_types'),   # an AI-generated derived property: defined, its sample labelled and reviewed, its values computed by a person signed in (SIGNED_IN_POSTS); confirmed through derived/confirm (ai_properties)
    ('POST', r'/api/workspace/types/dbt-import', 'builder', 'edit_types'),   # a dbt manifest read into proposals: previewed on a copy, applied through the type and relation forms' own functions (dbt_import)
    ('POST', r'/api/workspace/relations(/(update|confirm|preview))?', 'builder', by_path('edit_types', {'/api/workspace/relations/confirm': 'confirm'})),
    ('POST', r'/api/workspace/queue/(confirm|confirm-group|send-back)', 'builder', 'confirm'),
    ('POST', r'/api/workspace/actions(/(update|confirm|submit|decide|withdraw|undo|notify))?', 'builder', by_path('edit_actions', {'/api/workspace/actions/confirm': 'confirm', '/api/workspace/actions/decide': 'decide_actions'})),   # a person may not approve their own submission (object_actions.decide)
    ('POST', r'/api/workspace/actions/notify/(preview|test|resend)', 'builder', 'edit_actions'),   # a notice's text filled for one object, test-sent to oneself, an e-mail of its log sent again: a person signed in only (SIGNED_IN_POSTS)
    ('POST', r'/api/workspace/actions/batch(/(decide|withdraw|undo))?', 'builder', by_path('edit_actions', {'/api/workspace/actions/batch/decide': 'decide_actions'})),   # one action over an object set: submitted, decided by another person, withdrawn, undone as a whole (action_batches)
    ('GET', r'/api/workspace/notices', 'viewer', None),   # each person's own notices
    ('GET', r'/api/workspace/watches(/[0-9]+)?', 'viewer', None),   # the watches a person may read (watches.readable): what they watch, and their own last number
    ('POST', r'/api/workspace/watches(/(update|delete|run))?', 'builder', 'manage_watches'),   # a builder defines a watch and names who hears; run: recompute now (a watcher never acts)
    ('POST', r'/api/workspace/watches/subscribe', 'viewer', 'subscribe'),   # anyone may subscribe to a watch they may read
    ('GET', r'/api/workspace/ask-schedules(/[0-9]+)?', 'viewer', None),   # the scheduled questions and boards a person may read, with the counts of all, running and paused; the run history is theirs (or every push, for who may edit it)
    ('POST', r'/api/workspace/ask-schedules(/(update|delete|pause|resume))?', 'viewer', 'ask'),   # made and changed by a person who may edit the question or board (checked on the row: ask_schedules); a token never
    ('POST', r'/api/workspace/ask-schedules/subscribe', 'viewer', 'subscribe'),   # yourself if you may read it, someone else if you may edit it
    ('GET', r'/api/workspace/report-templates(/[0-9]+)?', 'viewer', None),   # the templates a person may open (report_templates): the owner and admins every one of theirs, others the published ones' headings
    ('POST', r'/api/workspace/report-templates(/(update|delete))?', 'builder', 'edit_boards'),   # made and changed by a person at the page, the owner or an admin on the row (report_templates); a token never
    ('POST', r'/api/workspace/report-templates/run', 'viewer', 'ask'),   # filled in under the reader's own access; a section may ask the model, so a person at the page only (SIGNED_IN_POSTS)
    ('POST', r'/api/workspace/notices/read', 'viewer', None),
    ('POST', r'/api/workspace/pipelines(/(update|confirm|preview|summary|columns|review|run|format-guess|expression/(check|trial)|llm/(state|trial|label|review|clear-cache)|ai/(parse|draft|explain)))?', 'builder', by_path('edit_pipelines', {'/api/workspace/pipelines/confirm': 'confirm'})),   # confirming needs a second person who did not edit it (workspace_pipelines.confirm_pipeline)
    ('POST', r'/api/workspace/sources/(pull|refresh)', 'builder', 'manage_sources'),   # reading a table into a dataset is a builder's, like an upload (and the dataset's types' edit lists: rights.may_write_dataset)
    ('POST', r'/api/workspace/sources(/(update|delete|test))?', 'admin', 'admin'),   # a new outbound connection, and the password for it: the admin's
    ('POST', r'/api/workspace/schedules(/(update|delete))?', 'builder', 'manage_sources'),   # a schedule repeats what a builder may already do by hand: the datasets it writes, checked when it is made and on each run (rights.may_write_dataset)
    ('POST', r'/api/workspace/row-rules', 'admin', 'admin'),   # who sees which rows of a type: the admin's, with the permissions page
    ('POST', r'/api/workspace/column-access', 'admin', 'admin'),   # who sees a column of a type: the admin's, with the permissions page
    ('POST', r'/api/ontology/library/import', 'builder', 'edit_types'),
    ('POST', r'/api/ontology/(build|jobs|preview|compare|variants|requery)', UNLIMITED, 'edit_types'),
    ('POST', r'/api/ontology/reference/(preview|confirm)', UNLIMITED, by_path('edit_types', {'/api/ontology/reference/confirm': 'confirm'})),
    ('POST', r'/api/ontology/(confirm|acceptance|card|derived|bulk-approve|repeat-rules|views|rules|form|pipelines/run)', UNLIMITED, by_path('edit_types', {'/api/ontology/confirm': 'confirm', '/api/ontology/bulk-approve': 'confirm'})),
    ('POST', r'/api/ontology/(form|code-meanings)/draft', UNLIMITED, 'edit_types'),
    ('POST', r'/api/ontology/code-meanings(/(dismiss|withdraw))?', UNLIMITED, 'edit_types'),
    ('POST', r'/api/ontology/review/confirm', UNLIMITED, 'confirm'),
    # people and settings
    ('GET', r'/api/users', 'admin', None),
    ('GET', r'/api/users/roles', 'admin', None),   # custom roles (rights): each with its base role, its capabilities and how many people hold it; the capabilities each base may give
    ('POST', r'/api/users/roles(/(update|delete))?', 'admin', 'admin'),   # made, changed and deleted by an admin at the page (SIGNED_IN_POSTS); assigned with /api/users/update {custom_role}
    ('POST', r'/api/users(/(update|disable|reset-password))?', 'admin', 'admin'),
    ('GET', r'/api/users/tokens', 'admin', None),   # tokens that act as a named person, for outside agents: made, listed and revoked by an admin
    ('POST', r'/api/users/tokens(/revoke)?', 'admin', 'admin'),
    ('GET', r'/api/settings', 'admin', None),
    ('POST', r'/api/settings', 'admin', 'admin'),
    ('GET', r'/api/workspace/permissions', 'admin', None),   # who sees which type: only an admin reads or changes it
    ('POST', r'/api/workspace/permissions', 'admin', 'admin'),
    ('GET', r'/api/workspace/editors', 'builder', None),   # ?kind=&id=: who may edit an asset (its owner, the people and roles on its list, admins) and whether the reader may, for an asset they may open (rights)
    ('POST', r'/api/workspace/editors', 'builder', None),   # set an asset's edit list or, for an admin, hand it to another owner: the owner and admins, at the page (SIGNED_IN_POSTS); a profile's as an edit another confirms
    ('POST', r'/api/workspace/impact', 'builder', None),   # what confirming a change would do to the boards this person may open, worked out on a copy (change_preview); {touches}: what reads a lineage node, as drawn for them
    ('GET', r'/api/workspace/receipt', 'builder', None),   # what the workspace stands on, from the records (workspace_receipt.summary)
    ('POST', r'/api/workspace/receipt', 'builder', None),   # what a confirmation changed: worked out on a copy, so not a GET a read-only token could make (workspace_receipt)
    ('POST', r'/api/workspace/checked', 'builder', 'confirm'),   # record the number the team trusts for a board card or one's own saved answer (checked_numbers); a viewer reads only the mark on a board
    ('GET', r'/api/workspace/checked/question/[0-9]+', 'builder', None),   # the check of one's own saved answer, worked out again: nobody else's question
    ('GET', r'/api/workspace/needed', 'builder', None),   # the team's questions we need, with their expectations and the last run's results; refused to a builder a rule limits (needed_questions)
    ('POST', r'/api/workspace/needed(/(update|delete|confirm|run))?', 'builder', by_path('edit_rules', {'/api/workspace/needed/confirm': 'confirm', '/api/workspace/needed/run': 'ask'})),   # write, confirm and run them: a person signed in only (SIGNED_IN_POSTS, PERSON_ONLY_POSTS)
    # /api/v1 (api_v1): a versioned door for a team's own code, passing through to the explorer, published functions and agent requests; nothing of its own
    ('GET', r'/api/v1/ontology', 'viewer', None),   # the definitions this reader may see, their versions, the published functions; for a builder also what is not confirmed and the actions
    ('GET', r'/api/v1/types/[^/]+', 'viewer', None),   # one type as the explorer offers it (explore_meta)
    ('POST', r'/api/v1/objects/load', 'viewer', None),   # a page of an object set (explorer.page_after): a read sent as a POST
    ('POST', r'/api/v1/objects/aggregate', 'viewer', None),   # an aggregate of an object set (explore_chart): a read sent as a POST
    ('POST', r'/api/v1/functions/call', 'viewer', 'ask'),   # as /api/workspace/functions/call: a published function over what the caller may read, kept as a run record
    ('GET', r'/api/v1/functions/runs/[0-9]+', 'viewer', None),   # one's own run record (published_functions.record)
    ('POST', r'/api/v1/actions/request', 'viewer', 'edit_actions'),   # as /api/workspace/agent-requests: a pending record a person approves; a viewer's token is refused there, with its code (BELOW_RANK)
    ('GET', r'/api/v1/actions/requests(/[^/]+)?', 'viewer', None),   # the agent requests this reader may read, or one
    ('GET', r'/api/v1/openapi\.json', 'viewer', None),   # the OpenAPI document of v1 (docs/api/openapi-v1.json)
]
ROUTES: list[tuple[str, str, str]] = [(method, pattern, role) for method, pattern, role, _ in TABLE]   # the table without its capability column, as it always read
_COMPILED = [(method, re.compile(pattern), role, cap) for method, pattern, role, cap in TABLE]

# Routes a lower role reaches though their capability is not in its bundle: the handler refuses that role with its own reason (and keeps the call), as before.
# The capability is a higher rank's (rights.BUILTIN): the gate refuses only what a custom role withdrew from it.
BELOW_RANK = {r'/api/workspace/agent-requests': 'builder', r'/api/v1/actions/request': 'builder'}

# The POSTs that name no capability, and why: a custom role cannot withdraw them (it narrows what a person authors, not what they read or their own session).
NO_CAP = {
    r'/api/auth/login': 'signing in', r'/api/auth/demo': 'signing in as a demo guest', r'/api/auth/setup': 'the first admin, before any account exists',
    r'/api/auth/(logout|password)': "one's own session and password", r'/api/auth/tokens(/revoke)?': "one's own tokens, which never exceed their owner",
    r'/api/workspace/explore/(table|chart)': 'a read sent as a POST', r'/api/workspace/dashboards/data': 'a read sent as a POST',
    r'/api/workspace/agent/derived': 'a read sent as a POST', r'/api/workspace/agent/skill/live': 'a read sent as a POST', r'/api/workspace/query(/text)?': 'a read sent as a POST',
    r'/api/workspace/assistant/turns(/[0-9]+/(outcome|delete))?': "a builder's own assistant turns: nothing of the team's is written",
    r'/api/workspace/notices/read': "one's own notices marked read", r'/api/workspace/memory/switch': "one's own memory switch: nothing of the team's is written",
    r'/api/workspace/impact': 'worked out on a copy that is thrown away', r'/api/workspace/receipt': 'worked out on a copy that is thrown away',
    r'/api/workspace/editors': "decided on the asset: rights.may with the kind's edit capability",
    r'/api/v1/objects/load': 'a read sent as a POST', r'/api/v1/objects/aggregate': 'a read sent as a POST',
}


def route_role(method: str, path: str) -> str | None:
    """The role the table names for this route; None when the table does not list it."""
    for m, pattern, role, _ in _COMPILED:
        if m == method and pattern.fullmatch(path):
            return role
    return None


def route_cap(method: str, path: str) -> str | None:
    """The capability the table names for this request (rights.CAPS), or None: a read, a route in NO_CAP, or one the table does not list (an admin's)."""
    for m, pattern, _, cap in _COMPILED:
        if m == method and pattern.fullmatch(path):
            return cap.of(path) if isinstance(cap, by_path) else cap
    return None


def caps_named(cap) -> set[str]:
    """Every capability a row's capability field names."""
    if cap is None:
        return set()
    return {cap.default, *cap.exact.values()} if isinstance(cap, by_path) else {cap}


# What a token made with scope 'read' may call besides every GET: ask a question and look at data (nothing here changes a definition, a rule, a dataset or an account;
# an answer is kept with the question, as for a person at the page; an OntoPoc Query is not kept and asks no model, so it takes no ask budget).
READ_TOKEN_POSTS = ('/api/workspace/ask', '/api/workspace/query', '/api/workspace/query/text', '/api/workspace/explore/table', '/api/workspace/explore/chart', '/api/workspace/dashboards/data', '/api/workspace/dashboards/preview',
                    '/api/workspace/agent/derived', '/api/workspace/agent/skill/live',
                    '/api/workspace/functions/call', '/api/workspace/functions/rerun',   # a published function: code over what the token's person may read, no model, its run kept as a record
                    '/api/v1/objects/load', '/api/v1/objects/aggregate', '/api/v1/functions/call')   # the same reads through /api/v1 (api_v1)


# What a read token may call though it is refused there: an agent's action request, so the refusal is said with its reason code and kept in the log of agent
# requests like every other call (agent_requests). Not a read: nothing reaches the queue from a read token.
LOGGED_TOKEN_POSTS = ('/api/workspace/agent-requests', '/api/v1/actions/request', '/api/workspace/actions/batch')   # the last: a token's batch (agent_requests.submit_batch)


def read_token_allows(method: str, path: str) -> bool:
    return method == 'GET' or path in READ_TOKEN_POSTS or path in LOGGED_TOKEN_POSTS


# What only a person signed in on the page may do on the team workspace: confirm a definition, approve a submitted change, record a checked number. "A named person confirmed"
# means a person pressed it, not an agent holding their token, so a request that carries a token is refused here whatever the token's scope or its owner's role.
# Proposing, editing and sending back stay open to a token (sending back takes trust away, it grants none); the early screen (/api/ontology/...) is not in the list.
# Take a line out to give that act back to tokens (tests/test_token_no_confirm.py, which finds every route that writes a person's name as the one who vouches, then says so).
PERSON_ONLY_POSTS = (
    '/api/workspace/types/confirm',           # an object type, or one column's code meanings (with `column`)
    '/api/workspace/types/views/confirm',
    '/api/workspace/types/derived/confirm',
    '/api/workspace/relations/confirm',
    '/api/workspace/pipelines/confirm',
    '/api/workspace/actions/confirm',         # an action's definition
    '/api/workspace/actions/decide',          # approve (or reject) a submitted change: one route, decided before the body is read
    '/api/workspace/actions/batch/decide',    # ...and a batch of them, one action over an object set (action_batches)
    '/api/workspace/queue/confirm',           # any of the above from the review queue
    '/api/workspace/queue/confirm-group',     # what one upload moved, confirmed together
    '/api/workspace/checked',                 # "checked by <person>" on a board card or a saved answer: the mark carries a person's name
    '/api/workspace/needed/confirm',          # what a question on the list of questions we need should give, confirmed by a person
    '/api/workspace/documents/confirm',       # a document that answers questions, confirmed by a person
    '/api/workspace/documents/remove',        # a document removed, with a reason: its passages cannot come back (sending one back takes trust away and stays open to a token)
    '/api/workspace/types/conflict-note/confirm',   # "known: asked <who>" on two rules that disagree, confirmed by a second person
    '/api/workspace/rule-items/confirm',      # a rule item, confirmed by a person
    '/api/workspace/questions-queue/rule',    # a ruling on a question to rule on: a person's judgement, with their name and reason (the Leader's ruling, D30)
    '/api/workspace/rule-items/draft',        # drafting rule items with the model: they are put forward in the name of the person who pressed the button (rule_drafter)
    '/api/workspace/profiles/confirm',        # an agent profile, confirmed by a person (agent_profiles)
    '/api/workspace/case-sets/draft',         # drafting cases with the model: the set is kept in the name of the person who pressed the button (case_drafter)
    '/api/workspace/case-templates/confirm',  # a lab template's column mapping, a convention, confirmed by a person (case_template)
    '/api/workspace/skills/confirm',          # a space skill confirmed by a person who did not write or change it (skill_library)
    '/api/workspace/functions/confirm',       # a function published: confirmed by a person who did not write or change it (published_functions, D19)
    '/api/workspace/shared/confirm',          # a value type or a shared property, confirmed by a person who did not write or change it (shared_definitions, D19)
    '/api/workspace/measures/confirm',        # a measure, confirmed by a person who did not write or change it, with its whole-data value then (measures, D19)
    '/api/workspace/datasets/own',            # asking to own model-written words of columns one changed (own_words, D-1)
    '/api/workspace/datasets/own/confirm',    # ...and another person confirming it: the mark comes off in both their names (confirm_own)
)

# Write-back (writeback.py) is a person's at the page too, whatever the token's scope: setting it up, showing and test-sending it, and resending send a team's rows
# to an outside system with a sealed secret. Reading the settings and the sends stays open; an action a token submits still waits for a person's approval.
WRITEBACK_POSTS = ('/api/workspace/writeback', '/api/workspace/writeback/preview', '/api/workspace/writeback/test', '/api/workspace/writeback/resend')

# What a token may not do either, though no one vouches by it: write a question we need with what it should give (it is proposed by a named person, like the
# confirmation it waits for), and start a run of the list (one action that makes many model calls on its own budget line, started by a person at the page);
# write or edit an agent profile (its instructions go into the question writer's prompt for everyone who asks through it).
# Drafting a board from a sentence is the same kind of act: it spends model calls, and its draft is read and applied by the person who asked (board_drafter).
# A token of scope all may still save a board it wrote itself (POST /api/workspace/dashboards), as before.
# Setting up, testing, deleting and pulling a data source (a database or a REST API) are a person's at the page too: each opens an outbound connection with a sealed
# password or token, and a pull writes a new dataset version that sends confirmed definitions back (tests/test_source_rest.py). Reading the sources stays open.
# A source's schedule (a pull later) is refused to a token in workspace_schedules (NeedsPerson), on the row the request loads.
SOURCE_POSTS = ('/api/workspace/sources', '/api/workspace/sources/update', '/api/workspace/sources/delete', '/api/workspace/sources/test', '/api/workspace/sources/pull',
                '/api/workspace/sources/refresh')
# Registering, changing, deleting and testing an outside MCP server (outside_mcp) are an admin's at the page: each opens an outbound connection with a sealed secret,
# and its tool list is what an agent profile may call. Reading the servers and the calls stays open.
MCP_SERVER_POSTS = ('/api/workspace/mcp-servers', '/api/workspace/mcp-servers/update', '/api/workspace/mcp-servers/delete', '/api/workspace/mcp-servers/test')
# What decides who sees which type, row or column, or whether a column's values go to the model: the admin's permissions page and a builder's privacy mark. They
# are admin-role (or, for the mark, a builder's) acts that a token must not do: an admin's all-scope token could widen every limit on the team (security review
# 2026-12, finding 1). The audit line would name the token, but the change would already be made.
ACCESS_POSTS = ('/api/workspace/permissions', '/api/workspace/row-rules', '/api/workspace/column-access', '/api/workspace/types/privacy')
SIGNED_IN_POSTS = ('/api/workspace/needed', '/api/workspace/needed/update', '/api/workspace/needed/delete', '/api/workspace/needed/run',
                   # an AI-generated derived property: what it asks the model, the sample a person labels and the count against it, and the calls that work out its values
                   '/api/workspace/types/derived/ai', '/api/workspace/types/derived/ai/update', '/api/workspace/types/derived/ai/draw', '/api/workspace/types/derived/ai/label',
                   '/api/workspace/types/derived/ai/review', '/api/workspace/types/derived/ai/recompute',
                   # who hears of a change, how (in-app or e-mail) and when, and the watches that tell named people of a number: set by a person at the page (notices, watches)
                   '/api/workspace/actions/notify', '/api/workspace/actions/notify/preview', '/api/workspace/actions/notify/test', '/api/workspace/actions/notify/resend', '/api/workspace/watches', '/api/workspace/watches/update', '/api/workspace/watches/delete', '/api/workspace/watches/run',
                   '/api/workspace/watches/subscribe', '/api/workspace/dashboards/draft',
                   # a question or board worked out on a clock and pushed to its subscribers: made, changed, paused and subscribed by a person at the page (ask_schedules)
                   '/api/workspace/ask-schedules', '/api/workspace/ask-schedules/update', '/api/workspace/ask-schedules/delete', '/api/workspace/ask-schedules/pause',
                   '/api/workspace/ask-schedules/resume', '/api/workspace/ask-schedules/subscribe',
                   # a report template (report_templates): made, changed and deleted by a person at the page; filling one in can ask the model, which spends the person's own allowance
                   '/api/workspace/report-templates', '/api/workspace/report-templates/update', '/api/workspace/report-templates/delete', '/api/workspace/report-templates/run',
                   '/api/workspace/dashboards/chat/start', '/api/workspace/dashboards/chat/propose', '/api/workspace/dashboards/chat/apply',
                   '/api/workspace/profiles', '/api/workspace/profiles/update',   # an agent profile's instructions and scope are written by a named person at the page (agent_profiles)
                   '/api/workspace/skills/run', '/api/workspace/skills/decide',   # a script run asked or approved: by a named person, who reads what they may (skill_library)
                   '/api/workspace/skills', '/api/workspace/skills/update',   # a library skill's text and script are written by a named person at the page (skill_library)
                   '/api/workspace/memory/propose', '/api/workspace/memory/edit', '/api/workspace/memory/switch', '/api/workspace/memory/decide',   # memory items proposed from a person's own thread, edited, decided by a builder who did not write them, and switched (memory_items)
                   '/api/workspace/profiles/skills', '/api/workspace/profiles/skills/delete',   # and the outside text of a skill imported onto it (skill_import)
                   '/api/workspace/profile-links', '/api/workspace/profile-links/revoke',   # who may ask through an agent, until when: a named person at the page (profile_links)
                   # a low-code page is composed by a person at the page, and its button pressed by one: the submit it makes waits for another person's approval (app_pages)
                   '/api/workspace/pages', '/api/workspace/pages/update', '/api/workspace/pages/delete', '/api/workspace/pages/submit',
                   # a function's code is written, edited and tried by a builder at the page: an agent never writes or runs code of its own (published_functions)
                   '/api/workspace/functions', '/api/workspace/functions/update', '/api/workspace/functions/debug',
                   # who may author what: custom roles, and an asset's edit list or its owner, are set by a person at the page (rights)
                   '/api/users/roles', '/api/users/roles/update', '/api/users/roles/delete', '/api/workspace/editors',
                   # a value type or a shared property is written, edited and deleted by a builder at the page: no token writes one (shared_definitions, D17)
                   '/api/workspace/shared', '/api/workspace/shared/update', '/api/workspace/shared/delete',
                   # a measure is written, edited and deleted by a builder at the page: no token writes one (measures, D17)
                   '/api/workspace/measures', '/api/workspace/measures/update', '/api/workspace/measures/delete') + SOURCE_POSTS + MCP_SERVER_POSTS + ('/api/workspace/model/choose', '/api/workspace/model/limits') + ACCESS_POSTS


# The only admin-role POSTs a request that carries a token may call. Empty: every admin POST of the table sets who sees what (row rules, column access, type
# lists), or an account, a role, a credential, a source, a model or an MCP server, and none of that is an agent's to do with an admin's token (security review
# 2026-12, finding 1). A new admin route is refused to tokens until someone lists it here on purpose, with the reason beside it, and in
# tests/test_token_no_access_change.py.
TOKEN_ADMIN_POSTS: tuple[str, ...] = ()


# Reads only a person at the page may make: a request that carries a token is refused by the handler, even an admin's (the Model page and the record of model calls).
TOKEN_REFUSED_GETS = ('/api/workspace/model', '/api/workspace/model/calls')


def token_allows(method: str, path: str) -> bool:
    """Whether a request that carries a token (of any scope) may call this route at all: everything but the acts in PERSON_ONLY_POSTS, SIGNED_IN_POSTS and
    WRITEBACK_POSTS, and every admin-role POST the table lists unless it is in TOKEN_ADMIN_POSTS (an allow-list: a new admin route is closed to tokens by default)."""
    if method != 'POST':
        return True
    if path in PERSON_ONLY_POSTS or path in SIGNED_IN_POSTS or path in WRITEBACK_POSTS:
        return False
    return not (route_role(method, path) == 'admin' and path not in TOKEN_ADMIN_POSTS)


def required_role(method: str, path: str) -> str:
    """Role (or PUBLIC / SESSION) needed for a request; a route not in the table needs an admin."""
    return route_role(method, path) or 'admin'


def allows(role: str, needed: str) -> bool:
    """The role part only: UNLIMITED needs a builder here, and the gate also asks limited_anywhere."""
    return needed in (PUBLIC, SESSION) or RANK[role] >= RANK['builder' if needed == UNLIMITED else needed]
