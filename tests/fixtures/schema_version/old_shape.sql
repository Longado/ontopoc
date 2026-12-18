-- An old workspace file's shape (before the log chain, custom roles and several later columns), invented rows; never edited: step 1 of schema_version opens it.
CREATE TABLE IF NOT EXISTS dataset (
    id INTEGER PRIMARY KEY, name TEXT NOT NULL, version INTEGER NOT NULL, origin TEXT, file_sha256 TEXT NOT NULL,
    rows_in INTEGER NOT NULL, rows_stored INTEGER NOT NULL, table_name TEXT NOT NULL, imported_at TEXT NOT NULL,
    dropped_json TEXT, who TEXT, mode TEXT, changes_json TEXT, UNIQUE (name, version));
CREATE TABLE IF NOT EXISTS current_dataset (name TEXT PRIMARY KEY, dataset_id INTEGER NOT NULL REFERENCES dataset(id));
CREATE TABLE IF NOT EXISTS "column" (
    dataset_id INTEGER NOT NULL REFERENCES dataset(id), name TEXT NOT NULL, position INTEGER NOT NULL,
    inferred_type TEXT NOT NULL, distinct_count INTEGER NOT NULL, missing_count INTEGER NOT NULL,
    value_counts_json TEXT, PRIMARY KEY (dataset_id, name));
CREATE TABLE IF NOT EXISTS element_state (
    element_id TEXT PRIMARY KEY,
    state TEXT NOT NULL CHECK (state IN ('proposed', 'checked', 'confirmed', 'rejected')),
    evidence_ref TEXT, confirmed_by TEXT, confirmed_at TEXT, version INTEGER NOT NULL, content_json TEXT, anchors_json TEXT);
CREATE TABLE IF NOT EXISTS element_dep (
    element_id TEXT NOT NULL, depends_on TEXT NOT NULL, PRIMARY KEY (element_id, depends_on));
CREATE TABLE IF NOT EXISTS confirmation (
    id INTEGER PRIMARY KEY AUTOINCREMENT, element_id TEXT NOT NULL, confirmed_by TEXT, confirmed_by_user_id INTEGER, proposed_by TEXT,
    confirmed_at TEXT NOT NULL, content_json TEXT, evidence_ref TEXT, dataset_versions_json TEXT, self_confirmed INTEGER NOT NULL DEFAULT 0, snapshot_json TEXT);
