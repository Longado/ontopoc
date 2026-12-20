// The workspace service, one function per request. A refusal arrives as the service's own sentence, in the page's language (Accept-Language).
import { getLocale } from "./i18n/index.js";
import { VERIFY_PATH, listPath } from "./auditModel.js";

// the page that holds the sign-in decides what a 401 means: it shows the sign-in form
let onSignedOut = () => {};
export const whenSignedOut = (fn) => {
  onSignedOut = fn;
};

async function request(path, options = {}) {
  let response;
  try {
    response = await fetch(path, { cache: "no-store", ...options, headers: { "Accept-Language": getLocale() === "zh" ? "zh-CN" : "en", ...(options.headers ?? {}) } });
  } catch {
    throw new Error(getLocale() === "zh" ? "连不上本机服务，请确认服务已经启动后再试" : "Can't reach the OntoPoc service. Check that it is running, then try again.");
  }
  const body = await response.json().catch(() => null);
  if (response.status === 401 && path !== "/api/auth/login") onSignedOut();   // the session ended (or never was): back to the sign-in form
  if (!response.ok) {
    throw Object.assign(new Error(body?.error || (getLocale() === "zh" ? `服务返回了 ${response.status}` : `The service answered ${response.status}`)), {
      code: response.status, files: body?.files, readers: body?.readers, setup: body?.setup, mustChange: body?.must_change, keyCheck: body?.key_check, offer: body?.offer, python: body?.python, next: body?.next, previewUnavailable: body?.preview_unavailable,
    });
  }
  return body;
}

export const WORKSPACE_CHANGED = "workspace-changed";   // what the navigation listens for, to count what waits for this person again

const send = (path, payload = {}) =>
  request(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) }).then((body) => {
    if (path.startsWith("/api/workspace/")) window.dispatchEvent(new Event(WORKSPACE_CHANGED));
    return body;
  });

// accounts
export const getMe = () => request("/api/auth/me");
export const signIn = (username, password) => send("/api/auth/login", { username, password });
export const startDemo = () => send("/api/auth/demo");
export const setUpFirstAdmin = (code, username, password) => send("/api/auth/setup", { code, username, password });   // before any account exists: the one-time setup code
export const signOut = () => send("/api/auth/logout");
export const changePassword = (current, next) => send("/api/auth/password", { current, new: next });
export const getTokens = () => request("/api/auth/tokens").then((b) => b.tokens);
export const createToken = (label) => send("/api/auth/tokens", { label });
export const revokeToken = (id) => send("/api/auth/tokens/revoke", { id });
export const getUsers = () => request("/api/users").then((b) => b.users);
export const createUser = (fields) => send("/api/users", fields);
export const updateUser = (id, fields) => send("/api/users/update", { id, ...fields });
export const setUserDisabled = (id, disabled) => send("/api/users/disable", { id, disabled });
export const resetUserPassword = (id, password) => send("/api/users/reset-password", { id, password });
// custom roles (rights.py): an admin's; a person holds one with updateUser(id, {custom_role: id or null})
export const getRoles = () => request("/api/users/roles");   // {roles, caps: {viewer, builder}}
export const createRole = (fields) => send("/api/users/roles", fields).then((b) => b.role);
export const updateRole = (fields) => send("/api/users/roles/update", fields).then((b) => b.role);
export const deleteRole = (role) => send("/api/users/roles/delete", { id: role.id, version: role.version });
// who may edit an asset (kind: type, profile, function, board): its owner, its edit list, admins
export const getEditors = (kind, id) => request(`/api/workspace/editors?kind=${encodeURIComponent(kind)}&id=${encodeURIComponent(id)}`);
export const setEditors = (body) => send("/api/workspace/editors", body);   // rightsModel.editorsPayload
export const getTwoPerson = () => request("/api/settings").then((b) => b.two_person);
export const setTwoPerson = (enabled) => send("/api/settings", { two_person: enabled }).then((b) => b.two_person);
/** The whole settings object ({two_person, smtp}): the Settings page reads both at once. */
export const getSettings = () => request("/api/settings");
export const chooseModel = (body) => send("/api/workspace/model/choose", body);   // modelModel.choiceBody: an admin's choice of the model for a place; no key goes with it
export const setModelLimits = (body) => send("/api/workspace/model/limits", body);   // modelModel.limitsBody: the month's cap, the switch and one person's share; an admin's
export const getModelState = () => request("/api/workspace/model");   // an admin's: {service, places, limits, recent, totals} (model_page.py); never a key
/** Python steps on or off for the workspace (an admin at the page only): the service answers with where they stand ({enabled, reason, available, switched_on, limits}). */
export const setPythonSteps = (on) => send("/api/settings", { python_steps: on }).then((b) => b.python_steps);
/** The e-mail (SMTP) settings: `smtp` {host, port, from_address, tls, username, password?, clear_password?}, or null to switch e-mail off. The password never comes back. */
export const setSmtp = (smtp) => send("/api/settings", { smtp }).then((b) => b.smtp);

export const getDatasets = () => request("/api/workspace/datasets").then((b) => b.datasets);
/** What this server is set up for: {capabilities: {name: {available, reason, action, setting?}}, admin} (readiness.py; the setting only to an admin). */
export const getReadiness = () => request("/api/workspace/readiness");

/** {tasks, unreadable}: the tasks, and how many job records the service could not read. */
export const getTasks = () => request("/api/workspace/tasks");

const datasetPath = (name, version, extra = "") => {
  const query = [version ? `version=${version}` : "", extra].filter(Boolean).join("&");
  return `/api/workspace/datasets/${encodeURIComponent(name)}${query ? `?${query}` : ""}`;
};

export const getDataset = (name, version = null, page = 1) => request(datasetPath(name, version, page > 1 ? `page=${page}` : ""));

/** The address that downloads a type's rows as .xlsx: the rows the reader may read under the property names, with a provenance sheet (downloads.py). */
export const typeDownloadHref = (id) => `/api/workspace/types/${encodeURIComponent(id)}/download`;

