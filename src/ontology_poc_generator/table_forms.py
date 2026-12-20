"""The text of every CREATE TABLE this repo has shipped, by table (scripts/harvest_table_history.py writes this file; do not edit it by hand).

127 forms of 90 tables, read from 270 first-parent commits of main and the working tree. See workspace_backup."""
FORMS = {
    'action_batch': [
        "CREATE TABLE IF NOT EXISTS action_batch ( id INTEGER PRIMARY KEY AUTOINCREMENT, action_id TEXT NOT NULL, action_version INTEGER NOT NULL, type_id TEXT NOT NULL, op TEXT NOT NULL, mode TEXT NOT NULL CHECK (mode IN ('all', 'each')), set_json TEXT NOT NULL, set_versions_json TEXT NOT NULL, dataset TEXT NOT NULL, dataset_version INTEGER NOT NULL, params_json TEXT NOT NULL, reason TEXT, count INTEGER NOT NULL, skipped_json TEXT NOT NULL, state TEXT NOT NULL CHECK (state IN ('pending', 'approved', 'rejected', 'withdrawn', 'expired', 'needs_look')), submitted_by TEXT, submitted_by_user_id INTEGER, submitted_at TEXT NOT NULL, token_id INTEGER, decided_by TEXT, decided_by_user_id INTEGER, decided_at TEXT, note TEXT, why TEXT, new_version INTEGER, undo_of INTEGER, idempotency_key TEXT, request_hash TEXT)",
    ],
    'action_notify': [
        'CREATE TABLE IF NOT EXISTS action_notify (action_id TEXT PRIMARY KEY, spec_json TEXT NOT NULL)',
    ],
    'action_record': [
        "CREATE TABLE IF NOT EXISTS action_record ( id INTEGER PRIMARY KEY AUTOINCREMENT, action_id TEXT NOT NULL, action_version INTEGER NOT NULL, type_id TEXT NOT NULL, dataset TEXT NOT NULL, dataset_version INTEGER NOT NULL, key_json TEXT NOT NULL, before_json TEXT NOT NULL, after_json TEXT NOT NULL, reason TEXT, state TEXT NOT NULL CHECK (state IN ('pending', 'approved', 'rejected', 'withdrawn', 'expired', 'needs_look')), submitted_by TEXT, submitted_by_user_id INTEGER, submitted_at TEXT NOT NULL, decided_by TEXT, decided_by_user_id INTEGER, decided_at TEXT, note TEXT, why TEXT, new_version INTEGER)",
        "CREATE TABLE IF NOT EXISTS action_record ( id INTEGER PRIMARY KEY AUTOINCREMENT, action_id TEXT NOT NULL, action_version INTEGER NOT NULL, type_id TEXT NOT NULL, dataset TEXT NOT NULL, dataset_version INTEGER NOT NULL, key_json TEXT NOT NULL, before_json TEXT NOT NULL, after_json TEXT NOT NULL, reason TEXT, state TEXT NOT NULL CHECK (state IN ('pending', 'approved', 'rejected', 'withdrawn', 'expired', 'needs_look')), submitted_by TEXT, submitted_by_user_id INTEGER, submitted_at TEXT NOT NULL, decided_by TEXT, decided_by_user_id INTEGER, decided_at TEXT, note TEXT, why TEXT, new_version INTEGER, undo_of INTEGER)",
        "CREATE TABLE IF NOT EXISTS action_record ( id INTEGER PRIMARY KEY AUTOINCREMENT, action_id TEXT NOT NULL, action_version INTEGER NOT NULL, type_id TEXT NOT NULL, dataset TEXT NOT NULL, dataset_version INTEGER NOT NULL, key_json TEXT NOT NULL, before_json TEXT NOT NULL, after_json TEXT NOT NULL, reason TEXT, state TEXT NOT NULL CHECK (state IN ('pending', 'approved', 'rejected', 'withdrawn', 'expired', 'needs_look')), submitted_by TEXT, submitted_by_user_id INTEGER, submitted_at TEXT NOT NULL, decided_by TEXT, decided_by_user_id INTEGER, decided_at TEXT, note TEXT, why TEXT, new_version INTEGER, undo_of INTEGER, op TEXT)",
        "CREATE TABLE IF NOT EXISTS action_record ( id INTEGER PRIMARY KEY AUTOINCREMENT, action_id TEXT NOT NULL, action_version INTEGER NOT NULL, type_id TEXT NOT NULL, dataset TEXT NOT NULL, dataset_version INTEGER NOT NULL, key_json TEXT NOT NULL, before_json TEXT NOT NULL, after_json TEXT NOT NULL, reason TEXT, state TEXT NOT NULL CHECK (state IN ('pending', 'approved', 'rejected', 'withdrawn', 'expired', 'needs_look')), submitted_by TEXT, submitted_by_user_id INTEGER, submitted_at TEXT NOT NULL, decided_by TEXT, decided_by_user_id INTEGER, decided_at TEXT, note TEXT, why TEXT, new_version INTEGER, undo_of INTEGER, op TEXT, steps_json TEXT)",
    ],
    'agent_request': [
        "CREATE TABLE IF NOT EXISTS agent_request ( id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL, op TEXT NOT NULL CHECK (op IN ('submit', 'undo')), token_id INTEGER, token_label TEXT, user_id INTEGER, who TEXT, profile TEXT, profile_name TEXT, profile_version INTEGER, action TEXT, action_id TEXT, type_id TEXT, inputs_json TEXT NOT NULL, outcome TEXT NOT NULL CHECK (outcome IN ('waiting', 'refused')), code TEXT, reason TEXT, status INTEGER, record_id INTEGER)",
        "CREATE TABLE IF NOT EXISTS agent_request ( id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL, op TEXT NOT NULL CHECK (op IN ('submit', 'undo')), token_id INTEGER, token_label TEXT, user_id INTEGER, who TEXT, profile TEXT, profile_name TEXT, profile_version INTEGER, action TEXT, action_id TEXT, type_id TEXT, inputs_json TEXT NOT NULL, outcome TEXT NOT NULL CHECK (outcome IN ('waiting', 'refused', 'replayed')), code TEXT, reason TEXT, status INTEGER, record_id INTEGER)",
        "CREATE TABLE IF NOT EXISTS agent_request ( id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL, token_id INTEGER, token_label TEXT, user_id INTEGER, who TEXT, profile TEXT, profile_name TEXT, profile_version INTEGER, action TEXT, action_id TEXT, type_id TEXT, inputs_json TEXT NOT NULL, outcome TEXT NOT NULL CHECK (outcome IN ('waiting', 'refused')), code TEXT, reason TEXT, status INTEGER, record_id INTEGER)",
    ],
    'ai_value': [
        'CREATE TABLE IF NOT EXISTS ai_value ( element_id TEXT NOT NULL, dataset_id INTEGER NOT NULL REFERENCES dataset(id), row_id INTEGER NOT NULL, contract TEXT NOT NULL, status TEXT NOT NULL, value_json TEXT, message TEXT, agent TEXT NOT NULL, prompt_version TEXT NOT NULL, model TEXT, at TEXT NOT NULL, PRIMARY KEY (element_id, dataset_id, row_id))',
        'CREATE TABLE IF NOT EXISTS ai_value ( element_id TEXT NOT NULL, dataset_id INTEGER NOT NULL REFERENCES dataset(id), row_id INTEGER NOT NULL, contract TEXT NOT NULL, status TEXT NOT NULL, value_json TEXT, message TEXT, agent TEXT NOT NULL, prompt_version TEXT NOT NULL, model TEXT, at TEXT NOT NULL, tries INTEGER NOT NULL DEFAULT 1, PRIMARY KEY (element_id, dataset_id, row_id))',
    ],
    'api_token': [
        'CREATE TABLE IF NOT EXISTS api_token ( id INTEGER PRIMARY KEY, token_hash TEXT NOT NULL UNIQUE, user_id INTEGER NOT NULL REFERENCES user(id), label TEXT NOT NULL, created_at TEXT NOT NULL, last_used_at TEXT, revoked_at TEXT)',
        'CREATE TABLE IF NOT EXISTS api_token ( id INTEGER PRIMARY KEY, token_hash TEXT NOT NULL UNIQUE, user_id INTEGER NOT NULL REFERENCES user(id), label TEXT NOT NULL, created_at TEXT NOT NULL, last_used_at TEXT, revoked_at TEXT, scope TEXT, expires_at TEXT)',
    ],
    'app_page': [
        'CREATE TABLE IF NOT EXISTS app_page ( id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, owner_id INTEGER NOT NULL, owner TEXT NOT NULL, spec_json TEXT NOT NULL, scope TEXT NOT NULL, visible_to_json TEXT NOT NULL, expires_at TEXT, version INTEGER NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL)',
    ],
    'ask_budget': [
        'CREATE TABLE IF NOT EXISTS ask_budget (who TEXT NOT NULL, at REAL NOT NULL)',
    ],
    'ask_schedule': [
        "CREATE TABLE IF NOT EXISTS ask_schedule ( id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, kind TEXT NOT NULL CHECK (kind IN ('question', 'board')), target_id INTEGER NOT NULL, cadence TEXT NOT NULL CHECK (cadence IN ('hourly', 'daily', 'weekly')), minute INTEGER, hour INTEGER, weekday INTEGER, tz TEXT NOT NULL, channel TEXT NOT NULL CHECK (channel IN ('in_app', 'email', 'both')), paused INTEGER NOT NULL DEFAULT 0, last_slot TEXT, owner_id INTEGER, owner TEXT NOT NULL, version INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL, updated_at TEXT NOT NULL)",
    ],
    'ask_schedule_read': [
        'CREATE TABLE IF NOT EXISTS ask_schedule_read ( notice_id INTEGER PRIMARY KEY, schedule_id INTEGER NOT NULL, user_id INTEGER NOT NULL, reads_json TEXT NOT NULL)',
    ],
    'ask_schedule_sub': [
        'CREATE TABLE IF NOT EXISTS ask_schedule_sub ( schedule_id INTEGER NOT NULL, user_id INTEGER NOT NULL, by_user_id INTEGER, at TEXT NOT NULL, PRIMARY KEY (schedule_id, user_id))',
    ],
    'ask_task': [
        'CREATE TABLE IF NOT EXISTS ask_task ( id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, who TEXT, question TEXT NOT NULL, phase TEXT NOT NULL, done INTEGER NOT NULL DEFAULT 0, current INTEGER, started_at TEXT NOT NULL, ended_at TEXT, question_id INTEGER, error TEXT, access_json TEXT NOT NULL)',
        'CREATE TABLE IF NOT EXISTS ask_task ( id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, who TEXT, question TEXT NOT NULL, state TEXT NOT NULL, done INTEGER NOT NULL DEFAULT 0, current INTEGER, started_at TEXT NOT NULL, ended_at TEXT, question_id INTEGER, error TEXT, access_json TEXT NOT NULL)',
    ],
    'asset_editors': [
        'CREATE TABLE IF NOT EXISTS asset_editors ( kind TEXT NOT NULL, asset_id TEXT NOT NULL, owner_id INTEGER, people_json TEXT, roles_json TEXT, version INTEGER NOT NULL DEFAULT 1, updated_by TEXT, updated_at TEXT, PRIMARY KEY (kind, asset_id))',
    ],
    'assistant_turn': [
        'CREATE TABLE IF NOT EXISTS assistant_turn ( id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, mode TEXT NOT NULL, message TEXT NOT NULL, scope_json TEXT NOT NULL, at TEXT NOT NULL, card_json TEXT NOT NULL, named_json TEXT NOT NULL, outcome_json TEXT)',
    ],
    'case_check_run': [
        'CREATE TABLE IF NOT EXISTS case_check_run ( id INTEGER PRIMARY KEY AUTOINCREMENT, document TEXT NOT NULL, cases TEXT NOT NULL, cases_version INTEGER NOT NULL, records TEXT NOT NULL, records_version INTEGER NOT NULL, grammar TEXT NOT NULL, run_by TEXT, run_by_user_id INTEGER, run_at TEXT NOT NULL, result_json TEXT NOT NULL)',
    ],
    'case_draft_set': [
        'CREATE TABLE IF NOT EXISTS case_draft_set ( id INTEGER PRIMARY KEY AUTOINCREMENT, document TEXT NOT NULL, dataset TEXT, dataset_version INTEGER, model TEXT, prompt_version TEXT NOT NULL, level TEXT NOT NULL, by_name TEXT, by_user_id INTEGER, at TEXT NOT NULL, set_json TEXT NOT NULL)',
    ],
    'case_template_file': [
        'CREATE TABLE IF NOT EXISTS case_template_file (sha256 TEXT PRIMARY KEY, filename TEXT NOT NULL, data BLOB NOT NULL, at TEXT NOT NULL)',
    ],
    'check_result': [
        "CREATE TABLE IF NOT EXISTS check_result ( id INTEGER PRIMARY KEY AUTOINCREMENT, element_id TEXT NOT NULL, check_type TEXT NOT NULL, query TEXT NOT NULL, rows_checked INTEGER, violations INTEGER, samples_json TEXT, dataset_id INTEGER, null_key_rows INTEGER, status TEXT NOT NULL CHECK (status IN ('passed', 'failed', 'error', 'skipped')), checked_at TEXT NOT NULL DEFAULT '')",
        "CREATE TABLE IF NOT EXISTS check_result ( id INTEGER PRIMARY KEY, element_id TEXT NOT NULL, check_type TEXT NOT NULL, query TEXT NOT NULL, rows_checked INTEGER, violations INTEGER, samples_json TEXT, dataset_id INTEGER, null_key_rows INTEGER, status TEXT NOT NULL CHECK (status IN ('passed', 'failed', 'error', 'skipped')), checked_at TEXT NOT NULL DEFAULT '')",
    ],
    'checked_number': [
        'CREATE TABLE IF NOT EXISTS checked_number ( id INTEGER PRIMARY KEY AUTOINCREMENT, dashboard_id INTEGER, component_id TEXT, component_json TEXT, question_id INTEGER, trusted REAL NOT NULL, computed REAL NOT NULL, note TEXT NOT NULL, by_user_id INTEGER, by_name TEXT NOT NULL, at TEXT NOT NULL, datasets_json TEXT NOT NULL, definitions_json TEXT NOT NULL)',
    ],
    'column': [
        'CREATE TABLE IF NOT EXISTS "column" ( dataset_id INTEGER NOT NULL REFERENCES dataset(id), name TEXT NOT NULL, position INTEGER NOT NULL, inferred_type TEXT NOT NULL, distinct_count INTEGER NOT NULL, missing_count INTEGER NOT NULL, value_counts_json TEXT, PRIMARY KEY (dataset_id, name))',
    ],
    'column_access': [
        'CREATE TABLE IF NOT EXISTS column_access ( type_id TEXT NOT NULL, column_name TEXT NOT NULL, user_ids_json TEXT NOT NULL, PRIMARY KEY (type_id, column_name))',
    ],
    'column_fan': [
        'CREATE TABLE IF NOT EXISTS column_fan ( dataset_id INTEGER NOT NULL REFERENCES dataset(id), column_name TEXT NOT NULL, PRIMARY KEY (dataset_id, column_name))',
        'CREATE TABLE IF NOT EXISTS column_fan ( dataset_id INTEGER NOT NULL REFERENCES dataset(id), column_name TEXT NOT NULL, origin TEXT, PRIMARY KEY (dataset_id, column_name))',
    ],
    'column_fan_measured': [
        'CREATE TABLE IF NOT EXISTS column_fan_measured (dataset_id INTEGER PRIMARY KEY REFERENCES dataset(id))',
    ],
    'column_fan_side': [
        'CREATE TABLE IF NOT EXISTS column_fan_side ( dataset_id INTEGER NOT NULL REFERENCES dataset(id), column_name TEXT NOT NULL, side TEXT NOT NULL, measured INTEGER NOT NULL, PRIMARY KEY (dataset_id, column_name, side))',
    ],
    'column_mark': [
        "CREATE TABLE IF NOT EXISTS column_mark ( dataset_id INTEGER NOT NULL REFERENCES dataset(id), column_name TEXT NOT NULL, mark TEXT NOT NULL CHECK (mark IN ('unsent', 'ai')), PRIMARY KEY (dataset_id, column_name, mark))",
    ],
    'confirmation': [
        'CREATE TABLE IF NOT EXISTS confirmation ( id INTEGER PRIMARY KEY AUTOINCREMENT, element_id TEXT NOT NULL, confirmed_by TEXT, confirmed_by_user_id INTEGER, proposed_by TEXT, confirmed_at TEXT NOT NULL, content_json TEXT, evidence_ref TEXT, dataset_versions_json TEXT, self_confirmed INTEGER NOT NULL DEFAULT 0)',
        'CREATE TABLE IF NOT EXISTS confirmation ( id INTEGER PRIMARY KEY AUTOINCREMENT, element_id TEXT NOT NULL, confirmed_by TEXT, confirmed_by_user_id INTEGER, proposed_by TEXT, confirmed_at TEXT NOT NULL, content_json TEXT, evidence_ref TEXT, dataset_versions_json TEXT, self_confirmed INTEGER NOT NULL DEFAULT 0, snapshot_json TEXT)',
    ],
    'current_dataset': [
        'CREATE TABLE IF NOT EXISTS current_dataset (name TEXT PRIMARY KEY, dataset_id INTEGER NOT NULL REFERENCES dataset(id))',
    ],
    'dashboard': [
        'CREATE TABLE IF NOT EXISTS dashboard ( id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, owner_id INTEGER NOT NULL, owner TEXT NOT NULL, spec_json TEXT NOT NULL, scope TEXT NOT NULL, visible_to_json TEXT NOT NULL, expires_at TEXT, refresh_seconds INTEGER NOT NULL, version INTEGER NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL)',
    ],
    'dashboard_last': [
        'CREATE TABLE IF NOT EXISTS dashboard_last ( dashboard_id INTEGER NOT NULL, component_id TEXT NOT NULL, reader INTEGER NOT NULL, picks TEXT NOT NULL, result_json TEXT NOT NULL, at TEXT NOT NULL, PRIMARY KEY (dashboard_id, component_id, reader, picks))',
    ],
    'data_source': [
        "CREATE TABLE IF NOT EXISTS data_source ( id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL UNIQUE, kind TEXT NOT NULL CHECK (kind IN ('postgresql', 'mysql')), host TEXT NOT NULL, port INTEGER NOT NULL, database TEXT NOT NULL, username TEXT NOT NULL, secret TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'untested' CHECK (status IN ('untested', 'ok', 'failed')), status_at TEXT, status_note TEXT, can_write INTEGER, write_note TEXT, created_by TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL)",
        "CREATE TABLE IF NOT EXISTS data_source ( id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL UNIQUE, kind TEXT NOT NULL CHECK (kind IN ('postgresql', 'mysql')), host TEXT NOT NULL, port INTEGER NOT NULL, database TEXT NOT NULL, username TEXT NOT NULL, secret TEXT NOT NULL, tls TEXT NOT NULL DEFAULT 'required', ca_pem TEXT, status TEXT NOT NULL DEFAULT 'untested' CHECK (status IN ('untested', 'ok', 'failed')), status_at TEXT, status_note TEXT, can_write INTEGER, write_note TEXT, created_by TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL)",
        "CREATE TABLE IF NOT EXISTS data_source ( id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL UNIQUE, kind TEXT NOT NULL CHECK (kind IN ('postgresql', 'mysql')), host TEXT NOT NULL, port INTEGER NOT NULL, database TEXT NOT NULL, username TEXT NOT NULL, secret TEXT NOT NULL, tls TEXT NOT NULL DEFAULT 'required', status TEXT NOT NULL DEFAULT 'untested' CHECK (status IN ('untested', 'ok', 'failed')), status_at TEXT, status_note TEXT, can_write INTEGER, write_note TEXT, created_by TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL)",
        "CREATE TABLE IF NOT EXISTS data_source ( id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL UNIQUE, kind TEXT NOT NULL CHECK (kind IN ('postgresql', 'mysql', 'rest')), host TEXT NOT NULL, port INTEGER NOT NULL, database TEXT NOT NULL, username TEXT NOT NULL, secret TEXT NOT NULL, tls TEXT NOT NULL DEFAULT 'required', ca_pem TEXT, status TEXT NOT NULL DEFAULT 'untested' CHECK (status IN ('untested', 'ok', 'failed')), status_at TEXT, status_note TEXT, can_write INTEGER, write_note TEXT, created_by TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL, rest_json TEXT)",
        "CREATE TABLE IF NOT EXISTS data_source ( id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL UNIQUE, kind TEXT NOT NULL CHECK (kind IN ('postgresql', 'mysql', 'rest', 'sqlserver')), host TEXT NOT NULL, port INTEGER NOT NULL, database TEXT NOT NULL, username TEXT NOT NULL, secret TEXT NOT NULL, tls TEXT NOT NULL DEFAULT 'required', ca_pem TEXT, status TEXT NOT NULL DEFAULT 'untested' CHECK (status IN ('untested', 'ok', 'failed')), status_at TEXT, status_note TEXT, can_write INTEGER, write_note TEXT, created_by TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL, rest_json TEXT)",
    ],
    'dataset': [
        'CREATE TABLE IF NOT EXISTS dataset ( id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, version INTEGER NOT NULL, origin TEXT, file_sha256 TEXT NOT NULL, rows_in INTEGER NOT NULL, rows_stored INTEGER NOT NULL, table_name TEXT NOT NULL, imported_at TEXT NOT NULL, dropped_json TEXT, who TEXT, mode TEXT, changes_json TEXT, UNIQUE (name, version))',
        'CREATE TABLE IF NOT EXISTS dataset ( id INTEGER PRIMARY KEY, name TEXT NOT NULL, version INTEGER NOT NULL, origin TEXT, file_sha256 TEXT NOT NULL, rows_in INTEGER NOT NULL, rows_stored INTEGER NOT NULL, table_name TEXT NOT NULL, imported_at TEXT NOT NULL, dropped_json TEXT, UNIQUE (name, version))',
        'CREATE TABLE IF NOT EXISTS dataset ( id INTEGER PRIMARY KEY, name TEXT NOT NULL, version INTEGER NOT NULL, origin TEXT, file_sha256 TEXT NOT NULL, rows_in INTEGER NOT NULL, rows_stored INTEGER NOT NULL, table_name TEXT NOT NULL, imported_at TEXT NOT NULL, dropped_json TEXT, who TEXT, mode TEXT, changes_json TEXT, UNIQUE (name, version))',
    ],
    'demo_guest': [
        'CREATE TABLE IF NOT EXISTS demo_guest (user_id INTEGER PRIMARY KEY, client TEXT NOT NULL, at REAL NOT NULL)',
    ],
    'doc_clause_change': [
        'CREATE TABLE IF NOT EXISTS doc_clause_change ( id INTEGER PRIMARY KEY AUTOINCREMENT, document TEXT NOT NULL, version INTEGER NOT NULL, from_n INTEGER, to_n INTEGER, kind TEXT NOT NULL, old_label TEXT, old_text TEXT, new_label TEXT, new_text TEXT, approved_by TEXT, approved_by_user_id INTEGER, approved_at TEXT NOT NULL)',
    ],
    'doc_figure': [
        'CREATE TABLE IF NOT EXISTS doc_figure ( element_id TEXT NOT NULL, figure TEXT NOT NULL, position INTEGER NOT NULL, paragraph INTEGER, mime TEXT NOT NULL, size INTEGER NOT NULL, sha256 TEXT NOT NULL, data BLOB NOT NULL, PRIMARY KEY (element_id, figure))',
    ],
    'doc_passage': [
        'CREATE TABLE IF NOT EXISTS doc_passage ( id INTEGER PRIMARY KEY AUTOINCREMENT, element_id TEXT NOT NULL, position INTEGER NOT NULL, paragraph INTEGER NOT NULL, part INTEGER NOT NULL, text TEXT NOT NULL)',
    ],
    'doc_passage_kept': [
        'CREATE TABLE IF NOT EXISTS doc_passage_kept ( element_id TEXT NOT NULL, sha256 TEXT NOT NULL, n INTEGER NOT NULL, position INTEGER NOT NULL, paragraph INTEGER NOT NULL, part INTEGER NOT NULL, text TEXT NOT NULL, PRIMARY KEY (element_id, sha256, position))',
    ],
    'doc_removed': [
        'CREATE TABLE IF NOT EXISTS doc_removed (element_id TEXT PRIMARY KEY, name TEXT NOT NULL, removed_by TEXT, removed_at TEXT NOT NULL, reason TEXT NOT NULL)',
    ],
    'draft_receipt': [
        'CREATE TABLE IF NOT EXISTS draft_receipt (id TEXT PRIMARY KEY, who TEXT NOT NULL, kind TEXT NOT NULL, target TEXT, fingerprint_json TEXT NOT NULL, expires REAL NOT NULL)',
    ],
    'element_dep': [
        'CREATE TABLE IF NOT EXISTS element_dep ( element_id TEXT NOT NULL, depends_on TEXT NOT NULL, PRIMARY KEY (element_id, depends_on))',
    ],
    'element_state': [
        "CREATE TABLE IF NOT EXISTS element_state ( element_id TEXT PRIMARY KEY, state TEXT NOT NULL CHECK (state IN ('proposed', 'checked', 'confirmed', 'needs_look', 'rejected')), evidence_ref TEXT, confirmed_by TEXT, confirmed_at TEXT, version INTEGER NOT NULL, content_json TEXT, anchors_json TEXT)",
        "CREATE TABLE IF NOT EXISTS element_state ( element_id TEXT PRIMARY KEY, state TEXT NOT NULL CHECK (state IN ('proposed', 'checked', 'confirmed', 'rejected')), evidence_ref TEXT, confirmed_by TEXT, confirmed_at TEXT, version INTEGER NOT NULL, content_json TEXT, anchors_json TEXT)",
    ],
    'fan_copy': [
        'CREATE TABLE IF NOT EXISTS fan_copy ( dataset_id INTEGER NOT NULL REFERENCES dataset(id), side TEXT NOT NULL, n INTEGER NOT NULL, source TEXT NOT NULL, PRIMARY KEY (dataset_id, side, n))',
    ],
    'function_ask_call': [
        "CREATE TABLE IF NOT EXISTS function_ask_call (id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL, user_id INTEGER, who TEXT, token_id INTEGER, token_label TEXT, profile TEXT, profile_version INTEGER, function TEXT, function_version INTEGER, inputs_json TEXT, outcome TEXT NOT NULL CHECK (outcome IN ('ok', 'refused', 'failed')), code TEXT, rows_out INTEGER, bytes INTEGER NOT NULL DEFAULT 0, run_id INTEGER, ms INTEGER)",
    ],
    'function_run': [
        "CREATE TABLE IF NOT EXISTS function_run (id INTEGER PRIMARY KEY AUTOINCREMENT, function_id TEXT NOT NULL, kind TEXT NOT NULL CHECK (kind IN ('debug', 'call', 'rerun')), function_version INTEGER, definition_json TEXT NOT NULL, code_sha256 TEXT NOT NULL, step_sha256 TEXT NOT NULL, inputs_json TEXT NOT NULL, viewer TEXT, viewer_user_id INTEGER, token_id INTEGER, profile TEXT, at TEXT NOT NULL, ms INTEGER NOT NULL, model_calls INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL CHECK (status IN ('ok', 'failed')), rows_out INTEGER, output_sha256 TEXT, model_written INTEGER NOT NULL DEFAULT 0, sandbox_json TEXT, error TEXT, rerun_of INTEGER, identical INTEGER)",
        "CREATE TABLE IF NOT EXISTS function_run (id INTEGER PRIMARY KEY AUTOINCREMENT, function_id TEXT NOT NULL, kind TEXT NOT NULL CHECK (kind IN ('debug', 'call', 'rerun')), function_version INTEGER, definition_json TEXT NOT NULL, code_sha256 TEXT NOT NULL, step_sha256 TEXT NOT NULL, inputs_json TEXT NOT NULL, viewer TEXT, viewer_user_id INTEGER, token_id INTEGER, profile TEXT, at TEXT NOT NULL, ms INTEGER NOT NULL, model_calls INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL CHECK (status IN ('ok', 'failed')), rows_out INTEGER, output_sha256 TEXT, model_written INTEGER NOT NULL DEFAULT 0, sandbox_json TEXT, error TEXT, rerun_of INTEGER, identical INTEGER, trace_json TEXT)",
    ],
    'llm_cache': [
        'CREATE TABLE IF NOT EXISTS llm_cache ( pipeline_id TEXT NOT NULL, step_id TEXT NOT NULL, key_hash TEXT NOT NULL, contract TEXT NOT NULL, value_json TEXT NOT NULL, raw_json TEXT, model TEXT, at TEXT NOT NULL, PRIMARY KEY (pipeline_id, step_id, key_hash))',
    ],
    'llm_label': [
        'CREATE TABLE IF NOT EXISTS llm_label ( pipeline_id TEXT NOT NULL, step_id TEXT NOT NULL, row_hash TEXT NOT NULL, fields_json TEXT NOT NULL, expected_json TEXT NOT NULL, who TEXT, who_user_id INTEGER, at TEXT NOT NULL, PRIMARY KEY (pipeline_id, step_id, row_hash))',
    ],
    'llm_review': [
        'CREATE TABLE IF NOT EXISTS llm_review ( pipeline_id TEXT NOT NULL, step_id TEXT NOT NULL, contract TEXT NOT NULL, total INTEGER NOT NULL, matched INTEGER NOT NULL, min_match INTEGER, who TEXT, who_user_id INTEGER, at TEXT NOT NULL, PRIMARY KEY (pipeline_id, step_id))',
        'CREATE TABLE IF NOT EXISTS llm_review ( pipeline_id TEXT NOT NULL, step_id TEXT NOT NULL, contract TEXT NOT NULL, total INTEGER NOT NULL, matched INTEGER NOT NULL, min_match INTEGER, who TEXT, who_user_id INTEGER, at TEXT NOT NULL, distinct_rows INTEGER, detail_json TEXT, PRIMARY KEY (pipeline_id, step_id))',
    ],
    'log': [
        'CREATE TABLE IF NOT EXISTS log ( time TEXT NOT NULL, who TEXT NOT NULL, element_id TEXT, change TEXT NOT NULL, before_json TEXT, after_json TEXT)',
    ],
    'memory_item': [
        "CREATE TABLE IF NOT EXISTS memory_item (id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, about TEXT NOT NULL, text TEXT NOT NULL, by_model INTEGER NOT NULL, about_by_model INTEGER NOT NULL DEFAULT 1, text_author_id INTEGER, about_author_id INTEGER, state TEXT NOT NULL CHECK (state IN ('candidate', 'confirmed', 'conflict', 'rejected', 'superseded')), version INTEGER NOT NULL, proposer_id INTEGER, proposer TEXT, proposed_at TEXT NOT NULL, editors_json TEXT NOT NULL, source_json TEXT NOT NULL, confirmed_by TEXT, confirmed_by_id INTEGER, confirmed_at TEXT, against_json TEXT, conflicts_with INTEGER, updated_at TEXT NOT NULL)",
        "CREATE TABLE IF NOT EXISTS memory_item (id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, about TEXT NOT NULL, text TEXT NOT NULL, by_model INTEGER NOT NULL, about_by_model INTEGER NOT NULL DEFAULT 1,state TEXT NOT NULL CHECK (state IN ('candidate', 'confirmed', 'conflict', 'rejected', 'superseded')), version INTEGER NOT NULL, proposer_id INTEGER, proposer TEXT, proposed_at TEXT NOT NULL, editors_json TEXT NOT NULL, source_json TEXT NOT NULL, confirmed_by TEXT, confirmed_by_id INTEGER, confirmed_at TEXT, against_json TEXT, conflicts_with INTEGER, updated_at TEXT NOT NULL)",
        "CREATE TABLE IF NOT EXISTS memory_item (id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, about TEXT NOT NULL, text TEXT NOT NULL, by_model INTEGER NOT NULL, about_by_model INTEGER NOT NULL DEFAULT 1,state TEXT NOT NULL CHECK (state IN ('candidate', 'confirmed', 'conflict', 'rejected', 'superseded')), version INTEGER NOT NULL, proposer_id INTEGER, proposer TEXT, proposed_at TEXT NOT NULL, editors_json TEXT NOT NULL, source_json TEXT NOT NULL, confirmed_by TEXT, confirmed_by_id INTEGER, confirmed_at TEXT, against_json TEXT, conflicts_with INTEGER, updated_at TEXT NOT NULL, named_known_json TEXT NOT NULL DEFAULT '[]')",
        "CREATE TABLE IF NOT EXISTS memory_item (id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, about TEXT NOT NULL, text TEXT NOT NULL, by_model INTEGER NOT NULL, about_by_model INTEGER NOT NULL DEFAULT 1,state TEXT NOT NULL CHECK (state IN ('candidate', 'confirmed', 'conflict', 'rejected', 'superseded')), version INTEGER NOT NULL, proposer_id INTEGER, proposer TEXT, proposed_at TEXT NOT NULL, editors_json TEXT NOT NULL, source_json TEXT NOT NULL, confirmed_by TEXT, confirmed_by_id INTEGER, confirmed_at TEXT, against_json TEXT, conflicts_with INTEGER, updated_at TEXT NOT NULL, named_known_json TEXT)",
        "CREATE TABLE IF NOT EXISTS memory_item (id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, about TEXT NOT NULL, text TEXT NOT NULL, by_model INTEGER NOT NULL, state TEXT NOT NULL CHECK (state IN ('candidate', 'confirmed', 'conflict', 'rejected', 'superseded')), version INTEGER NOT NULL, proposer_id INTEGER, proposer TEXT, proposed_at TEXT NOT NULL, editors_json TEXT NOT NULL, source_json TEXT NOT NULL, confirmed_by TEXT, confirmed_by_id INTEGER, confirmed_at TEXT, against_json TEXT, conflicts_with INTEGER, updated_at TEXT NOT NULL)",
    ],
    'memory_log': [
        'CREATE TABLE IF NOT EXISTS memory_log (id INTEGER PRIMARY KEY AUTOINCREMENT, item_id INTEGER NOT NULL, at TEXT NOT NULL, by_name TEXT NOT NULL, by_id INTEGER, action TEXT NOT NULL, version INTEGER NOT NULL, before_json TEXT, after_json TEXT)',
    ],
    'memory_setting': [
        'CREATE TABLE IF NOT EXISTS memory_setting (user_id INTEGER PRIMARY KEY, enabled INTEGER NOT NULL)',
    ],
    'model_hold': [
        'CREATE TABLE IF NOT EXISTS model_hold (id INTEGER PRIMARY KEY AUTOINCREMENT, month TEXT NOT NULL, tokens INTEGER NOT NULL, at TEXT NOT NULL)',
        'CREATE TABLE IF NOT EXISTS model_hold (id INTEGER PRIMARY KEY AUTOINCREMENT, month TEXT NOT NULL, tokens INTEGER NOT NULL, at TEXT NOT NULL, user_id INTEGER)',
    ],
    'model_sent': [
        'CREATE TABLE IF NOT EXISTS model_sent (id INTEGER PRIMARY KEY AUTOINCREMENT, hash TEXT NOT NULL UNIQUE, json TEXT NOT NULL)',
    ],
    'needed_question': [
        "CREATE TABLE IF NOT EXISTS needed_question ( id INTEGER PRIMARY KEY AUTOINCREMENT, question TEXT NOT NULL, expect_kind TEXT CHECK (expect_kind IN ('number', 'refused')), expect_value REAL, expect_blocker TEXT, expect_version INTEGER NOT NULL DEFAULT 1, note TEXT, state TEXT NOT NULL CHECK (state IN ('none', 'proposed', 'confirmed', 'needs_look')), version INTEGER NOT NULL, written_by TEXT, written_by_user_id INTEGER, written_at TEXT NOT NULL, confirmed_by TEXT, confirmed_by_user_id INTEGER, confirmed_at TEXT, self_confirmed INTEGER NOT NULL DEFAULT 0, basis_json TEXT, look_json TEXT)",
        "CREATE TABLE IF NOT EXISTS needed_question ( id INTEGER PRIMARY KEY AUTOINCREMENT, question TEXT NOT NULL, expect_kind TEXT CHECK (expect_kind IN ('number', 'refused')), expect_value REAL, expect_blocker TEXT, note TEXT, state TEXT NOT NULL CHECK (state IN ('none', 'proposed', 'confirmed', 'needs_look')), version INTEGER NOT NULL, written_by TEXT, written_by_user_id INTEGER, written_at TEXT NOT NULL, confirmed_by TEXT, confirmed_by_user_id INTEGER, confirmed_at TEXT, self_confirmed INTEGER NOT NULL DEFAULT 0, basis_json TEXT, look_json TEXT)",
        "CREATE TABLE IF NOT EXISTS needed_question ( id INTEGER PRIMARY KEY AUTOINCREMENT, question TEXT NOT NULL, expect_kind TEXT CHECK (expect_kind IN ('number', 'refused')), expect_value REAL, note TEXT, state TEXT NOT NULL CHECK (state IN ('none', 'proposed', 'confirmed', 'needs_look')), version INTEGER NOT NULL, written_by TEXT, written_by_user_id INTEGER, written_at TEXT NOT NULL, confirmed_by TEXT, confirmed_by_user_id INTEGER, confirmed_at TEXT, self_confirmed INTEGER NOT NULL DEFAULT 0, basis_json TEXT, look_json TEXT)",
    ],
    'needed_result': [
        'CREATE TABLE IF NOT EXISTS needed_result ( run_id INTEGER NOT NULL, question_id INTEGER NOT NULL, question TEXT NOT NULL, outcome TEXT NOT NULL, result_json TEXT NOT NULL, PRIMARY KEY (run_id, question_id))',
    ],
    'needed_run': [
        "CREATE TABLE IF NOT EXISTS needed_run ( id INTEGER PRIMARY KEY AUTOINCREMENT, by_name TEXT NOT NULL, by_user_id INTEGER, started_at TEXT NOT NULL, finished_at TEXT, status TEXT NOT NULL CHECK (status IN ('running', 'done', 'stopped')), repeats INTEGER NOT NULL, planned INTEGER NOT NULL, calls INTEGER NOT NULL DEFAULT 0, model TEXT, prompt_version TEXT, note TEXT)",
        "CREATE TABLE IF NOT EXISTS needed_run ( id INTEGER PRIMARY KEY AUTOINCREMENT, by_name TEXT NOT NULL, by_user_id INTEGER, started_at TEXT NOT NULL, finished_at TEXT, status TEXT NOT NULL CHECK (status IN ('running', 'done', 'stopped')), repeats INTEGER NOT NULL, planned INTEGER NOT NULL, calls INTEGER NOT NULL DEFAULT 0, model TEXT, prompt_version TEXT, note TEXT, owner TEXT)",
    ],
    'notice': [
        'CREATE TABLE IF NOT EXISTS notice ( id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, at TEXT NOT NULL, action_name TEXT NOT NULL, record_id INTEGER, text TEXT NOT NULL, read_at TEXT)',
    ],
    'notify_attempt': [
        'CREATE TABLE IF NOT EXISTS notify_attempt (id INTEGER PRIMARY KEY AUTOINCREMENT, delivery_id INTEGER NOT NULL, attempt INTEGER NOT NULL, at TEXT NOT NULL, outcome TEXT NOT NULL, reason TEXT, smtp_status INTEGER)',
    ],
    'notify_delivery': [
        "CREATE TABLE IF NOT EXISTS notify_delivery ( id INTEGER PRIMARY KEY AUTOINCREMENT, run_id INTEGER NOT NULL, user_id INTEGER NOT NULL, channel TEXT CHECK (channel IN ('in_app', 'email')), outcome TEXT NOT NULL CHECK (outcome IN ('queued', 'sending', 'sent', 'failed', 'skipped')), reason TEXT, address TEXT, subject TEXT, text TEXT, at TEXT NOT NULL)",
        "CREATE TABLE IF NOT EXISTS notify_delivery ( id INTEGER PRIMARY KEY AUTOINCREMENT, run_id INTEGER NOT NULL, user_id INTEGER NOT NULL, channel TEXT CHECK (channel IN ('in_app', 'email')), outcome TEXT NOT NULL CHECK (outcome IN ('queued', 'sending', 'sent', 'failed', 'skipped')), reason TEXT, smtp_status INTEGER, address TEXT, subject TEXT, text TEXT, at TEXT NOT NULL)",
        "CREATE TABLE IF NOT EXISTS notify_delivery ( id INTEGER PRIMARY KEY AUTOINCREMENT, run_id INTEGER NOT NULL, user_id INTEGER NOT NULL, channel TEXT CHECK (channel IN ('in_app', 'email')), outcome TEXT NOT NULL CHECK (outcome IN ('queued', 'sending', 'sent', 'failed', 'skipped')), reason TEXT, smtp_status INTEGER, address TEXT, subject TEXT, text TEXT, at TEXT NOT NULL, tries INTEGER NOT NULL DEFAULT 0, next_at REAL, resend_of INTEGER, html TEXT, columns_json TEXT)",
    ],
    'notify_run': [
        "CREATE TABLE IF NOT EXISTS notify_run ( id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL, kind TEXT NOT NULL CHECK (kind IN ('action', 'watch')), subject TEXT NOT NULL, record_id INTEGER, trigger TEXT, outcome TEXT NOT NULL, reason TEXT, detail_json TEXT)",
    ],
    'outside_call': [
        "CREATE TABLE IF NOT EXISTS outside_call ( id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL, user_id INTEGER, who TEXT, token_id INTEGER, token_label TEXT, profile TEXT, profile_version INTEGER, server TEXT, tool TEXT, inputs_json TEXT, outcome TEXT NOT NULL CHECK (outcome IN ('ok', 'refused', 'failed')), code TEXT, bytes INTEGER NOT NULL DEFAULT 0, ms INTEGER)",
    ],
    'outside_mcp_server': [
        'CREATE TABLE IF NOT EXISTS outside_mcp_server ( name TEXT PRIMARY KEY, url TEXT NOT NULL, transport TEXT NOT NULL, auth TEXT NOT NULL, header_name TEXT, secret TEXT NOT NULL, config_json TEXT NOT NULL, tools_json TEXT NOT NULL DEFAULT \'{"tools": [], "dropped": 0}\', status TEXT NOT NULL DEFAULT \'untested\', status_code TEXT, tested_at TEXT, created_by TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL)',
    ],
    'pipeline_run': [
        "CREATE TABLE IF NOT EXISTS pipeline_run ( id INTEGER PRIMARY KEY AUTOINCREMENT, pipeline_id TEXT NOT NULL, definition_version INTEGER NOT NULL, status TEXT NOT NULL CHECK (status IN ('running', 'success', 'failed', 'cancelled')), who TEXT, who_user_id INTEGER, started_at TEXT NOT NULL, finished_at TEXT, duration_ms INTEGER, input_versions_json TEXT, nodes_json TEXT, failures_json TEXT, outputs_json TEXT, error TEXT)",
    ],
    'pipeline_version': [
        'CREATE TABLE IF NOT EXISTS pipeline_version ( pipeline_id TEXT NOT NULL, version INTEGER NOT NULL, definition_json TEXT NOT NULL, saved_by TEXT, saved_by_user_id INTEGER, saved_at TEXT NOT NULL, PRIMARY KEY (pipeline_id, version))',
    ],
    'profile_link': [
        'CREATE TABLE IF NOT EXISTS profile_link ( id INTEGER PRIMARY KEY AUTOINCREMENT, profile TEXT NOT NULL, profile_name TEXT NOT NULL, secret_sha256 TEXT NOT NULL, readers_json TEXT NOT NULL, published_by TEXT NOT NULL, published_by_user_id INTEGER, published_at TEXT NOT NULL, expires_at TEXT NOT NULL, extended_by TEXT, extended_at TEXT, revoked_by TEXT, revoked_by_user_id INTEGER, revoked_at TEXT)',
    ],
    'profile_link_use': [
        'CREATE TABLE IF NOT EXISTS profile_link_use ( id INTEGER PRIMARY KEY AUTOINCREMENT, link_id INTEGER NOT NULL REFERENCES profile_link(id), question_id INTEGER, user_id INTEGER, asked_by TEXT, profile_version INTEGER NOT NULL, asked_at TEXT NOT NULL)',
    ],
    'qa_question': [
        'CREATE TABLE IF NOT EXISTS qa_question ( id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, asked_by TEXT, question TEXT NOT NULL, asked_at TEXT NOT NULL, status TEXT NOT NULL, answer_json TEXT NOT NULL, definitions_json TEXT NOT NULL, dataset_versions_json TEXT NOT NULL, types_json TEXT NOT NULL)',
    ],
    'qa_thread': [
        'CREATE TABLE IF NOT EXISTS qa_thread ( id INTEGER PRIMARY KEY AUTOINCREMENT, started_at TEXT NOT NULL, started_by TEXT, user_id INTEGER, token_id INTEGER, guest INTEGER NOT NULL DEFAULT 0, last_at TEXT NOT NULL)',
    ],
    'qa_thread_turn': [
        'CREATE TABLE IF NOT EXISTS qa_thread_turn ( thread_id INTEGER NOT NULL, n INTEGER NOT NULL, question_id INTEGER NOT NULL UNIQUE, user_id INTEGER, token_id INTEGER, PRIMARY KEY (thread_id, n))',
    ],
    'question_record': [
        'CREATE TABLE IF NOT EXISTS question_record ( id INTEGER PRIMARY KEY AUTOINCREMENT, question TEXT NOT NULL, document TEXT NOT NULL, kind TEXT NOT NULL, basis TEXT, basis_json TEXT, option TEXT, reason TEXT, owner TEXT, by_name TEXT, by_user_id INTEGER, at TEXT NOT NULL, snapshot_json TEXT NOT NULL)',
    ],
    'refresh_run': [
        "CREATE TABLE IF NOT EXISTS refresh_run ( id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, target TEXT NOT NULL, item TEXT NOT NULL DEFAULT '', schedule_id INTEGER, reason TEXT NOT NULL CHECK (reason IN ('manual', 'schedule', 'upstream')), who TEXT, status TEXT NOT NULL CHECK (status IN ('running', 'success', 'failed', 'skipped')), started_at TEXT NOT NULL, finished_at TEXT, rows INTEGER, dataset TEXT, version INTEGER, changed INTEGER, error TEXT, detail_json TEXT)",
        "CREATE TABLE IF NOT EXISTS refresh_run ( id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, target TEXT NOT NULL, item TEXT NOT NULL DEFAULT '', schedule_id INTEGER, reason TEXT NOT NULL CHECK (reason IN ('manual', 'schedule', 'upstream')), who TEXT, status TEXT NOT NULL CHECK (status IN ('running', 'success', 'failed', 'skipped')), started_at TEXT NOT NULL, finished_at TEXT, rows INTEGER, dataset TEXT, version INTEGER, changed INTEGER, error TEXT, error_public TEXT, detail_json TEXT)",
    ],
    'report_template': [
        'CREATE TABLE IF NOT EXISTS report_template ( id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, owner_id INTEGER NOT NULL, owner TEXT NOT NULL, spec_json TEXT NOT NULL, scope TEXT NOT NULL, visible_to_json TEXT NOT NULL, version INTEGER NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL)',
    ],
    'role_def': [
        "CREATE TABLE IF NOT EXISTS role_def ( id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL UNIQUE COLLATE NOCASE, base TEXT NOT NULL CHECK (base IN ('viewer', 'builder')), caps_json TEXT NOT NULL, version INTEGER NOT NULL DEFAULT 1, created_by TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL)",
    ],
    'row_rule': [
        'CREATE TABLE IF NOT EXISTS row_rule ( id INTEGER PRIMARY KEY AUTOINCREMENT, type_id TEXT NOT NULL, column_name TEXT NOT NULL, value TEXT NOT NULL, user_ids_json TEXT NOT NULL)',
        'CREATE TABLE IF NOT EXISTS row_rule ( id INTEGER PRIMARY KEY AUTOINCREMENT, type_id TEXT NOT NULL, column_name TEXT NOT NULL, value TEXT NOT NULL, user_ids_json TEXT NOT NULL, user_attr TEXT)',
    ],
    'rule_conflict_note': [
        'CREATE TABLE IF NOT EXISTS rule_conflict_note ( type TEXT NOT NULL, pair TEXT NOT NULL, asked TEXT NOT NULL, rules_json TEXT NOT NULL, proposed_by TEXT, proposed_by_user_id INTEGER, proposed_at TEXT NOT NULL, confirmed_by TEXT, confirmed_by_user_id INTEGER, confirmed_at TEXT, PRIMARY KEY (type, pair))',
    ],
    'schedule': [
        "CREATE TABLE IF NOT EXISTS schedule ( id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL UNIQUE, kind TEXT NOT NULL CHECK (kind IN ('source', 'pipeline')), target TEXT NOT NULL, scope_json TEXT, cadence TEXT NOT NULL CHECK (cadence IN ('hourly', 'daily', 'weekly', 'upstream')), minute INTEGER, hour INTEGER, weekday INTEGER, tz TEXT NOT NULL, enabled INTEGER NOT NULL DEFAULT 1, last_slot TEXT, upstream_seen_json TEXT, created_by TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL)",
        "CREATE TABLE IF NOT EXISTS schedule ( id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL UNIQUE, kind TEXT NOT NULL CHECK (kind IN ('source', 'pipeline')), target TEXT NOT NULL, scope_json TEXT, cadence TEXT NOT NULL CHECK (cadence IN ('hourly', 'daily', 'weekly', 'upstream')), minute INTEGER, hour INTEGER, weekday INTEGER, tz TEXT NOT NULL, enabled INTEGER NOT NULL DEFAULT 1, last_slot TEXT, upstream_seen_json TEXT, created_by TEXT, created_by_user_id INTEGER, created_at TEXT NOT NULL, updated_at TEXT NOT NULL)",
    ],
    'session': [
        'CREATE TABLE IF NOT EXISTS session ( token_hash TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES user(id), created_at TEXT NOT NULL, last_seen_at TEXT NOT NULL, expires_at TEXT NOT NULL)',
    ],
    'setting': [
        'CREATE TABLE IF NOT EXISTS setting (key TEXT PRIMARY KEY, value TEXT NOT NULL)',
    ],
    'sign_in_limit': [
        'CREATE TABLE IF NOT EXISTS sign_in_limit (key TEXT PRIMARY KEY, failures INTEGER NOT NULL, since REAL NOT NULL, locked_until REAL NOT NULL, last REAL NOT NULL)',
    ],
    'skill_run': [
        "CREATE TABLE IF NOT EXISTS skill_run (id INTEGER PRIMARY KEY AUTOINCREMENT, element_id TEXT NOT NULL, skill TEXT NOT NULL, scope TEXT NOT NULL, skill_version INTEGER, policy TEXT NOT NULL, script_sha256 TEXT NOT NULL, script_json TEXT NOT NULL, state TEXT NOT NULL CHECK (state IN ('waiting', 'approved', 'rejected', 'running', 'ran', 'failed')), requester TEXT, requester_user_id INTEGER, profile TEXT, requested_at TEXT NOT NULL, decided_by TEXT, decided_user_id INTEGER, decided_at TEXT, reason TEXT, ran_at TEXT, ms INTEGER, rows_out INTEGER, output_sha256 TEXT, inputs_json TEXT, output_json TEXT, error TEXT, sandbox_json TEXT)",
    ],
    'source_table': [
        'CREATE TABLE IF NOT EXISTS source_table ( id INTEGER PRIMARY KEY AUTOINCREMENT, source_id INTEGER NOT NULL REFERENCES data_source(id), table_name TEXT NOT NULL, dataset TEXT NOT NULL UNIQUE, mode TEXT NOT NULL, key_json TEXT, UNIQUE (source_id, table_name))',
    ],
    'type_access': [
        'CREATE TABLE IF NOT EXISTS type_access ( type_id TEXT PRIMARY KEY, user_ids_json TEXT NOT NULL)',
    ],
    'type_group': [
        'CREATE TABLE IF NOT EXISTS type_group (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL)',
        'CREATE TABLE IF NOT EXISTS type_group (type_id TEXT PRIMARY KEY, name TEXT NOT NULL)',
    ],
    'type_group_member': [
        'CREATE TABLE IF NOT EXISTS type_group_member (type_id TEXT PRIMARY KEY, group_id INTEGER NOT NULL REFERENCES type_group(id))',
    ],
    'user': [
        "CREATE TABLE IF NOT EXISTS user ( id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT NOT NULL UNIQUE COLLATE NOCASE, display_name TEXT NOT NULL, role TEXT NOT NULL CHECK (role IN ('viewer', 'builder', 'admin')), password_hash TEXT, disabled INTEGER NOT NULL DEFAULT 0, must_change INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL, last_login_at TEXT, provider TEXT NOT NULL DEFAULT 'local', attrs_json TEXT)",
        "CREATE TABLE IF NOT EXISTS user ( id INTEGER PRIMARY KEY, username TEXT NOT NULL UNIQUE COLLATE NOCASE, display_name TEXT NOT NULL, role TEXT NOT NULL CHECK (role IN ('viewer', 'builder', 'admin')), password_hash TEXT, disabled INTEGER NOT NULL DEFAULT 0, must_change INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL, last_login_at TEXT, provider TEXT NOT NULL DEFAULT 'local')",
        "CREATE TABLE IF NOT EXISTS user ( id INTEGER PRIMARY KEY, username TEXT NOT NULL UNIQUE COLLATE NOCASE, display_name TEXT NOT NULL, role TEXT NOT NULL CHECK (role IN ('viewer', 'builder', 'admin')), password_hash TEXT, disabled INTEGER NOT NULL DEFAULT 0, must_change INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL, last_login_at TEXT, provider TEXT NOT NULL DEFAULT 'local', attrs_json TEXT)",
    ],
    'value_privacy': [
        'CREATE TABLE IF NOT EXISTS value_privacy ( type_id TEXT NOT NULL, column_name TEXT NOT NULL, PRIMARY KEY (type_id, column_name))',
    ],
    'watch': [
        'CREATE TABLE IF NOT EXISTS watch ( id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL UNIQUE, owner_id INTEGER, owner TEXT NOT NULL, spec_json TEXT NOT NULL, version INTEGER NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL)',
    ],
    'watch_subscriber': [
        'CREATE TABLE IF NOT EXISTS watch_subscriber (watch_id INTEGER NOT NULL, user_id INTEGER NOT NULL, at TEXT NOT NULL, PRIMARY KEY (watch_id, user_id))',
    ],
    'writeback_attempt': [
        'CREATE TABLE IF NOT EXISTS writeback_attempt ( id INTEGER PRIMARY KEY AUTOINCREMENT, send_id INTEGER NOT NULL, attempt INTEGER NOT NULL, at TEXT NOT NULL, status INTEGER, duration_ms INTEGER NOT NULL, reason TEXT NOT NULL, body TEXT NOT NULL, excerpt TEXT)',
    ],
    'writeback_secret': [
        'CREATE TABLE IF NOT EXISTS writeback_secret ( action_id TEXT NOT NULL, header TEXT NOT NULL, sealed TEXT NOT NULL, set_by TEXT, set_at TEXT NOT NULL, PRIMARY KEY (action_id, header))',
    ],
    'writeback_send': [
        "CREATE TABLE IF NOT EXISTS writeback_send ( id INTEGER PRIMARY KEY AUTOINCREMENT, action_id TEXT NOT NULL, record_id INTEGER, test INTEGER NOT NULL DEFAULT 0, resend_of INTEGER, state TEXT NOT NULL CHECK (state IN ('queued', 'sending', 'sent', 'failed')), reason TEXT, status INTEGER, method TEXT NOT NULL, url TEXT NOT NULL, headers_json TEXT NOT NULL, body TEXT NOT NULL, columns_json TEXT NOT NULL, limits_json TEXT NOT NULL, row_key_json TEXT, created_by TEXT, created_by_user_id INTEGER, created_at TEXT NOT NULL, next_at REAL, started_at REAL, ended_at TEXT)",
        "CREATE TABLE IF NOT EXISTS writeback_send ( id INTEGER PRIMARY KEY AUTOINCREMENT, action_id TEXT NOT NULL, record_id INTEGER, test INTEGER NOT NULL DEFAULT 0, resend_of INTEGER, state TEXT NOT NULL CHECK (state IN ('queued', 'sending', 'sent', 'failed', 'skipped')), reason TEXT, idempotency_key TEXT, status INTEGER, method TEXT NOT NULL, url TEXT NOT NULL, headers_json TEXT NOT NULL, body TEXT NOT NULL, columns_json TEXT NOT NULL, limits_json TEXT NOT NULL, row_key_json TEXT, created_by TEXT, created_by_user_id INTEGER, created_at TEXT NOT NULL, next_at REAL, started_at REAL, ended_at TEXT)",
    ],
}