CREATE TABLE IF NOT EXISTS type_access (
    type_id TEXT PRIMARY KEY, user_ids_json TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS value_privacy (
    type_id TEXT NOT NULL, column_name TEXT NOT NULL, PRIMARY KEY (type_id, column_name));
CREATE TABLE IF NOT EXISTS row_rule (
    id INTEGER PRIMARY KEY AUTOINCREMENT, type_id TEXT NOT NULL, column_name TEXT NOT NULL, value TEXT NOT NULL, user_ids_json TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS action_record (
    id INTEGER PRIMARY KEY AUTOINCREMENT, action_id TEXT NOT NULL, action_version INTEGER NOT NULL, type_id TEXT NOT NULL, dataset TEXT NOT NULL, dataset_version INTEGER NOT NULL,
    key_json TEXT NOT NULL, before_json TEXT NOT NULL, after_json TEXT NOT NULL, reason TEXT,
    state TEXT NOT NULL CHECK (state IN ('pending', 'approved', 'rejected', 'withdrawn', 'expired', 'needs_look')),
    submitted_by TEXT, submitted_by_user_id INTEGER, submitted_at TEXT NOT NULL, decided_by TEXT, decided_by_user_id INTEGER, decided_at TEXT, note TEXT, why TEXT, new_version INTEGER);
CREATE TABLE IF NOT EXISTS pipeline_version (
    pipeline_id TEXT NOT NULL, version INTEGER NOT NULL, definition_json TEXT NOT NULL, saved_by TEXT, saved_by_user_id INTEGER, saved_at TEXT NOT NULL,
    PRIMARY KEY (pipeline_id, version));
CREATE TABLE IF NOT EXISTS pipeline_run (
    id INTEGER PRIMARY KEY AUTOINCREMENT, pipeline_id TEXT NOT NULL, definition_version INTEGER NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('running', 'success', 'failed', 'cancelled')), who TEXT, who_user_id INTEGER, started_at TEXT NOT NULL, finished_at TEXT,
    duration_ms INTEGER, input_versions_json TEXT, nodes_json TEXT, failures_json TEXT, outputs_json TEXT, error TEXT);
-- the model's part of a pipeline (pipeline_llm): answers kept per node, the answers a person expects for rows, the last count against them
CREATE TABLE IF NOT EXISTS llm_cache (
    pipeline_id TEXT NOT NULL, step_id TEXT NOT NULL, key_hash TEXT NOT NULL, contract TEXT NOT NULL, value_json TEXT NOT NULL, raw_json TEXT, model TEXT, at TEXT NOT NULL,
    PRIMARY KEY (pipeline_id, step_id, key_hash));
CREATE TABLE IF NOT EXISTS llm_label (
    pipeline_id TEXT NOT NULL, step_id TEXT NOT NULL, row_hash TEXT NOT NULL, fields_json TEXT NOT NULL, expected_json TEXT NOT NULL, who TEXT, who_user_id INTEGER, at TEXT NOT NULL,
    PRIMARY KEY (pipeline_id, step_id, row_hash));
CREATE TABLE IF NOT EXISTS llm_review (
    pipeline_id TEXT NOT NULL, step_id TEXT NOT NULL, contract TEXT NOT NULL, total INTEGER NOT NULL, matched INTEGER NOT NULL, min_match INTEGER, who TEXT, who_user_id INTEGER, at TEXT NOT NULL,
    PRIMARY KEY (pipeline_id, step_id));
CREATE TABLE IF NOT EXISTS qa_question (
    id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, asked_by TEXT, question TEXT NOT NULL, asked_at TEXT NOT NULL, status TEXT NOT NULL,
    answer_json TEXT NOT NULL, definitions_json TEXT NOT NULL, dataset_versions_json TEXT NOT NULL, types_json TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS check_result (
    id INTEGER PRIMARY KEY AUTOINCREMENT, element_id TEXT NOT NULL, check_type TEXT NOT NULL, query TEXT NOT NULL,
    rows_checked INTEGER, violations INTEGER, samples_json TEXT, dataset_id INTEGER, null_key_rows INTEGER,
    status TEXT NOT NULL CHECK (status IN ('passed', 'failed', 'error', 'skipped')),
    checked_at TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS log (
    time TEXT NOT NULL, who TEXT NOT NULL, element_id TEXT, change TEXT NOT NULL, before_json TEXT, after_json TEXT);
CREATE TABLE IF NOT EXISTS sign_in_limit (key TEXT PRIMARY KEY, failures INTEGER NOT NULL, since REAL NOT NULL, locked_until REAL NOT NULL, last REAL NOT NULL);
CREATE INDEX IF NOT EXISTS sign_in_limit_last ON sign_in_limit(last);
CREATE TABLE IF NOT EXISTS user (
    id INTEGER PRIMARY KEY, username TEXT NOT NULL UNIQUE COLLATE NOCASE, display_name TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('viewer', 'builder', 'admin')), password_hash TEXT, disabled INTEGER NOT NULL DEFAULT 0,
    must_change INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL, last_login_at TEXT, provider TEXT NOT NULL DEFAULT 'local');
CREATE TABLE IF NOT EXISTS session (
    token_hash TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES user(id), created_at TEXT NOT NULL, last_seen_at TEXT NOT NULL,
    expires_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS setting (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS api_token (
    id INTEGER PRIMARY KEY, token_hash TEXT NOT NULL UNIQUE, user_id INTEGER NOT NULL REFERENCES user(id), label TEXT NOT NULL,
    created_at TEXT NOT NULL, last_used_at TEXT, revoked_at TEXT);
INSERT INTO dataset(id, name, version, origin, file_sha256, rows_in, rows_stored, table_name, imported_at) VALUES (1, 'orders', 1, 'upload', 'aa11', 3, 3, 'orders_v1', '2026-01-02T00:00:00+00:00');
CREATE TABLE orders_v1 (id TEXT, amount TEXT);
INSERT INTO orders_v1 VALUES ('o1', '10'), ('o2', '20'), ('o3', '30');
INSERT INTO element_state(element_id, state, version) VALUES ('type:Order', 'confirmed', 1), ('type:Item', 'proposed', 1);
INSERT INTO user(id, username, display_name, role, password_hash, created_at) VALUES (1, 'ada', 'Ada', 'admin', 'x', '2026-01-01T00:00:00+00:00');
INSERT INTO log(time, who, element_id, change, before_json, after_json) VALUES ('2026-01-02T00:00:00+00:00', 'Ada', 'dataset:orders', 'imported', NULL, '{}'), ('2026-01-03T00:00:00+00:00', 'Ada', 'type:Order', 'confirmed', NULL, '{}');