/** The address that downloads one version as a CSV. */
export const csvHref = (name, version = null) => datasetPath(name, version, "format=csv");

/** The address that downloads one version as an Excel workbook: text stays text, a value beginning with "=" is not run as a formula. */
export const xlsxHref = (name, version = null) => datasetPath(name, version, "format=xlsx");

/** Removes a dataset with all its versions; refused (409, with `readers`) while something reads it. */
export const deleteDataset = (name, who) =>
  request("/api/workspace/datasets/delete", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ name, who: who.trim() }) });

/** The uploader of a version asks to own the AI-written words of columns they changed; another builder or an admin confirms (403 for the wrong person). Both logged. */
export const ownDatasetWords = (name, version, columns) =>
  request("/api/workspace/datasets/own", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ name, version, columns }) });
export const confirmOwnWords = (name, version) =>
  request("/api/workspace/datasets/own/confirm", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ name, version }) });

/** What an upload would send back to "needs another look", worked out on a copy: {moved: [{element, kind, title, reason}], datasets, boards (the board cards it moves, as previewImpact)}. Nothing is written. */
export const previewUpload = (payload) =>
  request("/api/workspace/datasets/upload/preview", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) });

/** One table file sent as itself (the browser streams it), kept by the service for this person until an upload names it: {staged, filename, bytes}. */
export const stageFile = (file) =>
  request("/api/workspace/datasets/stage", { method: "POST", headers: { "Content-Type": "application/octet-stream", "X-Filename": encodeURIComponent(file.name) }, body: file });

/** The asker's own staged files among `ids` removed (an upload the page let go): {discarded}. */
export const discardStaged = (ids) =>
  request("/api/workspace/datasets/stage/discard", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ staged: ids }) });

export const uploadDatasets = (payload) =>
  request("/api/workspace/datasets/upload", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) }).then((b) => b.results);

// object types
const typePath = (id, tail = "") => `/api/workspace/types/${encodeURIComponent(id)}${tail}`;
export const getTypes = () => request("/api/workspace/types").then((b) => b.types);
/** {types, hidden}: the types this person may open, and how many more exist that they may not (a count, never names). */
export const getTypeList = () => request("/api/workspace/types");
export const getType = (id) => request(typePath(id));
export const getTypeObjects = (id, page = 1) => request(typePath(id, `/objects${page > 1 ? `?page=${page}` : ""}`));
export const getTypeLog = (id) => request(typePath(id, "/log")).then((b) => b.log);
/** Checks a key before anything is saved: {rows_checked, warnings}; a key that repeats is refused with `keyCheck` (the repeated values) on the error. */
export const checkTypeKey = (dataset, key) => send("/api/workspace/types/key-check", { dataset, key });
export const createType = (payload) => send("/api/workspace/types", payload);
export const updateType = (payload) => send("/api/workspace/types/update", payload);
export const proposeMeanings = (id, column, values) => send("/api/workspace/types/meanings", { id, column, values });
/** Confirms the type (without `column`) or the meanings of one code column, as the version the person saw and with the `seen` the service sent (the data they read). */
export const confirmType = (id, version, seen, column = null) => send("/api/workspace/types/confirm", { id, version, seen, ...(column ? { column } : {}) });
/** "Known: asked <who>" on two rules that disagree (cited_rules): written by one builder, confirmed by another. Both answer {conflicts}. */
export const noteConflict = (id, key, asked) => send("/api/workspace/types/conflict-note", { id, key, asked });
export const confirmConflictNote = (id, key) => send("/api/workspace/types/conflict-note/confirm", { id, key });
/** Asks the model for types. It can take up to two minutes: there is no timeout here, the dialog says it is waiting. */
/** {data: {dataset, version, uploaded_at, who, link}, used_by: [{kind, label, count, items}]}: the data the type stands on and what stands on it. */
export const getTypeUses = (id) => request(typePath(id, "/uses"));
/** {nodes, edges, rows_limited}: the types and relations this person may see; the lineage adds datasets, views, actions and their own saved answers. */
export const getRelationGraph = () => request("/api/workspace/graph/relations");
export const getLineageGraph = () => request("/api/workspace/graph/lineage");
// the workspace audit log (audit_log.py): {lines, more} a page at a time (pass `more` back as `after`), and the admin's chain check {lines, head, first_break, breaks, sealed_at_upgrade}
export const getAuditLines = (filters, after = null) => request(listPath(filters, after));
export const verifyAudit = () => request(VERIFY_PATH);
/** {nodes (each with in_group), edges, group: {id, name, types, neighbours}}: one group (by id) and its neighbours, as this person may see them (type_groups). */
export const getGroupGraph = (group) => request(`/api/workspace/graph/relations?group=${encodeURIComponent(group)}`);
/** {groups: [{id, name, types, count}], ungrouped, note}: the groups on object types, only the types this person may see. A group grants nothing. */
export const getTypeGroups = () => request("/api/workspace/type-groups");
/** A new group of `types` (by name), or the group of id `group` holding exactly `types` (moved out of any other group) and renamed to `newName`. Answers the listing. */
export const createTypeGroup = (name, types) => send("/api/workspace/type-groups", { name, types });
export const setTypeGroup = (group, types, newName = null) => send("/api/workspace/type-groups", { group, ...(types ? { types } : {}), ...(newName ? { new_name: newName } : {}) });
export const getTypeViews = (id) => request(typePath(id, "/views"));
export const createView = (payload) => send("/api/workspace/types/views", payload);
export const confirmView = (id, version, seen, newValues = undefined) => send("/api/workspace/types/views/confirm", { id, version, seen, ...(newValues?.length ? { new_values: newValues } : {}) });

