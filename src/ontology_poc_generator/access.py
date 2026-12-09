"""Which role a route needs. One table, default deny: a route that is not in it needs an admin, and tests/test_access.py fails when the
server has a route the table does not list. Row and field rules (a later round) hang off the same lookup."""
from __future__ import annotations

import re

from ontology_poc_generator.accounts import RANK

PUBLIC = 'public'    # no sign-in needed
SESSION = 'session'  # any signed-in person, whatever the role
UNLIMITED = 'unlimited'   # a builder or an admin whom no type list and no row rule limits (auth_http.limited_anywhere): the early screen's runs hold whole tables

_RUNS = r'/api/ontology/runs(/.+)?'
_UPLOAD_AND_DELETE = r'/api/workspace/datasets/(upload(/preview)?|delete)'

ROUTES: list[tuple[str, str, str]] = [
    ('GET', r'/api/ontology/health', PUBLIC),   # the service answers {ok} to a stranger and the code fingerprint only to a signed-in person
    ('POST', r'/api/auth/login', PUBLIC),
    ('POST', r'/api/auth/demo', PUBLIC),   # demo mode only: a guest viewer account for a visitor
    # the first admin, made from the page before any account exists: unauthenticated by design, guarded by the one-time setup code the service writes to its log and
    # to first-admin-code in the data folder (never served), counted like sign-in tries, Origin-checked like every POST; once any account exists it answers 404 (auth_http)
    ('POST', r'/api/auth/setup', PUBLIC),
    ('GET', r'/api/auth/me', SESSION),
    ('POST', r'/api/auth/(logout|password)', SESSION),
    ('GET', r'/api/auth/tokens', SESSION),
    ('GET', r'/api/workspace/readiness', SESSION),   # what this server is set up for: per capability a boolean and a reason code; the setting's name to an admin only (readiness)
    ('POST', r'/api/auth/tokens(/revoke)?', SESSION),
    # read
    # downloads with provenance (downloads, V3): a type's rows as .xlsx, a kept answer's table as CSV or .xlsx; GETs that write nothing (one read, rolled back),
    # holding only the rows and columns the reader (or the person a token acts as) may read, with a provenance sheet naming them; past MAX_ROWS refused (413)
    ('GET', r'/api/workspace/types/[^/]+/download', 'viewer'),
    ('GET', r'/api/workspace/ask/[0-9]+/download', 'viewer'),
    ('GET', r'/api/workspace/(datasets|types|relations)(/.+)?', 'viewer'),   # what a person sees of types and relations is filtered by who they are (type_access); a dataset's rows (?format=csv or xlsx) are refused to a viewer and to whom it is hidden (dataset_hidden)
    ('GET', r'/api/workspace/graph/(relations|lineage)', 'viewer'),   # the drawings leave out what this person may not see, like the pages they are made of (ontology_graph)
    ('GET', r'/api/workspace/type-groups', 'viewer'),   # groups on object types, only the types the reader may see; a group grants nothing (type_groups)
    ('POST', r'/api/workspace/type-groups', 'builder'),   # a group set, its types moved in (a line of each moved type's log), renamed (a line of the group's); only types the writer may see (type_groups)
    ('GET', r'/api/workspace/(tasks|relation-form|queue(/group)?)', 'builder'),   # the task list quotes keys and the reasons the model's suggestions were dropped, which carry values
    ('GET', r'/api/workspace/actions(/.+)?', 'builder'),   # actions are for builders: a viewer runs and reads none (object_actions.action_visible)
    ('GET', r'/api/workspace/agent-requests(/[^/]+)?', 'viewer'),   # agents' action requests: every call for a builder or an admin at the page, a token's own calls only, a viewer's own; values kept from the reader left out (agent_requests)
    ('POST', r'/api/workspace/agent-requests', 'viewer'),   # an agent's action request (agent_requests.submit): a pending record for a person to approve; a viewer's token is refused there, with its reason code, and the call kept
    ('GET', r'/api/workspace/writeback', 'builder'),   # ?action=: its write-back settings (a secret header only says it is set) and the sends the reader may read (writeback.detail)
    ('POST', r'/api/workspace/writeback(/(preview|test|resend))?', 'builder'),   # set up, show and test-send, resend: a person signed in only (WRITEBACK_POSTS)
    ('GET', r'/api/workspace/pipelines(/.+)?', 'builder'),   # pipelines are for builders: their steps and previews quote the data (workspace_pipelines.pipeline_visible)
    ('GET', r'/api/workspace/(sources|schedules)(/.+)?', 'builder'),   # a builder picks a source's tables and sets schedules; the connection details are shown to an admin only (workspace_sources.public_source)
    ('GET', r'/api/workspace/ask/+tally/?', 'builder'),   # the team's questions counted by outcome: no question, no asker (workspace_questions.tally)
    ('GET', r'/api/workspace/ask/threads(/[0-9]+)?', 'viewer'),   # the team's shared threads: every member's list (a token its own, a demo guest theirs), each turn as the reader may see it (ask_threads)
    ('GET', r'/api/workspace/ask(/.+)?', 'viewer'),   # a person's own questions and answers, within what they may see (workspace_questions)
    ('GET', r'/api/workspace/explore/.+', 'viewer'),   # the explorer reads through type visibility, viewer visibility and row rules like the objects tab (explorer)
    ('POST', r'/api/workspace/explore/(table|chart)', 'viewer'),   # a POST only because the query is long; nothing is written
    ('GET', r'/api/workspace/dashboards(/.+)?', 'viewer'),   # which boards a person may open follows the board's scope (dashboards._may_open)
    ('POST', r'/api/workspace/dashboards/data', 'viewer'),   # a board worked out for whoever opens it, over what they may see
    ('POST', r'/api/workspace/dashboards(/(update|delete|preview))?', 'builder'),
    ('POST', r'/api/workspace/dashboards/draft', 'builder'),   # a board drafted from one sentence: at most 3 model calls, nothing saved; a person at the page only (board_drafter; SIGNED_IN_POSTS)
    ('GET', r'/api/workspace/pages/parts', 'builder'),   # what a page is composed from: the boards the builder opens, the confirmed actions they may see (app_pages.parts)
    ('GET', r'/api/workspace/pages(/[^/]+)?', 'viewer'),   # low-code pages: which a person may open follows the page's scope; each part worked out for them, over what they may read (app_pages)
    ('POST', r'/api/workspace/pages(/(update|delete|submit))?', 'builder'),   # compose a page, and press its button (a pending action record): a person at the page (SIGNED_IN_POSTS)
    ('GET', r'/api/workspace/agent/(definitions|unconfirmed)', 'viewer'),   # what an outside agent reads, as the token's person (agent_access)
    ('GET', r'/api/workspace/agent/standing', 'viewer'),   # whether each definition the person may see is confirmed, by whom, on which data; ?id= one, ?format=csv the confirmed ones (agent_access.standing)
    ('GET', r'/api/workspace/agent/schema', 'viewer'),   # the same confirmed definitions as OWL and SHACL files, schema only; ?file=ontology or shapes for one (owl_export)
    ('GET', r'/api/workspace/agent/derived', 'viewer'),   # answered 405 with the way to ask: it is a POST now
    ('POST', r'/api/workspace/agent/derived', 'viewer'),   # a POST so that the key of the object read is not in an address a proxy logs; nothing is written
    ('GET', r'/api/workspace/agent(/skill)?', 'builder'),   # the page of what an agent can call, and the skill download (?mode=live: pins only, agent_access.live_files)
    ('POST', r'/api/workspace/agent/skill/live', 'viewer'),   # a live skill's pins checked against the standing, as the person: the definitions while all hold, else a refusal naming what moved (agent_access.live_check)
    ('GET', _RUNS, UNLIMITED),   # the early screen reads its runs with no type list, row rule or kept-back value applied
    ('GET', r'/api/ontology/jobs/[^/]+', UNLIMITED),
    ('GET', r'/api/ontology/library(/.+)?', 'viewer'),   # reference ontologies, no company data
    ('POST', r'/api/ontology/ask', UNLIMITED),
    ('POST', r'/api/workspace/ask', 'viewer'),   # {profile?, test?}: through an agent profile, its scope cut to the asker's (agent_profiles.for_asking); {thread}: in a shared thread (ask_threads)
    ('POST', r'/api/workspace/ask/threads/delete', 'viewer'),   # by the person who started the thread, or an admin; a read token may not (ask_threads.delete)
    ('GET', r'/api/workspace/profiles(/[^/]+)?', 'viewer'),   # agent profiles: every one for a builder, a confirmed one for a viewer; what each covers cut to what the reader may see (agent_profiles)
    ('POST', r'/api/workspace/profiles(/(update|confirm))?', 'builder'),   # put forward and edited by a person at the page (SIGNED_IN_POSTS), confirmed by another (PERSON_ONLY_POSTS)
    ('GET', r'/api/workspace/functions(/.+)?', 'viewer'),   # published functions: the published ones a person may read every input of; for a builder also drafts and code; runs/<n>: one's own run record (published_functions)
    ('POST', r'/api/workspace/functions(/(update|confirm|debug))?', 'builder'),   # written, edited and tried by a builder at the page (SIGNED_IN_POSTS), published by another (PERSON_ONLY_POSTS)
    ('POST', r'/api/workspace/functions/(call|rerun)', 'viewer'),   # a published function run over what the caller may read, kept as a run record; a token only through a profile that grants it
    ('GET', r'/api/workspace/shared(/[^/]+)?', 'viewer'),   # value types and shared properties: every one for a builder, a confirmed one a column they may see uses for a viewer; types kept from the reader not named (shared_definitions)
    ('POST', r'/api/workspace/shared(/(update|confirm|delete|reach))?', 'builder'),   # put forward, edited and deleted by a person at the page (SIGNED_IN_POSTS), confirmed by another (PERSON_ONLY_POSTS); reach writes nothing
    ('GET', r'/api/workspace/mcp-servers(/[^/]+)?', 'builder'),   # outside MCP servers and their tools, for a builder to pick from; the connection details for an admin only (outside_mcp)
    ('POST', r'/api/workspace/mcp-servers(/(update|delete|test))?', 'admin'),   # register, change, delete and test one: an admin at the page (SIGNED_IN_POSTS); test reaches the outside server
    ('GET', r'/api/workspace/outside-calls', 'viewer'),   # the log of outside tool calls: every line for a builder at the page (inputs of others' only to one no rule limits), a token's own, a viewer's own (outside_mcp)
    ('POST', r'/api/workspace/profiles/skills(/delete)?', 'builder'),   # a SKILL.md folder imported onto a profile, replaced or deleted: an edit of it, by a person at the page (skill_import; SIGNED_IN_POSTS)
    ('GET', r'/api/workspace/profile-links', 'viewer'),   # agent links: the ones that name the reader; for a builder every link, its readers and uses, never a secret (profile_links)
    ('POST', r'/api/workspace/profile-links(/revoke)?', 'builder'),   # publish a confirmed profile to named people or extend a link (its publisher or an admin), revoke one: a person at the page (SIGNED_IN_POSTS)
    ('GET', r'/api/workspace/documents(/[^/]+)?', 'viewer'),   # the documents a person may read: a viewer only confirmed ones not kept for builders (document_answers.may_read)
    ('GET', r'/api/workspace/documents/[^/]+/figures/[^/]+', 'viewer'),   # a Word document's figure, read only with its document: any other is the same 404 (document_answers.figure)
    ('POST', r'/api/workspace/documents/(upload|confirm|send-back|remove)', 'builder'),   # send back or remove one that turned out wrong (with a reason, logged)   # a document is put forward by one builder and confirmed by another (document_answers)
    ('GET', r'/api/workspace/rule-items/vocabularies', 'builder'),   # the confirmed vocabulary types the rule drafter may use, the draft form's pick list (rule_drafter.vocabularies)
    ('GET', r'/api/workspace/rule-items(/[^/]+)?', 'viewer'),   # rule items a person may see: a viewer only confirmed ones citing a document they may read (rule_items.visible); each with its level (rule_levels)
    ('POST', r'/api/workspace/rule-items(/(confirm|choose))?', 'builder'),   # put forward by one builder, confirmed by another; choose: one of its written readings, in the picker's name (rule_items)
    ('POST', r'/api/workspace/rule-items/draft', 'builder'),   # the rule drafter: at most 3 model calls, the drafts put forward in the presser's name (rule_drafter; PERSON_ONLY_POSTS)
    ('GET', r'/api/workspace/change-walk(/history)?', 'viewer'),   # a document's new version, clause by clause, and its recorded changes: for whoever may read the document, with only the rule items they may see (change_walk)
    ('POST', r'/api/workspace/change-walk', 'builder'),   # the walk a new version would make, worked out on a copy of the workspace: nothing is written (change_walk.preview)
    ('GET', r'/api/workspace/case-check', 'builder'),   # the last case check: verdicts on a case set made elsewhere; refused to a builder a rule limits, and a run resting on a rule item the reader cannot see is not shown (case_check)
    ('GET', r'/api/workspace/case-check/change-reach', 'builder'),   # which cases of a set a document's new version affects, and why: as the case check, for a builder no rule limits; nothing is written (case_reach)
    ('POST', r'/api/workspace/case-check/run', 'builder'),   # run a case check and keep it: no model call (case_check.run)
    ('GET', r'/api/workspace/case-sets', 'builder'),   # the last case set the model drafted: as the case check, for a builder no rule limits (case_drafter)
    ('POST', r'/api/workspace/case-sets/draft', 'builder'),   # the case drafter: at most 3 model calls, the set kept in the presser's name and checked at once (case_drafter; PERSON_ONLY_POSTS)
    ('GET', r'/api/workspace/case-sets/(history|choices|export)', 'builder'),   # past sets (counts only), what a draft may pick, a set in a lab's template (.xlsx, nothing written): as the case check (case_drafter, case_template)
    ('GET', r'/api/workspace/case-templates', 'builder'),   # the lab templates and their column mappings: as the case check (case_template)
    ('POST', r'/api/workspace/case-templates(/(update|confirm))?', 'builder'),   # a demo .xlsx read and its mapping put forward, edited, confirmed by another person (case_template; PERSON_ONLY_POSTS)
    ('GET', r'/api/workspace/questions-queue', 'viewer'),   # the judgement calls to rule on: only on documents the reader may read and rule items they may see; case check questions only to a builder no rule limits (question_queue)
    ('POST', r'/api/workspace/questions-queue/rule', 'builder'),   # a ruling (who, when, option, reason), or an owner named; a two-reading question through choose (question_queue.rule)
    ('GET', r'/api/workspace/assistant/turns(/[0-9]+)?', 'builder'),   # a builder's own assistant turns (assistant_history): nobody else's
    ('POST', r'/api/workspace/assistant/turns(/[0-9]+/(outcome|delete))?', 'builder'),
    ('POST', r'/api/workspace/query(/text)?', 'viewer'),   # OntoPoc Query: run a text, or read a structured query back as text, within what the person may see (no model)
    # change data, start model work, write definitions
    ('POST', _UPLOAD_AND_DELETE, 'builder'),
    ('POST', r'/api/workspace/datasets/own', 'builder'),   # the uploader of a version asks to own the model-written words of columns they changed (workspace_datasets.own_words)
    ('POST', r'/api/workspace/datasets/own/confirm', 'builder'),   # another builder or an admin confirms it, never the one who asked (confirm_own)
    ('POST', r'/api/workspace/types(/(update|meanings|meanings-draft|confirm|key-check|suggest|privacy|views(/(update|confirm))?|derived(/(update|confirm|trial|shape|expression))?|conflict-note(/confirm)?))?', 'builder'),
    ('POST', r'/api/workspace/types/derived/ai(/(update|draw|label|review|recompute))?', 'builder'),   # an AI-generated derived property: defined, its sample labelled and reviewed, its values computed by a person signed in (SIGNED_IN_POSTS); confirmed through derived/confirm (ai_properties)
    ('POST', r'/api/workspace/types/dbt-import', 'builder'),   # a dbt manifest read into proposals: previewed on a copy, applied through the type and relation forms' own functions (dbt_import)
    ('POST', r'/api/workspace/relations(/(update|confirm|preview))?', 'builder'),
    ('POST', r'/api/workspace/queue/(confirm|confirm-group|send-back)', 'builder'),
    ('POST', r'/api/workspace/actions(/(update|confirm|submit|decide|withdraw|undo|notify))?', 'builder'),   # a person may not approve their own submission (object_actions.decide)
    ('GET', r'/api/workspace/notices', 'viewer'),   # each person's own notices
    ('GET', r'/api/workspace/watches(/[0-9]+)?', 'viewer'),   # the watches a person may read (watches.readable): what they watch, and their own last number
    ('POST', r'/api/workspace/watches(/(update|delete|run))?', 'builder'),   # a builder defines a watch and names who hears; run: recompute now (a watcher never acts)
    ('POST', r'/api/workspace/watches/subscribe', 'viewer'),   # anyone may subscribe to a watch they may read
    ('POST', r'/api/workspace/notices/read', 'viewer'),
    ('POST', r'/api/workspace/pipelines(/(update|confirm|preview|summary|columns|review|run|format-guess|expression/(check|trial)|llm/(state|trial|label|review|clear-cache)|ai/(parse|draft|explain)))?', 'builder'),   # confirming needs a second person who did not edit it (workspace_pipelines.confirm_pipeline)
    ('POST', r'/api/workspace/sources/(pull|refresh)', 'builder'),   # reading a table into a dataset is a builder's, like an upload
    ('POST', r'/api/workspace/sources(/(update|delete|test))?', 'admin'),   # a new outbound connection, and the password for it: the admin's
    ('POST', r'/api/workspace/schedules(/(update|delete))?', 'builder'),   # a schedule repeats what a builder may already do by hand
    ('POST', r'/api/workspace/row-rules', 'admin'),   # who sees which rows of a type: the admin's, with the permissions page
    ('POST', r'/api/workspace/column-access', 'admin'),   # who sees a column of a type: the admin's, with the permissions page
    ('POST', r'/api/ontology/library/import', 'builder'),
    ('POST', r'/api/ontology/(build|jobs|preview|compare|variants|requery)', UNLIMITED),
    ('POST', r'/api/ontology/reference/(preview|confirm)', UNLIMITED),
    ('POST', r'/api/ontology/(confirm|acceptance|card|derived|bulk-approve|repeat-rules|views|rules|form|pipelines/run)', UNLIMITED),
    ('POST', r'/api/ontology/(form|code-meanings)/draft', UNLIMITED),
    ('POST', r'/api/ontology/code-meanings(/(dismiss|withdraw))?', UNLIMITED),
    ('POST', r'/api/ontology/review/confirm', UNLIMITED),
    # people and settings
    ('GET', r'/api/users', 'admin'),
    ('POST', r'/api/users(/(update|disable|reset-password))?', 'admin'),
    ('GET', r'/api/users/tokens', 'admin'),   # tokens that act as a named person, for outside agents: made, listed and revoked by an admin
    ('POST', r'/api/users/tokens(/revoke)?', 'admin'),
    ('GET', r'/api/settings', 'admin'),
    ('POST', r'/api/settings', 'admin'),
    ('GET', r'/api/workspace/permissions', 'admin'),   # who sees which type: only an admin reads or changes it
    ('POST', r'/api/workspace/permissions', 'admin'),
    ('POST', r'/api/workspace/impact', 'builder'),   # what confirming a change would do to the boards this person may open, worked out on a copy (change_preview); {touches}: what reads a lineage node, as drawn for them
    ('GET', r'/api/workspace/receipt', 'builder'),   # what the workspace stands on, from the records (workspace_receipt.summary)
    ('POST', r'/api/workspace/receipt', 'builder'),   # what a confirmation changed: worked out on a copy, so not a GET a read-only token could make (workspace_receipt)
    ('POST', r'/api/workspace/checked', 'builder'),   # record the number the team trusts for a board card or one's own saved answer (checked_numbers); a viewer reads only the mark on a board
    ('GET', r'/api/workspace/checked/question/[0-9]+', 'builder'),   # the check of one's own saved answer, worked out again: nobody else's question
    ('GET', r'/api/workspace/needed', 'builder'),   # the team's questions we need, with their expectations and the last run's results; refused to a builder a rule limits (needed_questions)
    ('POST', r'/api/workspace/needed(/(update|delete|confirm|run))?', 'builder'),   # write, confirm and run them: a person signed in only (SIGNED_IN_POSTS, PERSON_ONLY_POSTS)
]
_COMPILED = [(method, re.compile(pattern), role) for method, pattern, role in ROUTES]


