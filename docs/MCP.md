# OntoPoc's MCP tools

[中文](MCP.zh.md)

OntoPoc is the confirmation gate between a team's data and the AI that answers questions about it. An outside agent gets 6 read-only tools (when the token is read-only, or `ONTOPOC_TOOLSET=read` is set). The agent acts as the token's owner and answers only from the confirmed definitions that person may see. A question that rests on a definition that is unconfirmed or needs another look is refused. If the owner is a builder or an admin, the refusal says which definition it is waiting on and who can confirm it; if the owner is a viewer, it only says the answer is waiting for a definition to be confirmed. The tools run over stdio and call the service running on this machine, through the same API the page uses, so there is only one copy of the checks, the counts and the confirmation record. These 6 tools cannot upload, write definitions or confirm; that is done on the page. In the team workspace, confirming a definition, approving a submitted change and recording a checked number are accepted only from a person signed in to the page; a request with a token is refused for these, whatever its scope.

The 34 tools of the earlier screen (`legacy.html`, modelling by run) are still there, listed in the [appendix](#appendix-tools-for-the-earlier-screen) at the end. When they show up (`mcp_server.Toolset`):

| Token | `ONTOPOC_TOOLSET` not set | `ONTOPOC_TOOLSET=read` | `ONTOPOC_TOOLSET=all` |
|---|---|---|---|
| No token (local session) | 6 read-only | 6 read-only | All 42 |
| Read-only token (the default on the AI tool access page) | 6 read-only | 6 read-only | 6 read-only |
| Token with the scope "all" (the default when a person makes a token on their account page) | **All 42** | 6 read-only | All 42 |

All 42 are the 6 read-only tools, the 2 for [action requests](#action-requests) and the 34 of the earlier screen. So put `ONTOPOC_TOOLSET=read` in every command you give an outside agent that should only read.

## Connect

Start the service first (`./scripts/ontopoc-start.sh`, or `PYTHONPATH=src python3 -m ontology_poc_generator.ontology_server`). An admin gives a person a token on the AI tool access page; then add the tool server to the client. Claude Code (from the repository root):

```bash
claude mcp add ontopoc -- env ONTOPOC_TOKEN=<your token> ONTOPOC_TOOLSET=read PYTHONPATH=$PWD/src python3 -m ontology_poc_generator.mcp_server
```

For other clients, add it as a stdio server with the same command. The AI tool access page gives a JSON block with the service address filled in; when you paste it, add `"ONTOPOC_TOOLSET": "read"` to its `env`. If the service is not on port 8767, set `ONTOPOC_URL`.

## The read-only tools for outside agents

When the token is read-only or `ONTOPOC_TOOLSET=read` is set, the tool server offers only these, with the permissions of the token's owner (`ONTOPOC_TOKEN`):

| Tool | What it does | Calls the model | Retry |
|---|---|---|---|
| `describe_definitions` | The confirmed object types, properties, code meanings, relations, views, derived properties and refusal rules; those with other names carry `other_names`. `types` takes only a few types and the definitions connected to them (English name, name or other name all work) | No | Yes |
| `ontopoc_query` | Use this first when you need a number: write an OntoPoc Query directly (like SQL, see [QUERY.md](QUERY.md)) and code computes it. A mistake comes back with what you can write | No | Yes, not logged |
| `ask` | Only when you cannot write the query: ask in one sentence, the model writes the query, code computes it | Yes | Every call is kept in the Q&A history and counts as a question |
| `list_unconfirmed` | Definitions that cannot be used yet, and why | No | Yes |
| `read_derived_property` | Reads the value of a confirmed derived property | No | Yes |
| `definition_standing` | Whether each definition is confirmed now, by whom, when and on which data version; for an unconfirmed one, why, and who can confirm it. `id` looks at one. The same is at `GET /api/workspace/agent/standing` (`?id=` for one, `?format=csv` for the table of confirmed definitions, whose last column is the other names). The skill pack is a snapshot; this is the one to trust | No | Yes |

An answer from `ask` carries `query_text`: the question written as an OntoPoc Query. An agent can use `ask` to learn how to write it, then change the conditions and rerun it with `ontopoc_query`, with no further model calls.

**Asking "which ones", and asking about one object.** When the question asks "which ones" ("which rush orders are high risk"), or the `ontopoc_query` text is a `SELECT LIST`, `answer` is a list of objects. `answer.total` is how many match among all the objects the token's owner may see. `answer.objects` has `columns` (code columns carry their confirmed `meanings`), the `rows` of this page, `page`, `pages`, `page_size` and `order_by`. Objects are sorted by key, at most 50 to a page. In `ontopoc_query`, `page` picks the page and `LIMIT n` sets the page size; more than 50 is an error, never a silent cut. When the question asks about one object by its key ("the approval status of measure M-17", or `SELECT ONE`), `answer.lookup` is that key and `answer.objects` holds the properties the owner may see. A key the owner's row rule hides gets the same answer as a key that does not exist: `no_data`. When the question names a view, only that view is searched, and a key outside the view gets the same answer too. When the question asks for a number (a sum, a share, a grouping), `answer` is that number and any list the model also wrote is ignored; but looking up by key is a condition, and written beside a number it is refused. When the question asks only for a count and also wants the list, `answer.total` comes first and `answer.objects` follows. When the conditions use `today`, the `today` field says which day and which time zone were used. These rows go back only to the person or agent that called. The service never sends them to the Q&A model and never keeps them in the Q&A history (reopening works them out again from what the person reopening may see now). A token gets the same as its owner gets on the page, also when the owner is a viewer: a viewer can already see the objects of confirmed types on a type's Objects page. The two tools keep their annotations: `ontopoc_query` is read-only, and `ask` only adds to the Q&A history.

**Answers from documents.** When the workspace has confirmed documents the token's owner may read, `ask` may also answer from them. Then `status` is `from_documents`, and `documents.quotes` holds the documents' own words. Each quote has `document` (the document's name), `where` (the paragraph), `quote` (the words themselves) and `sentence`, the whole sentence it sits in, as three strings: `before` (the part of the sentence before the quote), `quote` (the quote itself) and `after` (the part after). No offsets are given. Code has checked that each quote is word for word in the document, has at least 4 letters, Chinese characters or decimal digits (0 to 9 in any script), and neither repeats nor overlaps another; no words of the model's own are included. `definitions` lists these documents (kind `document`, version, who confirmed it). This is not a number computed from the data, so say where it comes from when you pass it on. When a quote does not match, `status` is `refused` and `refusal.kind` is `document_check`. When only a document waiting for confirmation has matching passages, `refusal.kind` is `document_unconfirmed`, naming the document and who can confirm it. When the documents say nothing about it, `documents.found` is false. When the model read passages but did not answer from them, `documents.found` is true and `reason` is a sentence of the service's, with none of the model's reasoning; the same holds when passages were sent and the model wrote a query that cannot run, and then `query` is empty. The explanations in a data answer and in a `definition_unmet` refusal (`reasoning`, `understood`) are the model's own and may mention passages it was sent. After a document is removed, answers that quoted it are refused when reopened. A document can be sent back with a token (the log records the token); removing a document can only be done by the person signed in to the page, and a token is refused. There is no separate document search tool yet.

**Asking to change data.** When the question asks to change data ("mark order DD20260004 as delivered") and the token's owner has a confirmed action they can submit, `ask` returns `status` `draft`, and `draft` is a draft of the action: `action` (name, kind, type, parameters), `object` and `key`, `values`, `reason`, `current` (the object's values now, returned only to the caller) and `submit`. Asking writes nothing. `draft.submit` is, unchanged, the body of `POST /api/workspace/actions/submit`; a token that may write submits it (or hands it, unchanged, to `request_action`, below), and another builder approves it. `ask` keeps its annotations. When a check fails, `refusal.kind` is `action_check` and `refusal.said` is what the submit would have said. When no action can make the change, it is `no_action`, with the actions that can be submitted listed. An answer is only ever one thing: a draft (or its refusal) first, then a data query, and a document answer last. When the model wrote several at once, only the first is used; the rest are neither shown nor kept. When passages were sent with the question, the draft is still given, without quotes. Its refusal then holds only the service's words: one fixed sentence per kind of check, naming at most the confirmed action code matched (in its confirmed wording), never the values, keys, column names, types or unmatched action names the model wrote (when nothing matches, it says no confirmed action can make this change and lists the actions that can be submitted). `query` is empty, and `refusal` holds only `kind`, `check`, that sentence and the ids of the definitions code matched (`matched`, checked again on reopening against what may be seen then); `reason` ends with a sentence of the service's, with none of the model's reasoning. When no passages were sent, the draft and its refusal are as they were before.

When `answer` covers all the rows the token's owner may see, `beside.views` also holds a number for each confirmed view on this type that the owner may see (`name`, `confirmed_by`, `answer`; at most 5, the names of the rest in `beside.more`). When `answer` covers one confirmed view only, the first entry is the number for all rows (`all_rows`). Which rows `answer` covers is decided as before. `ontopoc_query` text with no conditions carries `beside` too.

**Asking through an agent profile, and outside tools.** `ask` takes an optional `profile`, a confirmed agent profile named as for `request_action`: the question is asked as through that profile on the page (`POST /api/workspace/ask {question, profile}`), and the reply carries `profile`. When the profile names outside MCP tools (see [DETAILS](DETAILS.md)) and the question writer asked for any, the reply carries `outside`: `label` ("Outside text: not checked or confirmed by the team"), `basis` (`data`, `data_and_outside` or `outside_only`), `calls` (each with its log id, `server`, `tool`, `outcome` `ok`, `refused` or `failed`, `code` and `reason`, `text` only when `ok`, `bytes` and `ms`) and `values` (filter values or lookup keys a step wrote that appear in outside text); and `outside_text: true` when any call returned text. An answer resting on outside text alone has `status` `from_outside`, `confirmed: false` and `answer: null`: pass it on as outside text, never as a checked number. A read token triggers only the tools an admin marked read-only.

These tools are built the way tools for a model should be (`tests/test_agent_tools.py` guards this):

- **Few, and not overlapping.** The instructions sent on connecting, the description of `ask` and the refusal rules all say: for a number, use `ontopoc_query` first, and `ask` only if you cannot write it. These three places used to mention only `ask`, and agents handed numbers they could have computed directly to the model.
- **Each does one thing.** `ontopoc_query` looks like SQL, but it can only follow confirmed relations and computes only on the rows the asker may see. It is not a `run_sql` that reads any table (why: see [QUERY.md](QUERY.md)).
- **Few words.** Results do not say the same thing twice. The compiled structured query is gone (`text` compiles back to it). The definitions used keep only id, kind, name, version, who confirmed them, and a derived property's formula; the state is given only when it is not confirmed. A property's `name` is given only when it differs from the column name, and `code` only for a code column. Past 50 groups, only the first 50 are given, and `groups_cut` says how many there are and how to narrow with `ORDER BY … LIMIT` or `WHERE` (for an `ask` answer, change its `query_text` and run it with `ontopoc_query`). An empty list for `types` is an error; leave it out to get everything. On the demo data, the result of one count went from 424 characters to 226 (it has grown since `beside` was added), all the definitions from 4,620 to 3,847, and asking for a single type returns less still.
- **Errors say how to fix them.** A wrong relation lists the relations this type can follow; a wrong property lists its properties; a missing parameter shows the shape `"params": {"<name>": …}`; a type not in the definitions lists the types there are.
- **Say whether they change anything.** Every tool carries MCP `annotations` (a title, and `readOnlyHint`, `destructiveHint`, `idempotentHint`, `openWorldHint`). Of the 6 above, all but `ask` are read-only; `ask` records the question in the Q&A history and is marked as only adding, never deleting or changing. Tools of the earlier screen that overwrite kept content or earlier exported files are marked destructive. Tools that make the service send data to the model (`ask`, and the earlier screen's `build_ontology`, `ask_question`, `draft_form`, `find_name_variants`) are marked `openWorldHint`. These are only hints for the client; what is refused is still the service's decision.
- **Safe to retry.** All but `ask` are read-only, and the same call gives the same result while the data and definitions have not changed. The description of `ask` says not to ask again just to retry.

## Action requests

With a token of scope all (of a builder or an admin), two more tools let an agent ask for a change and follow it. Neither changes data:

| Tool | What it does | Calls the model | Retry |
|---|---|---|---|
| `request_action` | Asks for a confirmed action on one object (`action`, `key`, `params`, `reason`, and `profile` to ask through a confirmed agent profile). It becomes a pending record in the review queue, labelled "Requested by an agent" with the token, its person and the profile, made by the same checks as a person's submit. It runs nothing, writes no row and sends no write-back until a person signed in on the page approves it; neither the token nor its person may approve it. Answers `{request, record, state: waiting}`, or `{state: refused, code, reason, request}` | No | No: each call is a new request, and is kept |
| `action_request_status` | This token's own requests (`id` for one) and their state now: `waiting`, `approved` (with `approver`), `rejected`, `withdrawn`, `expired`, `needs_look` or `refused` (with `code` and `reason`) | No | Yes |

A refusal's `code` says why: `link` (an agent link is for asking at the page, never for requesting an action; name the profile instead), `token_scope` (a read token), `role` (a viewer's token), `profile` (the profile is not confirmed, or not the token's to use), `profile_scope` (the action's type is not in the profile's scope), `no_action`, `hidden_column` (the request names a column the token's person may not read), `rate_limit` (at most `agent_requests_waiting` requests of one token wait at once, 5 unless an admin changes it), or the name of the submit check that failed (`confirmed`, `submitter`, `key`, `value`, `object`, `condition`, `nothing_to_change` ...). Every call, refused or not, is a line of an append-only log that outlives the action (`GET /api/workspace/agent-requests`): builders and admins at the page read every line, a token only its own, and values of a row or a column kept from the reader are left out. A token's `POST /api/workspace/actions/submit` is the same request and is kept the same way, and so is a token's `POST /api/workspace/actions/undo` {id} of an approved change (its line says `op: undo`; its own refusals: `no_record`, `not_approved`, `undone`, `changed_since` ...).

## The guardrails still hold

These are entry points, not new agents. Model calls still go only through the six agents of `agent_harness.ask_model`, at most three model calls per user action, and answers are computed by code on the data. The tools do not change data or merge objects (`request_action` only asks; a person approves); confirmations and acceptance questions must be passed in explicitly by the caller. They connect to this machine only. The service itself is an MCP client only towards the outside servers an admin registered on a host on `ONTOPOC_MCP_HOSTS`, and only for the tools a confirmed profile names; it starts no local process for them.

## Appendix: tools for the earlier screen

These tools match the runs of the earlier screen (`legacy.html`): upload files and build an ontology, see the data check, record the client's answers, confirm item by item, export. They are there when `ONTOPOC_TOOLSET=all` is set, or with a token whose scope is "all" when `read` is not set (see the table above). The Claude Code plugin (`/ontopoc:ontopoc-build`, `/ontopoc:ontopoc-review`) uses them now, and the plugin sets `all` by default. They read the data uploaded in one run and do not go through the team app's confirmation gate.

```bash
claude mcp add ontopoc-legacy -- env ONTOPOC_TOOLSET=all PYTHONPATH=<path to the repository>/src python3 -m ontology_poc_generator.mcp_server
```

The ontology library, ⌘K search and the meeting note, JSON download, new versions and "compare with last time", and the build record have no tools. Stability is given down to objects only; unstable relations are in open_items.

| Tool | On the page | Calls the model |
|---|---|---|
| `health` | Service status, the old-code warning | No |
| `list_runs` | The spaces at the bottom left (saved runs) | No |
| `preview_upload` | "See what would be sent to the model" | No |
| `build_ontology` | New: upload and build the ontology, returning only when it is done. `purpose` is the modelling purpose; `previous` makes it a new version of that run; `mode: "org"` maps a document by organisation | Yes |
| `run_overview` | Run overview: objects and relations, how many checks pass, how many questions can be answered, stability, plus the whole list of items to confirm (`open_items`), the client's recorded answers (`answered_items`) and the definition card's cell count (`card`) | No |
| `get_card` | Definition card page: what one row of each table is, the date columns, the numeric columns, whether the objects are all there, and the answered cells | No |
| `save_card` | Definition card "Save definition card"; Items to confirm "Record the client's answer" | No |
| `list_objects` | Ontology · object cards (objects judged wrong are left out by default and listed in left_out; `include_wrong` gives all) | No |
| `object_fields` | Object · fields | No |
| `draft_form` | Object · fields: draft Chinese names, descriptions and display fields | Yes |
| `save_form` | Object · fields: save | No |
| `object_rows` | Object · rows (`all=true` is the same as downloading the CSV) | No |
| `list_relations` | Relations (same as above); the cardinality carries its direction (`many_to_one` and so on) and a sentence in Chinese saying how to read it | No |
| `suggest_relations` | Relations · relations suggested by code (dashed lines) | No |
| `find_instances` | Relations · instance graph: find a starting point | No |
| `instance_neighbourhood` | Relations · instance graph: open out one object | No |
| `data_layout` | Data (with hints for bridging tables) | No |
| `data_check` | Data check | No |
| `list_rules` | Data check · rules | No |
| `set_rules` | Data check · rules: adopt / decline | No |
| `ask_question` | Questions · ask / write a set of questions | Yes |
| `list_questions` | Questions · your questions, the model's questions, acceptance questions | No |
| `confirm_derived` | "Confirm this metric" in an answer: once a person agrees, the derived metric is kept and the questions waiting for it are computed again | No |
| `drop_filter` | "Drop this condition and recompute" on an answer card: removes one condition the model added by itself, and code computes again. The condition can be written as in `evidence.filters` (field without the table name) or exactly as in `query.where` | No |
| `fix_question` | Keep as an acceptance question (when the answer has a condition the model added by itself, it passes only with a note on the definition) | No |
| `confirm_ontology` | Item-by-item confirmation · save | No |
| `compare_reference` | Data check · compare with a reference | No |
| `list_proposed_views` | Ontology · views: views someone proposed, waiting for another person to confirm (with version) | No |
| `confirm_proposed_view` | Ontology · views: confirm a view someone else proposed (pass the version you saw; the proposer cannot confirm it) | No |
| `find_name_variants` | Find possible matches | Yes |
| `export_forms` | ⤓ Forms at the top right: export one form per object | No |
| `export_ttl` | ⤓ TTL at the top right: export the OWL ontology, data and SHACL rules to the W3C standards | No |
| `export_mermaid` | ⤓ Organisation chart at the top right: two Mermaid charts, reporting lines and collaboration and handover, by year range if wanted | No |
| `export_pipeline_spec` | ⤓ Pipeline requirements sheet at the top right: for whoever builds the pipeline, what each table needs in cleaning, joining, taking data by period and checking | No |

The four export tools write files into a folder and return only the paths and byte counts, not the content (a TTL data file can run to millions of characters). The default is `~/Downloads/OntoPoc/<run name>/<forms|ttl|mermaid|pipeline>/`; `out_dir` can name another absolute path.

Before writing, every file name is checked. It must be a plain file name (no folder, and not empty, `.` or `..`). If one fails, the whole export is an error and no file is written, so no file can land outside `out_dir`. A manifest, `.ontopoc-export.json`, is left in the folder, recording which files each kind of export wrote last time. When you export to the same folder again, files that were in the last manifest but are not in this export are deleted (for example the CSV of an object a person later judged wrong, or an old `shapes.ttl` after a rule was withdrawn), and `removed` in the result lists the names deleted. Files outside the manifest are never touched.

`export_pipeline_spec` writes the pipeline requirements sheet (`编排需求单.md` and `编排需求单.json`) for whoever builds the data pipeline. What the data check, the items to confirm, the definition card, the derived metrics and the adopted rules already say about "how this data must be prepared to count right" is put together, table by table, into one list, and each line gives its source (found by code, the client's answer, a person's confirmation). It only describes what to do and does not do the preparation. It calls no model and can be exported without a model key. Document runs and runs that failed verification have no sheet: the service returns 400 with the reason, and the tool passes it back as an error unchanged.

On connecting, the tool server gives the client short instructions: what to call first, which tools call the model and cost money, what to do with each answer status, and which judgements belong to people alone. For `query_limit` and `ontology_gap`, look at `reason_from_model` on the question: true means it is the model's judgement; otherwise the reason was found by code (for example a field that does not exist, or a calculation that is not supported). A condition item in `open_items` with `requeried: true` has already been recomputed without the condition while the acceptance question still holds the old answer; what to ask is whether to switch to the new answer.

"Download meeting note" has no tool of its own: the note is a page the screen lays out from the data above, and it starts with `open_items` from `run_overview`.

### The definition card and the client's answers

There is one definition card for each uploaded table. What code can work out is filled in already (which columns make a row unique, the earliest and latest date in each date column and its empty values). What only a person can answer is left blank: what one row is, what time a date column refers to, whether a numeric column can be added up, and whether the objects in the data are complete. `get_card` reads the whole card. Each cell has a stable id, and an answered cell carries `answer` (`value`, `says`, `by`, `basis`, `at`). A document run has no card and returns an empty `tables`.

`save_card` records the client's answer as a person reports it. `by` (who answered) and `basis` (the source) both come from that person; the tool does not fill them in for them, does not answer for the client and does not guess from column names. `cells` records cells on the card (`value` null clears a cell). `items` records answers to items to confirm that can be answered (`model_filter`, `unjudged` and `card_blank` cannot be closed by an answer). Each entry gives a `choice` (the item's own options) or a `reply` (`confirm`, `wrong`, `not_applicable`, `exception`; each item accepts only what its menu has; code meanings and repeated IDs are confirmed through their own endpoints, and here only `exception` is accepted). `reply` `reopen` takes an answer back. A request with `items` is refused whole when this run has a newer version (400, there is a newer version). An entry may also give neither `choice` nor `reply`, only `text`. `mode` can only be `single` (the default); bulk confirmation can be recorded only by the "approve together" endpoint. `not_applicable` and `exception` also keep the data the item rested on at the time; if the data has changed on the next upload (new values or IDs appear, a share changes), the item comes back and says what changed. `exception` must have `text` (the reason). If validation fails, nothing is written, and the service's 400 message is returned unchanged as a tool error. After writing, the service checks this run's acceptance questions again against the new card. It returns `{card, items, answered}`.

The kind of a cell is the part of its id before the colon (`grain`, `date`, `range`, `amount`, `complete`). The values each kind of cell can take, and what each means (for example `running` is "the running total after each event" and `period_to_date` is "the total from the start of the period to its end"), are in the descriptions of `get_card` and `save_card`, taken from `ontology_card.SAYS`; the page and the meeting note use the same Chinese. When the client says "this is a running total", pick `value` by these meanings, not by the column name.

When an `unlinked` item is answered "the data was not fully imported" (`incomplete`), the service marks the object at the other end as "only part of it" (`partial`) on the card, and the cell's answer says which item recorded it. If the item's answer changes to something else, or is no longer "not fully imported", and the cell still holds what this answer recorded, the service withdraws it. There is no need to send that cell separately.

In `run_overview` (and the overview `build_ontology` returns), `answered_items` are the items with a recorded client answer, and `card` is `{cells, blank}`, where `blank` is the number of cells not yet settled. `answered_items` is `null` when the service is an old version without the items-to-confirm route. `card` is `null` only when an old service has no definition card route; a run with no data rows (a document, or one that failed verification) gives `{cells: 0, blank: 0}`. A document run has nothing to confirm with the client: `/open-items` and `/card` are not requested, and `open_items` and `answered_items` are given as `[]` (an old service answers those two requests for a document with 404 or 400, and then no overview could be had at all).

Questions are computed by the card, all in code:

- When a numeric column is marked on the card as "the running total after each event", or as "the total from the start of the period to its end" and the question is not fixed to one period, summing it is refused. `status` is `query_limit`, `reason` is the reason given by code (`reason_from_model` is not true), and `refused_by_card` is the id of the cell that refused it. Tell the person what `reason` says: this is a rule on the definition card, so do not rephrase the question to get around it. Averages are not blocked.
- When an object is marked on the card as "only part of it", the answer is given as usual, and `evidence.card.incomplete` says which object and what the note says; pass this on to the person.
- When at least one cell on the card has been answered, `answered` and `no_data` answers carry `evidence.card`: `tables` says which tables were used, how many rows and up to what date, and `lines` says which lines of the definition the answer was computed by (who answered, and the source).