// derived properties of a type. A try (试算, 校验, the path's shape) writes nothing, so it does not tell the navigation to count again.
const tryDerived = (tail, payload) => request(`/api/workspace/types/derived${tail}`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) });
/** {derived: [...], form}: the properties of this type with the trial on the data as it is now, and what a form for a new one offers (null for a viewer). */
export const getTypeDerived = (id) => request(typePath(id, "/derived"));
export const getDerivedLog = (id, name) => request(typePath(id, `/derived/${encodeURIComponent(name)}/log`));
export const createDerived = (payload) => send("/api/workspace/types/derived", payload);
export const updateDerived = (payload, version) => send("/api/workspace/types/derived/update", { ...payload, version });
export const confirmDerived = (type, englishName, version, seen, newValues = undefined) => send("/api/workspace/types/derived/confirm", { type, english_name: englishName, version, seen, ...(newValues?.length ? { new_values: newValues } : {}) });
export const trialDerived = (payload) => tryDerived("/trial", payload);
export const shapeDerived = (type, path) => tryDerived("/shape", { type, path });
export const checkDerivedExpression = (type, expression) => tryDerived("/expression", { type, expression });
// an AI-generated derived property (ai_properties): defined, labelled, reviewed and computed by a person signed in; confirmed through confirmDerived
const aiPath = (tail = "") => `/api/workspace/types/derived/ai${tail}`;
export const createAiProperty = (payload) => send(aiPath(), payload);
export const updateAiProperty = (payload, version) => send(aiPath("/update"), { ...payload, version });
export const drawAiRows = (type, englishName, n = 20) => tryDerived("/ai/draw", { type, english_name: englishName, n });
export const labelAiRows = (type, englishName, labels, remove = []) => send(aiPath("/label"), { type, english_name: englishName, labels, remove });
export const reviewAiProperty = (type, englishName) => send(aiPath("/review"), { type, english_name: englishName });
export const recomputeAiProperty = (type, englishName, retryFailed = false) => send(aiPath("/recompute"), { type, english_name: englishName, ...(retryFailed ? { retry_failed: true } : {}) });
export const suggestTypes = (datasets, purpose) => send("/api/workspace/types/suggest", { datasets, purpose });
/** A dbt manifest.json (its text): with apply false, what it would propose and skip, nothing written; with apply true, put forward for another builder to confirm. */
export const importDbt = (manifest, apply) => send("/api/workspace/types/dbt-import", { manifest, apply });
/** The assistant's draft of the meanings of one type's code columns: one model call over counts, nothing is saved. `hint`: what the person typed, sent as the purpose. */
export const draftMeanings = (id, hint = "") => send("/api/workspace/types/meanings-draft", { id, ...(hint.trim() ? { hint: hint.trim() } : {}) });

// actions: the definitions of one type with their parameters, one action with its records and log, submitting, approving
const actionPath = (name, tail = "") => `/api/workspace/actions/${encodeURIComponent(name)}${tail}`;
export const getActions = (type) => request(`/api/workspace/actions?type=${encodeURIComponent(type)}`);
export const getAction = (name) => request(actionPath(name));
export const createAction = (payload) => send("/api/workspace/actions", payload);
export const confirmAction = (id, version) => send("/api/workspace/actions/confirm", { id, version });
/** `key` {column: value} names the object, `params` {column: new value}. The record waits in 待确认 for another builder. */
export const submitAction = (action, key, params, reason) => send("/api/workspace/actions/submit", { action, key, params, reason });
export const decideRecord = (id, decision, note = "") => send("/api/workspace/actions/decide", { id, decision, note });
/** One action over an object set: `object_set` is the explorer's query. A person signed in only; another builder approves the whole batch once. */
export const submitBatch = (payload) => send("/api/workspace/actions/batch", payload);
export const decideBatch = (id, decision, note = "") => send("/api/workspace/actions/batch/decide", { id, decision, note });
export const withdrawBatch = (id) => send("/api/workspace/actions/batch/withdraw", { id });
export const withdrawRecord = (id) => send("/api/workspace/actions/withdraw", { id });
export const undoRecord = (id) => send("/api/workspace/actions/undo", { id });
// write-back: an action's settings and sends; save (confirmed again by another builder), show a test send, send it, resend. A person signed in only, never a token.
export const getWriteback = (action) => request(`/api/workspace/writeback?action=${encodeURIComponent(action)}`);
export const saveWriteback = (action, version, writeback) => send("/api/workspace/writeback", { action, version, writeback });
/** What a test send from the row with this key would send ({method, url, headers, body, digest}): shown first, nothing is sent or written. */
export const previewWriteback = (action, key) => tryOut("/api/workspace/writeback/preview", { action, key });
/** Send what was shown, once, marked test: `digest` is the preview's, so a body that changed since is refused. */
export const testWriteback = (action, key, digest) => send("/api/workspace/writeback/test", { action, key, digest });
export const resendWriteback = (id) => send("/api/workspace/writeback/resend", { id });