def route_role(method: str, path: str) -> str | None:
    """The role the table names for this route; None when the table does not list it."""
    for m, pattern, role in _COMPILED:
        if m == method and pattern.fullmatch(path):
            return role
    return None


# What a token made with scope 'read' may call besides every GET: ask a question and look at data (nothing here changes a definition, a rule, a dataset or an account;
# an answer is kept with the question, as for a person at the page; an OntoPoc Query is not kept and asks no model, so it takes no ask budget).
READ_TOKEN_POSTS = ('/api/workspace/ask', '/api/workspace/query', '/api/workspace/query/text', '/api/workspace/explore/table', '/api/workspace/explore/chart', '/api/workspace/dashboards/data', '/api/workspace/dashboards/preview',
                    '/api/workspace/agent/derived', '/api/workspace/agent/skill/live',
                    '/api/workspace/functions/call', '/api/workspace/functions/rerun')   # a published function: code over what the token's person may read, no model, its run kept as a record


# What a read token may call though it is refused there: an agent's action request, so the refusal is said with its reason code and kept in the log of agent
# requests like every other call (agent_requests). Not a read: nothing reaches the queue from a read token.
LOGGED_TOKEN_POSTS = ('/api/workspace/agent-requests',)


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
    '/api/workspace/functions/confirm',       # a function published: confirmed by a person who did not write or change it (published_functions, D19)
    '/api/workspace/shared/confirm',          # a value type or a shared property, confirmed by a person who did not write or change it (shared_definitions, D19)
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
SIGNED_IN_POSTS = ('/api/workspace/needed', '/api/workspace/needed/update', '/api/workspace/needed/delete', '/api/workspace/needed/run',
                   # an AI-generated derived property: what it asks the model, the sample a person labels and the count against it, and the calls that work out its values
                   '/api/workspace/types/derived/ai', '/api/workspace/types/derived/ai/update', '/api/workspace/types/derived/ai/draw', '/api/workspace/types/derived/ai/label',
                   '/api/workspace/types/derived/ai/review', '/api/workspace/types/derived/ai/recompute',
                   # who hears of a change, how (in-app or e-mail) and when, and the watches that tell named people of a number: set by a person at the page (notices, watches)
                   '/api/workspace/actions/notify', '/api/workspace/watches', '/api/workspace/watches/update', '/api/workspace/watches/delete', '/api/workspace/watches/run',
                   '/api/workspace/watches/subscribe', '/api/workspace/dashboards/draft',
                   '/api/workspace/profiles', '/api/workspace/profiles/update',   # an agent profile's instructions and scope are written by a named person at the page (agent_profiles)
                   '/api/workspace/profiles/skills', '/api/workspace/profiles/skills/delete',   # and the outside text of a skill imported onto it (skill_import)
                   '/api/workspace/profile-links', '/api/workspace/profile-links/revoke',   # who may ask through an agent, until when: a named person at the page (profile_links)
                   # a low-code page is composed by a person at the page, and its button pressed by one: the submit it makes waits for another person's approval (app_pages)
                   '/api/workspace/pages', '/api/workspace/pages/update', '/api/workspace/pages/delete', '/api/workspace/pages/submit',
                   # a function's code is written, edited and tried by a builder at the page: an agent never writes or runs code of its own (published_functions)
                   '/api/workspace/functions', '/api/workspace/functions/update', '/api/workspace/functions/debug',
                   # a value type or a shared property is written, edited and deleted by a builder at the page: no token writes one (shared_definitions, D17)
                   '/api/workspace/shared', '/api/workspace/shared/update', '/api/workspace/shared/delete') + SOURCE_POSTS + MCP_SERVER_POSTS


def token_allows(method: str, path: str) -> bool:
    """Whether a request that carries a token (of any scope) may call this route at all: everything but the acts in PERSON_ONLY_POSTS, SIGNED_IN_POSTS and
    WRITEBACK_POSTS."""
    return not (method == 'POST' and (path in PERSON_ONLY_POSTS or path in SIGNED_IN_POSTS or path in WRITEBACK_POSTS))


def required_role(method: str, path: str) -> str:
    """Role (or PUBLIC / SESSION) needed for a request; a route not in the table needs an admin."""
    return route_role(method, path) or 'admin'


def allows(role: str, needed: str) -> bool:
    """The role part only: UNLIMITED needs a builder here, and the gate also asks limited_anywhere."""
    return needed in (PUBLIC, SESSION) or RANK[role] >= RANK['builder' if needed == UNLIMITED else needed]
