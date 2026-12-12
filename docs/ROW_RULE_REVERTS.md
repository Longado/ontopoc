# Row-rule checkpoint: the 13 old fixes, reverted one at a time

The card `row-rule-checkpoint` (section 8, item 3) asks that reverting any one of the 13 fix commits of #205 and #206 makes a test fail on the
built branch. Each revert below was applied alone to `src/` (never to tests) on `codex/row-rule-checkpoint` at `061d1ea0`. Then the fix's own
test modules ran, together with `test_row_rule_leaks`, `test_row_rule_leaks_2`, `test_row_rule_leaks_undo`, `test_reader_rows_gate`,
`test_row_rule_approvals` and `test_row_rule_open_items`. A clean `git revert` was used where it applies. Where it does not, the old logic was
restored by hand in today's code. The exact diffs are in [row-rule-reverts/](row-rule-reverts/), one per commit.

Result: 13 of 13 make at least one test fail. D-2 (`test_every_route_twice`) was not needed for any of them.

| Commit | PR | How reverted | Failed |
|---|---|---|---|
| `8e3d3223` | #205 | clean | 6 assertions |
| `820c454f` | #205 | by hand: the second every-row pass and the `outside` marker back | 18 assertions, 10 probe |
| `878d0837` | #205 | by hand: the reader no longer passed to the standing | 2 assertions |
| `55077264` | #205 | by hand: the AI card counts every row; the meanings refusal removed | 4 assertions |
| `3b2a44cd` | #206 | clean, keeping `row_ruled_on` (later code uses it) | 2 assertions |
| `bb5c54a6` | #206 | by hand: O4's allowlist replaced by the old blocklist at that call; after the O4 split (`8ee13277`), the strict rule off and the hidden-row skip removed from `kept_values` | 2 assertions, 2 probe; after the split 11 failures in 4 modules, 4 of them the probe |
| `5e99ed9d` | #206 | by hand: the vocabulary reads every row, unmarked | 1 assertion, 1 probe |
| `642be4b9` | #206 | by hand, submit side only (O5 stands on the approval side) | 11 assertions, 2 probe |
| `9f53d8e9` | #206 | clean | 2 assertions (see below: not the probe, not D-2) |
| `5432e370` | #206 | by hand: the tally counts every checked answer | 3 assertions, 1 probe |
| `56ff8692` | #206 | by hand: columns read the stored every-row profile | 2 assertions (see below: not the probe, not D-2) |
| `e5a7a796` | #206 | by hand: a pending create's record view reads the row its key names | 8 assertions |
| `63578cdd` | #206 | literal revert (O5 replaced the rest; only the wording changes) | 3 assertions, one an O5 test |

For `63578cdd`, the behaviour before it was also restored in full at the approval (every taken key goes to "needs another look" with
"exists now", and there is no O5 hold, `63578cdd_pre.diff`). That version fails 10 assertions, including both O5 approval tests.
"Probe" means `tests.reader_probe.ReaderProbeFailure`: a limited person's work read a dataset table unmarked or wider than they may read.

Two reverts are caught by named tests only, not by either mechanism. Each was applied again at the branch head after the security review of
`be66b118`, and D-2 (`test_every_route_twice`) and the probe ran with the row-rule modules. Neither failed. Only these tests did:

| Commit | Caught by | Why the probe and D-2 do not catch it |
|---|---|---|
| `56ff8692` | `test_row_rule_leaks_2.TallyTests.test_whether_a_column_reads_as_a_code_column_is_worked_out_over_lims_rows` and its gapped twin in `test_reader_rows_gate.GappedTallyTests` | The leak is in a column's stored profile (its distinct values, worked out at upload), read from the column table, not a dataset table: the probe checks only reads of `ds_N` tables. No D-2 variant moves whether a column reads as a code column. |
| `9f53d8e9` | `test_row_rule_leaks_2.WriteTests.test_an_upload_preview_lists_for_lim_what_moves_only_from_rows_lim_reads` and its gapped twin in `test_reader_rows_gate.GappedWriteTests` | The leak is in which definitions an upload sends back on the preview's throwaway copy (a state, not a row read), so the probe has nothing to flag. D-2's upload preview drops the lone customer, which moves the same definitions in every variant. |

One site added after the checkpoint, by the streaming import (G6 step 4), is caught by a named test only. The security review of `037871a6` found
that reverting its filtered read to an unfiltered one leaves the probe modules green:

| Site | Caught by | Why the probe and D-2 do not catch it |
|---|---|---|
| `object_actions.existing_rows`: the overwrite warning's read of the version an upload or a pull writes over, as the uploader reads it | `test_streaming_review.ExistingRowsTests.test_the_rows_written_over_are_the_uploader_s_own` | The read runs only when an approved action wrote the dataset being overwritten, and no probe module or D-2 variant has a row-limited builder overwrite such a dataset, so no limited person's read of it reaches the probe. |