// pipelines. A try (preview, summary, expression trial) writes nothing, so it does not tell the navigation to count again.
const pipelinePath = (name, tail = "") => `/api/workspace/pipelines/${encodeURIComponent(name)}${tail}`;
const tryOut = (path, payload) => request(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) });
export const getPipelines = () => request("/api/workspace/pipelines").then((b) => b.pipelines);
/** The operators by category, the functions by group, the aggregations, the join kinds: what the editors list. */
export const getPipelineOptions = () => request("/api/workspace/pipelines/options");
export const getPipeline = (name) => request(pipelinePath(name));
export const getPipelineVersions = (name, from = null, to = null) => request(pipelinePath(name, `/versions${from && to ? `?from=${from}&to=${to}` : ""}`));
export const getPipelineRuns = (name) => request(pipelinePath(name, "/runs")).then((b) => b.runs);
export const getPipelineRun = (name, id) => request(pipelinePath(name, `/runs/${id}`));
export const getPipelineLog = (name) => request(pipelinePath(name, "/log")).then((b) => b.log);
export const createPipeline = (name, description, spec) => send("/api/workspace/pipelines", { name, description, spec });
/** Saves a changed definition as the version the person had open (409 when it moved since). */
export const savePipeline = (name, version, spec, receipt = null) => send("/api/workspace/pipelines/update", { id: name, version, spec, ...(receipt ? { draft_receipt: receipt } : {}) });
/** `replaceOnce`: write the outputs a run was held for (a changed key, a column no longer written) once as a replace, which drops the rows and columns people added. */
export const runPipeline = (name, replaceOnce = false) => send("/api/workspace/pipelines/run", { id: name, ...(replaceOnce ? { replace_once: true } : {}) });
/** Confirms what the person looked at: the definition version and the input versions they saw. */
export const confirmPipeline = (name, version, inputs) => send("/api/workspace/pipelines/confirm", { id: name, version, seen: { inputs } });
export const reviewPipeline = (name) => tryOut("/api/workspace/pipelines/review", { id: name });
/** Every node's counts for the cards, from the draft as it is now. */
export const pipelineSummary = (name, spec) => tryOut("/api/workspace/pipelines/summary", { id: name, spec });
export const previewNode = (name, spec, node, operator = null) => tryOut("/api/workspace/pipelines/preview", { id: name, spec, node, ...(operator == null ? {} : { operator }) });
export const operatorColumns = (name, spec, step, operator) => tryOut("/api/workspace/pipelines/columns", { id: name, spec, step, operator });
export const checkExpression = (name, spec, step, operator, expression, type) => tryOut("/api/workspace/pipelines/expression/check", { id: name, spec, step, operator, expression, ...(type ? { type } : {}) });
export const trialExpression = (name, spec, step, operator, expression) => tryOut("/api/workspace/pipelines/expression/trial", { id: name, spec, step, operator, expression });
export const guessDateFormat = (examples) => tryOut("/api/workspace/pipelines/format-guess", { examples });

// the AI step: where it stands, 试跑, the sample review, the kept answers; and the assistant. The ones that call the model can take a while: there is no timeout here.
const llmPath = (route) => `/api/workspace/pipelines/llm/${route}`;
export const llmState = (name, spec, step) => tryOut(llmPath("state"), { id: name, spec, step });
/** `body`: {mode: "sample" | "rows" | "values", n?, seed?, rows?, values?, exclude_labelled?}. Calls the model. */
export const llmTrial = (name, spec, step, body) => tryOut(llmPath("trial"), { id: name, spec, step, ...body });
/** `labels`: [{fields, expected}]; `remove`: row hashes. The expected answers of rows, kept with the node. */
export const llmLabel = (name, spec, step, labels, remove = []) => send(llmPath("label"), { id: name, spec, step, labels, remove });
/** Runs the labelled rows through the step as it is now and counts the matches. Calls the model. */
export const llmReview = (name, spec, step) => send(llmPath("review"), { id: name, spec, step });
export const llmClearCache = (name, spec, step) => send(llmPath("clear-cache"), { id: name, spec, step });
/** A sentence into a filter (kind "filter") or a calculated column (kind "calc"). `more`: {raw, answers} when a question was answered. */
export const aiParse = (name, spec, step, operator, kind, text, more = {}) => tryOut("/api/workspace/pipelines/ai/parse", { id: name, spec, step, operator, kind, text, ...more });
/** A draft of steps over the selected nodes. `more`: {raw, answers} when a question was answered. Nothing is saved. */
export const aiDraft = (name, spec, selected, text, more = {}) => tryOut("/api/workspace/pipelines/ai/draft", { id: name, spec, selected, text, ...more });
export const aiExplain = (name, spec, selected) => tryOut("/api/workspace/pipelines/ai/explain", { id: name, spec, selected });

// relations, the 待确认 queue, who sees which type
const relationPath = (id, tail = "") => `/api/workspace/relations/${encodeURIComponent(id)}${tail}`;
export const getRelations = () => request("/api/workspace/relations").then((b) => b.relations);
export const getRelation = (id) => request(relationPath(id));
export const getRelationLog = (id) => request(relationPath(id, "/log")).then((b) => b.log);
/** The types the person may see with their dataset's columns: what a relation's two ends are picked from. */
export const getRelationForm = () => request("/api/workspace/relation-form");   // {types, datasets}: the datasets a many-to-many relation can go through
export const createRelation = (payload) => send("/api/workspace/relations", payload);
export const updateRelation = (payload) => send("/api/workspace/relations/update", payload);
/** How many rows a relation not yet saved would connect: {rows, matched, unmatched, empty, samples, many_name, one_name}. Writes nothing. */
export const previewRelation = (payload) => send("/api/workspace/relations/preview", payload);
/** {items, count}: everything waiting to be judged that this person may see, and how many of it they may confirm now. */
export const getQueue = () => request("/api/workspace/queue");
/** Only how many items this person may confirm now: read from the states, cheap enough to ask on every page. */
export const getQueueCount = () => request("/api/workspace/queue?count=1").then((b) => b.count);
/** Confirms one queue item as the version the person saw, with the item's `seen` (what it showed of the data: the connected-row counts of a relation, the version and rows of a type's dataset). */
export const confirmItem = (element, version, seen = undefined) => send("/api/workspace/queue/confirm", { element, version, ...(seen ? { seen } : {}) });
/** The items one version of a dataset moved, in the order they are confirmed in, each with what its own screen shows. */
export const getQueueGroup = (dataset, version) => request(`/api/workspace/queue/group?dataset=${encodeURIComponent(dataset)}&version=${version}`);
/** Confirms them in one action: `items` [{element, version, seen, new_values?}], what the person looked at. All or nothing. */
export const confirmGroup = (dataset, version, items) => send("/api/workspace/queue/confirm-group", { dataset, version, items });
export const sendBack = (element, version, reason) => send("/api/workspace/queue/send-back", { element, version, reason });
/** What confirming would do to the board numbers this person may open, worked out on a copy: the same body as confirmItem (one item) or confirmGroup ({dataset, version,
 * items}). {refused, cards: [{board, card, now, after, change}], answers: {mine, others}, checked}. Nothing is written. */
export const previewImpact = (body) => send("/api/workspace/impact", body);
/** The receipt of confirmed definitions: what changed, who proposed and confirmed it on which version, and the board numbers before and after. */
export const getReceipt = (elements) => send("/api/workspace/receipt", { elements });   // a POST: it copies the workspace, which a read-only token may not make it do
/** What the workspace stands on: definitions by state, checks, rows covered, who confirmed what on which version. */
export const getWorkspaceReceipt = () => request("/api/workspace/receipt");
export const getPermissions = () => request("/api/workspace/permissions");
/** `visibleTo`: "everyone" or the ids of the people who may see the type. */
export const setPermission = (type, visibleTo) => send("/api/workspace/permissions", { type, visible_to: visibleTo });
/** `rules`: the whole list of one type, [{column, value, user_ids}]: these people see the rows where the property equals the value. */
export const setRowRules = (type, rules) => send("/api/workspace/row-rules", { type, rules });
export const getNotices = () => request("/api/workspace/notices");
export const readNotices = (fields) => send("/api/workspace/notices/read", fields);
/** The route replaces all four, so every save sends them all: `channel` "in_app" | "email" | "both", `conditions` the notice conditions (all must hold). */
/** `template` (the notice's own text, or null to take it away) is sent only when given: a save without it keeps the text on file. */
/** `when` ("approved" | "received" | "both") likewise: a save without it keeps the one on file. */
export const setActionNotify = (action, recipients, channel, conditions, template, when) =>
  send("/api/workspace/actions/notify", { action, recipients, channel, conditions, ...(template === undefined ? {} : { template }), ...(when === undefined ? {} : { when }) });
/** The notice text filled for one object (`key`: its key columns), as this person may read it; `template` is a draft, else the saved one. */
export const previewNotice = (action, key, template) => send("/api/workspace/actions/notify/preview", { action, key, ...(template === undefined ? {} : { template }) });
/** The saved notice text, e-mailed to the person themself for one object. */
export const testNotice = (action, key) => send("/api/workspace/actions/notify/test", { action, key });
/** One e-mail of a notice run, sent again (the same text, to its person). */
export const resendNotice = (delivery) => send("/api/workspace/actions/notify/resend", { delivery });
export const setColumnAccess = (type, column, visibleTo) => send("/api/workspace/column-access", { type, column, visible_to: visibleTo });

// Q&A: the scope line with the person's own history, one saved answer as it stands now, a new question
export const getAsk = () => request("/api/workspace/ask");
/** The address that downloads a kept answer's table, every row the reader may read: format "csv", or "xlsx" with its provenance sheet (downloads.py). */
export const answerDownloadHref = (id, format) => `/api/workspace/ask/${id}/download?format=${format}`;

export const getAnswer = (id, page = 1) => request(`/api/workspace/ask/${id}${page > 1 ? `?page=${page}` : ""}`);   // a page of a kept list is worked out again
// The team's questions counted by outcome over the last 7 days and the 7 before (builders and admins): no question text, no asker
export const getAskTally = () => request("/api/workspace/ask/tally");
// The assistant's builder-mode turns (query, model, pipeline, ...): the person's own, kept with a compact card; one is read back as it may be seen now
export const getAssistantTurns = () => request("/api/workspace/assistant/turns");
export const getAssistantTurn = (id) => request(`/api/workspace/assistant/turns/${id}`);
export const keepAssistantTurn = (turn) => send("/api/workspace/assistant/turns", turn);
/** What happened to a turn's card next: {state: "applied" | "saved" | "not_applied", name?}. */
export const markAssistantTurn = (id, outcome) => send(`/api/workspace/assistant/turns/${id}/outcome`, outcome);
export const deleteAssistantTurn = (id) => send(`/api/workspace/assistant/turns/${id}/delete`, {});
/** The model works out the query: it can take up to a minute, there is no timeout here. */
export const askQuestion = (question, payload) => send("/api/workspace/ask", payload ?? { question });   // payload: assistantModel.askPayload (a plan in steps)
// Team threads (ask_threads.py): the workspace's shared threads, one read as this person may see it now, one deleted (its starter or an admin)
export const getThreads = () => request("/api/workspace/ask/threads").then((b) => b.threads);
export const getThread = (id) => request(`/api/workspace/ask/threads/${id}`);
export const getAskTask = (id) => request(`/api/workspace/ask/tasks/${id}`);   // a question run in the background: its state, the steps done and the step now running (ask_tasks.py)
export const deleteThread = (id) => send("/api/workspace/ask/threads/delete", { id });
/** A builder's switch on one property: its values are not sent to the model that reads a question. */
export const setValuesHidden = (id, column, hide) => send("/api/workspace/types/privacy", { id, column, hide_values: hide });

// live sources and schedules. The password goes out in createSource / updateSource and never comes back: the service answers has_password.
const sourcePath = (name, tail = "") => `/api/workspace/sources/${encodeURIComponent(name)}${tail}`;
export const getSources = () => request("/api/workspace/sources").then((b) => b.sources);
/** The database types and whether this server has the driver for each (an admin's: a builder gets an empty list). */
export const getSourceKinds = () => request("/api/workspace/sources").then((b) => b.kinds ?? []);
export const getSource = (name) => request(sourcePath(name));
/** The tables in the database now, over a live connection (it can take a few seconds). */
export const getSourceTables = (name) => request(sourcePath(name, "/tables")).then((b) => b.tables);
export const createSource = (fields) => send("/api/workspace/sources", fields);
export const updateSource = (fields) => send("/api/workspace/sources/update", fields);
export const deleteSource = (name) => send("/api/workspace/sources/delete", { name });
/** Connects, lists the tables with row counts, checks whether the account can write: {status, note, tables, can_write}. A failed connection is a result, not an error. */
export const testSource = (name) => send("/api/workspace/sources/test", { name });
/** Reads a table as a dataset: {source, table, name?, mode?, key_columns?}. Returns the run: {status, rows, version, error, detail}. */
export const pullTable = (fields) => send("/api/workspace/sources/pull", fields).then((b) => b.run);
export const refreshDataset = (dataset) => send("/api/workspace/sources/refresh", { dataset }).then((b) => b.run);
// outside MCP servers (outside_mcp.py): a builder reads them (no connection details), an admin at the page changes them. The secret goes out in
// createMcpServer / updateMcpServer and never comes back: the service answers has_secret.
export const getMcpServers = () => request("/api/workspace/mcp-servers");   // {servers, limits, allow_env, calls_per_question}
export const createMcpServer = (fields) => send("/api/workspace/mcp-servers", fields);   // outsideModel.serverBody
export const updateMcpServer = (fields) => send("/api/workspace/mcp-servers/update", fields);
export const deleteMcpServer = (name) => send("/api/workspace/mcp-servers/delete", { name });
/** Connects, initializes and lists the tools: the server with status ok, or failed with a reason code. */
export const testMcpServer = (name) => send("/api/workspace/mcp-servers/test", { name });
// watches: a number on a type checked after each new data version, and the people told when it crosses a line. A watch never changes data.
export const getWatches = () => request("/api/workspace/watches");
export const getWatch = (id) => request(`/api/workspace/watches/${encodeURIComponent(id)}`);
export const createWatch = (fields) => send("/api/workspace/watches", fields);
export const updateWatch = (fields) => send("/api/workspace/watches/update", fields);
export const deleteWatch = (id) => send("/api/workspace/watches/delete", { id });
export const runWatch = (id) => send("/api/workspace/watches/run", { id }).then((b) => b.run);
export const subscribeWatch = (id, on) => send("/api/workspace/watches/subscribe", { id, on });

// scheduled questions and boards: a saved question or a board worked out again on a clock for each subscriber under their own access
export const getAskSchedules = () => request("/api/workspace/ask-schedules");
export const getAskSchedule = (id) => request(`/api/workspace/ask-schedules/${encodeURIComponent(id)}`);
export const createAskSchedule = (fields) => send("/api/workspace/ask-schedules", fields);
export const updateAskSchedule = (fields) => send("/api/workspace/ask-schedules/update", fields);
export const deleteAskSchedule = (id) => send("/api/workspace/ask-schedules/delete", { id });
export const pauseAskSchedule = (id) => send("/api/workspace/ask-schedules/pause", { id });
export const resumeAskSchedule = (id) => send("/api/workspace/ask-schedules/resume", { id });
export const subscribeAskSchedule = (id, on) => send("/api/workspace/ask-schedules/subscribe", { id, on });

export const getSchedules = () => request("/api/workspace/schedules").then((b) => b.schedules);
export const getScheduleRuns = (id) => request(`/api/workspace/schedules/${id}/runs`).then((b) => b.runs);
export const createSchedule = (fields) => send("/api/workspace/schedules", fields);
export const updateSchedule = (fields) => send("/api/workspace/schedules/update", fields);
export const deleteSchedule = (id) => send("/api/workspace/schedules/delete", { id });

// the use layer: the explorer, boards, and what an outside agent may call. Reads that are POSTs only because the query is long write nothing, so they do not tell the navigation to count again.
const readPost = (path, payload) => request(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) });
/** What the explorer offers on a type: its fields (with the values a filter can be picked from), the views, the relations a pivot goes through. */
export const getExploreMeta = (type) => request(`/api/workspace/explore/${encodeURIComponent(type)}`);
export const exploreTable = (query, page = 1) => readPost("/api/workspace/explore/table", { query, page });
export const exploreChart = (query, chart) => readPost("/api/workspace/explore/chart", { query, chart });
/** OntoPoc Query: run a text as this person (no model, nothing kept). A text that cannot be read is an error saying what can be written. */
export const runQuery = (text, params, page) => readPost("/api/workspace/query", { text, ...(params ? { params } : {}), ...(page > 1 ? { page } : {}) });
export const getExploreObject = (type, n) => request(`/api/workspace/explore/${encodeURIComponent(type)}/object/${n}`);

export const getBoards = () => request("/api/workspace/dashboards");
export const getBoard = (id) => request(`/api/workspace/dashboards/${id}`);
/** The board worked out for this person; `bar` is the filter bar's picks {field: value}; `params` the values typed for its parameters {name: value}. */
export const getBoardData = (id, bar = {}, params = {}) => readPost("/api/workspace/dashboards/data", { id, bar, params });
export const previewBoard = (spec, bar = {}, params = {}) => readPost("/api/workspace/dashboards/preview", { spec, bar, params });
/** A board drafted by the model from one sentence and checked by code: {title, spec, components, dropped, preview, refused, calls, max_calls, model}. Nothing is saved. */
export const draftBoard = (sentence) => readPost("/api/workspace/dashboards/draft", { sentence });
/** A board made from the chat (board_chat): start from a kept answer, ask for changes (one model call), accept one. Nothing is saved: saving is createBoard. */
export const startChatBoard = (payload) => readPost("/api/workspace/dashboards/chat/start", payload);
export const proposeChatBoard = (payload) => readPost("/api/workspace/dashboards/chat/propose", payload);
export const applyChatBoard = (payload) => readPost("/api/workspace/dashboards/chat/apply", payload);
/** What each tile of a saved board reads, for the person who may edit it. */
export const getBoardSources = (id) => request(`/api/workspace/dashboards/${id}/sources`);
export const createBoard = (payload) => send("/api/workspace/dashboards", payload);
export const updateBoard = (payload) => send("/api/workspace/dashboards/update", payload);
export const deleteBoard = (id) => send("/api/workspace/dashboards/delete", { id });
// low-code pages (app_pages.py): read as this person; made, changed, deleted and pressed by a person at the page
export const getAppPages = () => request("/api/workspace/pages");
export const getAppPage = (id) => request(`/api/workspace/pages/${id}`);
/** What a page is composed from: {boards: [{id, name, components}], actions: [{name, type_name, says, inputs}]}. */
export const getPageParts = () => request("/api/workspace/pages/parts");
export const createAppPage = (payload) => send("/api/workspace/pages", payload);
export const updateAppPage = (payload) => send("/api/workspace/pages/update", payload);
export const deleteAppPage = (id) => send("/api/workspace/pages/delete", { id });
/** A page's button: a pending action record for another builder to approve, {record, state}. */
export const pressPageButton = (page, component, values, reason) => send("/api/workspace/pages/submit", { page, component, values, reason });
export const recordCheck = (payload) => send("/api/workspace/checked", payload);   // a number the team checked: {board, component} or {question}, with value and note
export const getAnswerCheck = (id) => request(`/api/workspace/checked/question/${id}`);

// questions we need (needed_questions.py): the team's list, what each should give, and runs of it
export const getNeeded = () => request("/api/workspace/needed");
export const addNeeded = (fields) => send("/api/workspace/needed", fields);   // {question, expect?, note?}
export const updateNeeded = (item, fields) => send("/api/workspace/needed/update", { id: item.id, version: item.version, ...fields });
export const deleteNeeded = (item) => send("/api/workspace/needed/delete", { id: item.id, version: item.version });
export const confirmNeeded = (item) => send("/api/workspace/needed/confirm", { id: item.id, version: item.version });
export const runNeeded = (repeats) => send("/api/workspace/needed/run", { repeats });

// agent profiles (agent_profiles.py): the team's agents, put forward by one person and confirmed by another; asked through with askQuestion({profile, test})
export const getProfiles = () => request("/api/workspace/profiles");
// published functions (published_functions.py): the list with the limits, one with its history, a test run of the draft and a run of the published version
export const getFunctions = () => request("/api/workspace/functions");
export const getFunction = (id) => request(`/api/workspace/functions/${encodeURIComponent(id)}`);
export const proposeFunction = (fields) => send("/api/workspace/functions", fields);   // functionModel.functionPayload
export const updateFunction = (fields) => send("/api/workspace/functions/update", fields);   // functionModel.editPayload
export const publishFunction = (fn) => send("/api/workspace/functions/confirm", { id: fn.id, version: fn.version });
export const debugFunction = (id) => send("/api/workspace/functions/debug", { id });
export const callFunction = (id) => send("/api/workspace/functions/call", { function: id });
export const getPublishedFunctions = () => request("/api/workspace/functions");   // the functions a profile may grant (the ones published now); profileModel.grantSet
// the skill library and its scripts (skill_library.py): the list, one (a name, or ~name for one's own personal skill), run records; write, edit, confirm, run, decide
export const getSkills = () => request("/api/workspace/skills");
export const getSkillRuns = () => request("/api/workspace/skills/runs");
export const proposeSkill = (fields) => send("/api/workspace/skills", fields);   // skillModel.skillPayload
export const updateSkill = (fields) => send("/api/workspace/skills/update", fields);   // skillModel.editPayload
export const confirmSkill = (skill) => send("/api/workspace/skills/confirm", { id: skill.id, version: skill.version });
export const runSkill = (skill, request) => send("/api/workspace/skills/run", { skill, ...(request ? { request } : {}) });   // by the skill's policy; `request`: an approved record of one's own
export const decideSkillRun = (request, decision, reason = "") => send("/api/workspace/skills/decide", { request, decision, ...(reason ? { reason } : {}) });
export const proposeProfile = (fields) => send("/api/workspace/profiles", fields);   // profileModel.profilePayload
export const updateProfile = (fields) => send("/api/workspace/profiles/update", fields);   // profileModel.editPayload
export const confirmProfile = (profile) => send("/api/workspace/profiles/confirm", { id: profile.id, version: profile.version });
export const importProfileSkill = (body) => send("/api/workspace/profiles/skills", body);   // profileModel.skillImportPayload
export const deleteProfileSkill = (body) => send("/api/workspace/profiles/skills/delete", body);   // profileModel.skillDeletePayload
// agent links (profile_links.py): a confirmed agent published to named people until a day; the token is shown once, and asked through with askQuestion(q, linkModel.linkAskPayload)
export const getProfileLinks = () => request("/api/workspace/profile-links");
export const publishProfileLink = (body) => send("/api/workspace/profile-links", body);   // linkModel.publishPayload, or extendPayload
export const revokeProfileLink = (body) => send("/api/workspace/profile-links/revoke", body);   // linkModel.revokePayload
// case check (case_check.py): the last run, and a new run of a case set against a document's rule items
export const getCaseCheck = (document) => request(`/api/workspace/case-check${document ? `?document=${encodeURIComponent(document)}` : ""}`);
export const runCaseCheck = (payload) => send("/api/workspace/case-check/run", payload);   // {document, cases, records}
// the case drafter (case_drafter.py): the last set the AI drafted, and a new draft (at most 3 model calls; the case check runs on it at once)
export const getCaseSet = (document) => request(`/api/workspace/case-sets${document ? `?document=${encodeURIComponent(document)}` : ""}`);
export const draftCaseSet = (payload) => send("/api/workspace/case-sets/draft", payload);   // {document, records?, clauses?, vocabulary?, states?}: without records, from the clauses alone
/** A past set reopened, by its number (case_drafter.latest with ?id=). */
export const getCaseSetById = (id) => request(`/api/workspace/case-sets?id=${encodeURIComponent(id)}`);
/** The past sets, newest first: counts and names only. */
export const getCaseSetHistory = () => request("/api/workspace/case-sets/history").then((b) => b.sets);
/** What a draft on this document may pick: its clauses, the vocabularies and state maps, and the ones its rule items use. */
export const getCaseChoices = (document) => request(`/api/workspace/case-sets/choices?document=${encodeURIComponent(document)}`);
// a lab's Excel template for drafted sets (case_template.py): the templates, a demo file uploaded, its column mapping changed and confirmed
export const getCaseTemplates = () => request("/api/workspace/case-templates");
export const uploadCaseTemplate = (payload) => send("/api/workspace/case-templates", payload);   // {english_name, name, filename, content_base64}
export const updateCaseTemplate = (payload) => send("/api/workspace/case-templates/update", payload);   // {id, version, sheets}
export const confirmCaseTemplate = (id, version) => send("/api/workspace/case-templates/confirm", { id, version });
export const getChangeReach = (document, cases) => request(`/api/workspace/case-check/change-reach?document=${encodeURIComponent(document)}&cases=${encodeURIComponent(cases)}`);
// the question queue (question_queue.py): the judgement calls to rule on, and a ruling
export const getQuestions = () => request("/api/workspace/questions-queue");
export const ruleQuestion = (payload) => send("/api/workspace/questions-queue/rule", payload);   // {id, basis, option, reason}

export const getAgentInfo = () => request("/api/workspace/agent");
/** The address that downloads the skill folder (a zip) as the signed-in person. */
export const SKILL_HREF = "/api/workspace/agent/skill";
/** The live skill folder: no definition in it, only what it rests on (ids and versions), checked against the standing before every answer; it refuses when one moved. */
export const SKILL_LIVE_HREF = "/api/workspace/agent/skill?mode=live";
/** The confirmed definitions the signed-in person may see, with who confirmed each and on which data, as a CSV (the live standing, not a snapshot). */
export const STANDING_CSV_HREF = "/api/workspace/agent/standing?format=csv";
export const SCHEMA_HREF = "/api/workspace/agent/schema";   // the same confirmed definitions as OWL and SHACL files (zip), schema only
export const getAgentTokens = () => request("/api/users/tokens").then((b) => b.tokens);
export const createAgentToken = (userId, label, scope, days) => send("/api/users/tokens", { user_id: userId, label, scope, days });
export const revokeAgentToken = (id) => send("/api/users/tokens/revoke", { id });

// documents that answer questions once a second person confirmed them (document_answers.py)
/** {available, unavailable?, documents, limits, may_upload, sent_to_model}: the documents this person may read. */
export const getDocuments = () => request("/api/workspace/documents");
/** One document with its passages; 404 when it is not this person's to read. */
export const getDocument = (id) => request(`/api/workspace/documents/${encodeURIComponent(id)}`);
export const uploadDocument = (filename, contentBase64, buildersOnly) => send("/api/workspace/documents/upload", { filename, content_base64: contentBase64, builders_only: buildersOnly });
export const confirmDocument = (id, version) => send("/api/workspace/documents/confirm", { id, version });
export const sendBackDocument = (id, version, reason) => send("/api/workspace/documents/send-back", { id, version, reason });
export const removeDocument = (id, version, reason) => send("/api/workspace/documents/remove", { id, version, reason });
/** {items, questions, catalogue}: the rule items of one document this person may see (rule_items.py). */
export const getRuleItems = (document) => request(`/api/workspace/rule-items?document=${encodeURIComponent(document)}`);
/** The confirmed vocabulary types drafting may use (rule_drafter.vocabularies): [{vocabulary, labels: {en, zh}}]. */
export const getRuleVocabularies = () => request("/api/workspace/rule-items/vocabularies").then((b) => b.vocabularies);
/** The rule drafter (rule_drafter.py): {drafted, covered, dropped, refused, questions, failed, empty, calls, max_calls, model, prompt_version}. At most 3 model calls;
 * every draft checked by the service, kept in this person's name. `vocabulary` and `states` may be left out when the document's items already name them. */
export const draftRuleItems = (document, clauses, vocabulary, states) =>
  send("/api/workspace/rule-items/draft", { document, clauses, ...(vocabulary ? { vocabulary } : {}), ...(states ? { states } : {}) });
/** One rule item put forward (rule_items.propose): {document, passage, quote, suffix, vocabulary, states?, kind, start?, when?, then, links?} or no_form. */
export const proposeRuleItem = (payload) => send("/api/workspace/rule-items", payload);
export const confirmRuleItem = (payload) => send("/api/workspace/rule-items/confirm", payload);   // {id, version, answered}
export const chooseReading = (payload) => send("/api/workspace/rule-items/choose", payload);   // {id, version, reading}
/** The document's latest change, clause by clause, as this person may see it (change_walk.walk). */
export const getChangeWalk = (document) => request(`/api/workspace/change-walk?document=${encodeURIComponent(document)}`);
/** The walk this file would make as the document's next version, worked out on a copy: nothing is written, so the navigation is not told of a change. */
export const previewChangeWalk = (filename, contentBase64, buildersOnly) =>
  request("/api/workspace/change-walk", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ filename, content_base64: contentBase64, builders_only: buildersOnly }) });

/** A file's bytes as base64, which is how the service takes them. */
export async function fileToBase64(file) {
  const bytes = new Uint8Array(await file.arrayBuffer());
  let text = "";
  for (let i = 0; i < bytes.length; i += 0x8000) text += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  return btoa(text);
}

/** {model_ready, running, on_disk, stale}: the service is up, whether a model is configured, and the build it runs (a fingerprint of its code). */
export const getHealth = () => request("/api/ontology/health");
/** Whether the service has a model to call (the AI buttons need one): false when it has no credentials. */
export const getModelReady = () => request("/api/ontology/health").then((b) => Boolean(b.model_ready), () => true);

export const getReportTemplates = () => request("/api/workspace/report-templates");
export const getReportTemplate = (id) => request(`/api/workspace/report-templates/${encodeURIComponent(id)}`);
export const createReportTemplate = (fields) => send("/api/workspace/report-templates", fields);
export const updateReportTemplate = (fields) => send("/api/workspace/report-templates/update", fields);
export const deleteReportTemplate = (id) => send("/api/workspace/report-templates/delete", { id });
export const runReportTemplate = (id) => send("/api/workspace/report-templates/run", { id });

// Memory items (memory_items.py): what this person may read of the team's memory, with their own switch; proposed from their own thread, edited, decided, switched
export const getMemory = () => request("/api/workspace/memory");
export const getMemoryItem = (id) => request(`/api/workspace/memory/${encodeURIComponent(id)}`);
export const proposeMemory = (thread) => send("/api/workspace/memory/propose", { thread });
export const editMemory = (item, fields) => send("/api/workspace/memory/edit", { id: item.id, version: item.version, ...fields });
export const decideMemory = (body) => send("/api/workspace/memory/decide", body);   // memoryModel.decisionPayload
export const setMemorySwitch = (on) => send("/api/workspace/memory/switch", { on });
