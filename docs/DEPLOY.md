# Running it for a team: deployment notes

[中文](DEPLOY.zh.md)

The service listens on this machine only (127.0.0.1:8767) and does not do HTTPS. For a few people, put a proxy that does HTTPS in front of it, and keep the service and the data on this machine. Follow the steps below in order.

## One command to install (Mac / Linux, to try it out)

```bash
git clone https://github.com/Longado/ontopoc.git && cd ontopoc && ./scripts/ontopoc-start.sh
```

The script checks for Python 3.11+ and Node, creates `.venv`, installs the dependencies, builds the page, asks you to create an admin on the first run, and then the service serves the page itself: open `http://127.0.0.1:8767/`. Data lives in `~/.ontopoc/data` (change it with `ONTOPOC_DATA_DIR`), and the port changes with `ONTOPOC_PORT`. Running it again skips the steps already done. Without `OPENROUTER_API_KEY` / `DEEPSEEK_API_KEY`, the meaning and suggestion features are off and everything else works. To run it for a team with HTTPS, carry on with the steps below (`--page-dir` can be added to the start command below too).

## 1. Accounts

There is no default account or password. Make the first admin in one of two ways:

- **From the page, with the setup code.** While no account exists, the service makes a one-time setup code each time it starts and prints it in its log (`No accounts yet. Open the page and make the first admin with this one-time setup code: ...`). It also writes it to the file `first-admin-code` in the data folder, readable by the service's account only. Open the page, enter the code, a username and a password (at least 12 characters): the admin is made and signed in. The code is never sent over HTTP. It works once, for 30 minutes, and only until the service restarts; a restart makes a new one. Wrong codes are counted like wrong passwords (after 5 tries from one address, a wait that doubles from a minute; 50 tries in an hour from anywhere lock setup for 15 minutes). The count is kept in the workspace, so a restart does not clear the lock: it only makes a new code. The terminal `create-admin` below works at any time, locked or not. Once any account exists, the setup route answers 404 and no code is made. On a server open to the internet, make the admin as soon as the service is up, so the window is short; a stranger who reaches the page still needs the code.
- **On the machine, in a terminal** (this always works, and needs no code):

```bash
PYTHONPATH=src python3 -m ontology_poc_generator.accounts create-admin    # asks for the account and password (at least 12 characters); if you forget it, use reset-password in the same tool
```

The tool speaks English when the terminal's locale is English (`LANG=en_US.UTF-8`) and Chinese otherwise; `--lang en` or `--lang zh` chooses. The public demo (`deploy/demo`) builds its admin before the service starts, so it never offers setup. The seed writes that admin's password to `demo-admin-password.txt` in the demo's data folder (readable by its owner only, never in the log); delete the file after the first sign-in.

The admin creates everyone else on the Users page. A **viewer** can only look and ask; a **builder** can also upload data, change definitions and confirm other people's definitions; an **admin** can also manage people, sources and permissions. A new account must change its temporary password on first sign-in. There are two kinds of token. One a person makes on My account works within that person's role, but in the team app it cannot confirm, approve or record a checked number (the person must do those signed in to the page); it is for their own scripts. One an admin issues for someone on the AI tool access page is read-only by default and expires after 90 days; it is for outside agents.

## 2. Model key

The key lives only in the environment of the process that starts the service, never in a file:

```bash
export OPENROUTER_API_KEY=...    # or DEEPSEEK_API_KEY; with OpenRouter only, the default is deepseek/deepseek-v4.1-flash
```

If you keep keys in the Keychain on this machine, you can use `hk run "OpenRouter" -- <the command that starts the service>`, and the key goes only into that command's environment. If the model name and the endpoint do not match when the service starts, the first line it prints says so.

**A cap, a share and an off switch.** Every model call is recorded in `workspace.sqlite` (who, which place of the product, which column names went out, tokens, outcome; never a prompt, a reply or a value). An admin can set, on `POST /api/workspace/model/limits` (`{cap_tokens, off, share_pct}`; a signed-in admin at the page, never a token), a **cap** on the tokens the whole organisation may use in a calendar month (UTC; `null`, the default, means no cap), the **share** of that cap one person may use (1 to 100 percent, default 20; a schedule counts as the person who made it, a token as the person behind it), and an **off switch**. Each is read from the file at every call, so it holds across processes and stops background asks, schedules, build jobs, an outside agent's ask and a pipeline's next batch of rows; off beats the cap. A call that would pass the cap, or the share, or is made while the switch is off, is not sent: the person gets a 503 in plain words with `code` `model_cap` or `model_off` (the off switch gives the person's hourly question back, the cap does not), and the record keeps at most one such row a minute for each person. Changes are one chained line each in the audit log, with the value before and after. The month's use is what has settled plus what calls in flight have reserved; a reservation whose call never came back is dropped after 15 minutes. **After an upgrade, stop and start every process that uses the data folder:** a process still running the old release does not reserve against the cap and does not read the off switch.

## 3. Start the service and the HTTPS proxy

```bash
PYTHONPATH=src python3 -m ontology_poc_generator.ontology_server \
  --data-dir /srv/ontopoc/data \
  --origin https://ontopoc.example.com
```

- `--origin`: the address the page is served from. Only write requests from this address are accepted; with an https address, the sign-in cookie is marked Secure. You can give several.
- `--trusted-proxy`: which proxy address to trust. With an https `--origin`, only this machine is trusted by default, so you need not set it when the proxy and the service are on the same machine.
- Build the page in `landing-page` with `npm run build` into `landing-page/dist/client/`, and let the proxy serve it directly (the team app is `index.html`, the earlier screen is `legacy.html`); requests that start with `/api/` go to the service.

Caddy:

```
ontopoc.example.com {
    handle /api/* {
        reverse_proxy 127.0.0.1:8767
    }
    handle {
        root * /srv/ontopoc/landing-page/dist/client
        try_files {path} /index.html
        file_server
    }
}
```

nginx (only the forwarding part):

```
location /api/ {
    proxy_pass http://127.0.0.1:8767;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-For $remote_addr;    # overwrite with the address the proxy sees; do not append to what the client sent
}
```

The service trusts only the last address in X-Forwarded-For, and counts sign-in attempts by it. So the proxy must overwrite this header (nginx as above), or append the address it saw itself at the end, as Caddy does. Do not let clients reach port 8767 directly.

`--no-auth` (sign-in turned off) is only for trying it out on your own machine; together with `--origin` it is refused.

### Python steps in pipelines (optional)

Off unless you install them and an admin turns them on in Settings; the public demo never runs them. A builder's Python code runs over one step's rows in a sandbox (CPython built for WASI, under wasmtime, in a child process; no network, no files, no other processes). To make them available on this machine:

```bash
pip install --require-hashes -r requirements/python-step.txt          # wasmtime 48.0.0, checked by its hashes
python -m ontology_poc_generator.pipeline_python install                # the pinned CPython 3.15.2 WASI build, checked by sha256, into ~/.cache/ontopoc/python-wasi
python -m ontology_poc_generator.pipeline_python check                  # {"available": true, ...} or the reason it is not
```

The CPU limit (5 s) is counted in wasmtime fuel at a rate measured per architecture (`platform.machine()`): 2.3e10 fuel/s on aarch64, 2.5e9 on x86_64 (measured 2026-12-08 on a GCE e2-small, Intel Xeon @ 2.20GHz: 2.51e9–2.89e9, median 2.7e9); any other architecture takes the lowest rate, so the limit stops sooner. The runtime is compiled once per boot, in a child process with a 120 s CPU limit, at start when a workspace has Python steps on, or else at first use. The module goes into a new private directory under `~/.cache/ontopoc/python-wasi-compiled` (or `ONTOPOC_PYTHON_COMPILED`), which must belong to the service user, with no folder above it writable by others (so not `/tmp`). The directory is removed at exit and never reused. Several services of one user can share the folder: each keeps its own directory, and a later boot removes only those whose service has stopped. On that e2-small the compile took about 18 s (17.5 s of CPU) and is logged once (`python steps: compiled ...`). After it, a trivial step took 0.8 s. The measurements are in [design/PYTHON-STEP.md](design/PYTHON-STEP.md) §4.

Set `ONTOPOC_PYTHON_RUNTIME` to keep the runtime elsewhere (it must be the same for `install` and the service). With no network, pass the release zip: `... pipeline_python install python-3.15.2-wasi_sdk-33.zip`. The Docker image includes them only when built with `--build-arg PYTHON_STEP=1`. Limits, what is recorded and the threat model are in [design/PYTHON-STEP.md](design/PYTHON-STEP.md).

The folders of that path that are missing are made on first use, one by one, 0700 whatever the umask (and `install` makes the runtime's missing folders 0755, never group-writable). A folder on the path that is already there and is group- or other-writable, or a link, makes the sandbox refuse to run (`shared_place`, shown as `bad_module`); so does a missing folder that someone else makes in between. Then set `ONTOPOC_PYTHON_COMPILED` to a folder whose parents only the service user can write.

## 4. Data and backups

Two things in the data folder must be backed up together:

| File | What it is |
|---|---|
| `workspace.sqlite` | All datasets, definitions, confirmation records, answers and logs, plus the accounts' password hashes and sign-in sessions |
| `sources.key` | The key that seals the source passwords. Without it, the source passwords cannot be read and must be entered again |

Only the system account that runs the service may read and write these two files (the service tightens their permissions when it starts). Keep backups somewhere only you can read too: copying `workspace.sqlite` hands over the password hashes. Use the backup command below; do not copy the files by hand. The file is in SQLite's write-ahead-log mode: while the service runs, recent commits can sit in `workspace.sqlite-wal` beside it, so a plain copy of `workspace.sqlite` alone, taken while it runs, can miss them; the backup command reads both as one snapshot. Keep the data folder on a local disk: the log needs shared memory, which a network file system does not give.

**Backup, restore and verify (`ontopoc backup`, `ontopoc verify-backup`, `ontopoc restore`).** Run these as the user that runs the service, on the machine that holds the data, never as root (they refuse to run as root: a read-only open of a write-ahead-log file leaves `-wal` and `-shm` files beside it, and root would own them). There is no web page, HTTP route or MCP tool for them.

```bash
ontopoc backup --data-dir ~/.ontopoc/data --to /srv/backups/ontopoc --keep 14 --verify
ontopoc verify-backup /srv/backups/ontopoc/ontopoc-backup-20260101T021700Z-ab12 [--key /safe/place/sources.key] [--json]
ontopoc restore /srv/backups/ontopoc/ontopoc-backup-20260101T021700Z-ab12 --data-dir ~/.ontopoc/restored [--key /safe/place/sources.key]
```

- **What a backup is.** A folder `ontopoc-backup-<UTC time>-<4 hex>` under `--to`, made while the service runs (the service is not stopped and is not written to): `workspace.sqlite` (one consistent copy), `files/` (the run files and their folders, which the views need) and `MANIFEST.json` (the size and sha256 of each file, counts, no name or datum). Before the folder is given its name the copy is read back: hashes, integrity check and the audit log's hash chain. A failed backup leaves nothing behind. `jobs/`, `staged/`, `model_calls.jsonl`, `first-admin-code` and the leftovers of an upgrade (`workspace.sqlite.before-v<N>`) are not included; any other name in the data folder is skipped with a warning.
- **The key is not in the backup.** `sources.key` is never copied into it. Copy that 32-byte file once to a different store, apart from the backups (a password manager or a secrets store; another folder on the same encrypted disk at least). A database copy together with the key opens every sealed secret; apart from the key, the sealed values reveal nothing. Without the key a restore works, and the data sources, the mail password, outside MCP servers and write-back targets need their passwords entered again (the restore report says how many). Pass `--key` to restore and to verify-backup to check that the stored key opens them.
- **How sensitive the folder is.** The backup folder is as sensitive as the live workspace file: it holds the accounts' password hashes, the sign-in records and every dataset. Keep it owner-only (the command refuses a backup folder that is not owned by you or is writable by others), copy it off the host to storage that is encrypted or access-controlled, and do not leave it on the same disk only. The manifest's hashes find damage, not tampering: **anyone who can write to the backup folder can change the database and the manifest together, and so gets admin on restore.** Restrict who can write there.
- **Keep N.** `--keep N` (N is 1 or more) keeps the N newest backups in all, counting the new one, and removes older folders after a good backup, never before. It removes only real folders of ours named like a backup and holding a manifest; a link, someone else's folder or anything else is left and named in a warning. Without `--keep` nothing is ever deleted.
- **Restore.** Into an absent folder (made 0700) or an existing one of yours that holds no `workspace.sqlite`, no `sources.key` and no run files. There is no `--force`: to replace an install, move the old folder aside (that is also your rollback) and stop the service that used it. A backup made by an older OntoPoc is brought up to date, with its own `workspace.sqlite.before-v<N>` copy. Everyone is signed out (the sessions in the copy are deleted) and one `restore` line is added to the audit log. API tokens stay and are counted in the report; revoke them on the Users page if the backup may be stale or stolen. A backup is refused when its database holds a trigger, view, index or table this build does not make (it may have been changed by hand); the run views are dropped and rebuilt from the run files.
- **Verify.** `ontopoc verify-backup` opens a copy of the backup in a private temporary folder under the backup root (so it needs about three times the backup's size free there) and checks the manifest, every hash, the database's schema, integrity, the audit chain and that it opens; it prints counts only, no name, row or path. Run it on the newest backup every week; that, and a restore rehearsed into a spare folder, is the proof the backups work. Its exit codes: 0 good, 1 a check failed, 2 usage, 3 the file is newer than this OntoPoc, 4 a link was named where a folder was expected (links are not followed).
- **Same disk is not a backup.** The command warns when `--to` is on the same disk as the data. The recovery point is the interval between your runs; the recovery time is what `verify-backup` takes on your own file.

*Schedule it with the system's own scheduler* (not the service: a backup must work when the service is down):

```cron
# cron, as the service user (crontab -e): daily at 02:17, keep 14, rehearse each one
17 2 * * * ontopoc backup --data-dir ~/.ontopoc/data --to /srv/backups/ontopoc --keep 14 --verify
```

```ini
# /etc/systemd/system/ontopoc-backup.service
[Service]
Type=oneshot
User=ontopoc
ExecStart=/usr/local/bin/ontopoc backup --data-dir /var/lib/ontopoc --to /srv/backups/ontopoc --keep 14 --verify

# /etc/systemd/system/ontopoc-backup.timer
[Timer]
OnCalendar=daily
Persistent=true
[Install]
WantedBy=timers.target
```

A second timer (`OnCalendar=weekly`) can run a `.service` whose `ExecStart` is `ontopoc verify-backup <newest folder>`; `ls -d /srv/backups/ontopoc/ontopoc-backup-* | tail -1` finds it.

*In Docker* the service runs as uid 10001, so the backup folder must be a volume that uid owns (the command refuses a root-owned one): `docker run --rm -v ontopoc-backups:/backups alpine chown 10001 /backups && chmod 700 /backups`, then add `ontopoc-backups:/backups` to the service's volumes and run

```bash
docker compose exec -T ontopoc ontopoc backup --data-dir /data --to /backups --keep 14 --verify
docker cp ontopoc:/data/sources.key /safe/place/sources.key   # once, to another store
```

Copy the backup folder off the host afterwards (`docker cp`, or a sync of the volume) and keep the key apart from it.

**Upgrading: the schema version and the backup.** `workspace.sqlite` carries a schema version (SQLite `PRAGMA user_version`; check it with `sqlite3 workspace.sqlite "PRAGMA user_version"`). A file made before versions existed reads 0 and is stamped 1 the first time this build opens it, silently, with one `schema_upgrade` line in the audit log (written by OntoPoc). When a later release changes the file's shape, the first start after the upgrade does it in one transaction after making a private copy of the file beside it, `workspace.sqlite.before-v<N>` (N is the version the file had), mode 0600 because it holds the same password hashes and sealed secrets as the file; `sources.key` is not copied. A copy already there is never overwritten: the new one is named `workspace.sqlite.before-v<N>.<UTC time>`. OntoPoc never deletes these copies; delete them yourself once you are sure of the upgrade, and to go back, stop the service and put the copy back as `workspace.sqlite`. The copy is made only when the data folder belongs to the service user and is writable by no one else (`chmod 700` it); otherwise the start stops and the message names the folder, and the file is left as it was. A step that fails is rolled back whole: the file keeps its old version and the message names the step.

**A file newer than the program.** A build refuses to open a file whose version is higher than it knows (for example after going back to an older release): the service does not start, it prints one message in Chinese and English naming both versions ("This workspace file is schema version 3; this OntoPoc (x.y.z) understands up to 2. Open it with a newer OntoPoc. Nothing was changed.") and exits with a non-zero code, and nothing in the file is written. Start the newer release again, or restore a `.before-v<N>` copy that this build understands. Builds from before this check do not refuse: do not run one on a file a newer release has opened.

**Restart old processes after an upgrade.** The version is checked when a process opens the file. A service that was already running the old release when the new one upgraded the file does not know, and keeps writing under the old rules (a constraint added in the file's own schema still binds it; one kept only in the new program does not). After every upgrade, stop and start every process that uses the data folder (the service, `reset-password`, any script) so all of them are the new release.

**Answers worked out at once.** A question's or an OntoPoc Query's answer is worked out in SQLite where it can be; one the Python engine works out reads every row of the tables it needs (about 1.6 GB at 500,000 rows). So only `ONTOPOC_HEAVY_SLOTS` answers (default 2) are worked out at once; up to `ONTOPOC_HEAVY_QUEUE` more (default 32) wait their turn in the order they came, each for at most `ONTOPOC_HEAVY_WAIT` seconds (default 120). One person, and one API token, may have at most `ONTOPOC_HEAVY_PER_PERSON` answers (default 4) worked out or waiting at once. Past any of these a request is refused with 503 and `Retry-After`. A question refused before the model was asked is not counted against the person's hourly questions; one refused after the model answered is. No slot is held while the model is asked. The other reads of a whole table take the same slots: an object list under a row rule, the explorer and a board over a view, a chart, a derived property, an action, a published function's input, an AI property's rows, an outside tool's ask. A build that stores rows takes one too. Such a read keeps its slot until its request has an answer or asks a model (a batch of model calls starts only after it is given back), even if the person has gone (the service learns of a closed connection only when it writes the answer). A write holding the upload lock reads without one, one at a time. Raise the slots only with memory to match. An admin sees the settings, what is running and waiting, and how many answers went back to the Python engine and why, on the readiness answer (`GET /api/workspace/readiness`, `query_engine`).

**Import limits.** How much one upload or one database pull may bring in are settings. Unset, each is the limit the public demo runs with: `ONTOPOC_UPLOAD_MAX_BYTES` (one table file, default 10 MB), `ONTOPOC_UPLOAD_MAX_CELLS` (cells below the header of one CSV file, so 1,000,000 rows of 20 columns are 20,000,000; default 1,000,000; a file of up to 10 MB and 1,000,000 cells counted with its header is read whole as before; an Excel file stays at 1,000,000 whatever it says), `ONTOPOC_PULL_MAX_ROWS` (rows in one pull, default 500,000), `ONTOPOC_PULL_MAX_BYTES` (the payload of one pull, default 200 MB) and `ONTOPOC_STATEMENT_SECONDS` (how long a database source's statement may run, default 60). `ONTOPOC_IMPORT_COPY_ROWS` (default 100,000; 0: the whole table in one write) copies a large staged import into the workspace this many rows per write, so other writes get in between. Each takes a whole number; a value that is not one is ignored and the service's log says so. An admin sees the values in force and their settings on the readiness answer (`GET /api/workspace/readiness`, `limits`); everyone signed in sees the values. Raise them only with memory and disk to match. A pull, and a table file the page sends (`POST /api/workspace/datasets/stage`, the file itself as `application/octet-stream`, its name in `X-Filename`; an upload then names it as `{"staged": id}`), are staged in `staged/` in the data directory and read a row at a time; an import is refused when the disk has less than about twice what it may write free, or, for an import above the demo's limits below, when writing it would leave less than `ONTOPOC_DISK_RESERVE_BYTES` (1 GiB) free. A staged file is the sender's, used once, and removed after an hour; a person may have at most `ONTOPOC_STAGED_FILES` (100, also the most files one upload takes) of them and `ONTOPOC_STAGED_BYTES` (unset: that many files at the upload limit) together; past that a new one is refused in words, and the page discards what it staged when an upload is let go. Above the demo's limits (10 MB or 1,000,000 cells for a file, 500,000 rows for a pull) a file cannot update a dataset by key or be previewed, a new version is not compared with the one before it row by row, and the write waits for one of the slots above.

## 5. What to watch in permissions

- **A row rule covers one dataset.** A row rule on an object type limits the rows of the types that read the same dataset. If another dataset holds the same IDs or amounts (for example, the order lines table also has the customer ID), those types need their own lists or row rules.
- **Row rules by a person's attribute.** A rule "Everyone, by their own attribute" (for example Region = their own Department) covers everyone. Admins fill in people's attributes on the Users page; a change takes effect at once and is logged. A person with no value for that attribute sees no rows under this rule. Before a pilot, fill in everyone's attributes first, then add the rule.
- **Who may see a property.** An admin can make a property visible only to the people ticked (at the bottom of the Permissions page). For anyone not ticked, the type is as if it had no such property: it is not on the pages, in explore, charts, Q&A or the relation graph, and the views, derived properties, relations and actions that read it are hidden too. The type's dataset can be opened only by people who can see all its properties, and they cannot define or confirm anything on this type either. A key column cannot be hidden on its own. Changes are recorded in the type's log.
- **Notify on approval.** An action can name who to notify on approval: named people, by a person's attribute (a column of this row = a person's attribute), or by a person's attribute through a relation. It can also say how (in-app, by e-mail or both) and only when conditions on the changed object hold (a property compared, or a count, sum, average, smallest or largest over one relation). Once a change is approved and its conditions hold, an entry appears on the recipients' Notifications page and/or an e-mail goes out, only to people who can read that row, every column the notice quotes and everything its conditions read; the approver does not get one. A condition, and how each run came out, are shown only to people who can read every column and row it reads; others see "a condition you can't see" and cannot change the notice. Every run is recorded per person (sent, queued, failed, or skipped: no access, no address) and logged.
- **E-mail.** Off until an admin sets up the mail server (SMTP) on the Settings page: host, port, from address, STARTTLS, SSL or none (none only for a server on this machine when there is a password). The password is sealed with `sources.key` like a data source's and never shown, logged or returned. A person's address is their `email` attribute on the Users page. E-mail is never sent from the request that made it: an approval or a watch run only queues it, and one sender thread in the service sends each message once, within 20 seconds in all, with no retries. A failure is recorded with a fixed reason (connect_failed, tls_failed, auth_failed, rejected_recipient, rejected_message, send_failed, timeout) and the server's status number, never the server's own words. A message cut off because the service stopped is marked interrupted and not sent again; e-mail still queued goes out after the next start.
- **Watches.** A builder can watch a confirmed number (a type or view, a measure, a threshold or "changed by more than N") and name who hears; a viewer can subscribe to a watch they can read. A watch is worked out again after each new version of the data it reads (an upload, a pull or schedule, a pipeline, an approved change) or on Check now; it writes nothing but its own run record. If what it reads waits for confirmation it says so instead of giving a number.
- **Choices for an action's parameters.** A property an action changes can be limited to "choose only from one column of an object type" (for example 订单.客户编号 chosen from 客户.客户编号: an order's customer ID chosen from the customers' IDs). The form lists only values in rows this person can see, and they are checked again on submit and on approval. This is part of the action's definition; changing it means confirming it again.
- **The earlier screen is only for people with no limits.** The earlier screen organised by run (`legacy.html`, `/api/ontology/*`) keeps whole tables and does not filter by lists or row rules. Only admins, and builders not limited by any list or row rule, can open it; everyone else uses the team app.
- **REST API sources: the allow list.** An admin can add a source that reads a JSON endpoint (Sources → Add REST source), but only on a host the operator names in `ONTOPOC_REST_HOSTS` on the machine that runs the service: a comma-separated list of host names, IP addresses and CIDR networks, each with an optional port, for example `ONTOPOC_REST_HOSTS=api.example.com, erp.internal.example:8443, 10.20.0.0/16`. An entry without a port allows ports 80 and 443 only; another port must be written (`host:port`, `[::1]:8080`, `10.20.0.0/16:8443`). Empty or unset, no REST source can be saved or pulled. The list is read on every request, so a host taken off it stops working at the next pull. Each host is checked after DNS resolution, again on every redirect and next-page link (a redirect off the list is refused), and the address checked is the one dialled. A host that resolves to a private, loopback or link-local address is refused unless that address or its network is on the list too (so `127.0.0.1` works only when listed); the cloud metadata addresses are refused even when listed. An address whose query string holds a parameter named like a key is refused: any name holding `key`, `token`, `secret`, `session`, `jwt` or `signature` (case-insensitive, so `appkey` and `clientSecret` too), or named `password`, `auth`, `sig` and the like: choose the query parameter option instead. The token, header key or query key is sealed with the same key file as database passwords (`sources.key`), is sent only to the configured host, and never appears in a page, an error, the pull history or the log; values a server echoes it into are replaced with `***` and counted. Each request is cut off at its time limit or the pull's deadline, whichever comes first, however slowly the server sends; all pages of one pull together are capped at 50 MB by default (`max_total_bytes`, up to 200 MB), and reaching it stops the pull or is reported, as the page cap is. Only a person signed in to the page sets up, tests or pulls a source or makes a source's schedule: an API token is refused, for databases too.
- **Outside MCP tools: an allow list of its own.** An admin can register an outside MCP server whose tools an agent profile may call (see [DETAILS](DETAILS.md)), but only on a host the operator names in `ONTOPOC_MCP_HOSTS` on the machine that runs the service, written as `ONTOPOC_REST_HOSTS` is: comma-separated host names, IP addresses and CIDR networks, each with an optional port, for example `ONTOPOC_MCP_HOSTS=tools.example.com, 10.30.0.0/16:8443`. An entry without a port allows ports 80 and 443 only; another port must be written. Empty or unset, no outside tool may be called. The list is read on every request, so a host taken off it stops working at the next call. Each host is checked after DNS resolution and again on every redirect, and the address checked is the one dialled; a private, loopback or link-local address must be named itself, and the cloud metadata addresses are refused even when listed. The service speaks MCP streamable HTTP and HTTP+SSE only, and never starts a local process for a tool. A server's secret is sealed with `sources.key`, like the source passwords: back it up with `workspace.sqlite`. Only an admin signed in to the page registers, tests, changes or deletes a server: an API token is refused.
- **Upload limits.** 10 MB for one file or one upload in total; at most 1 million cells in one CSV or Excel file; at most 50 MB for an Excel file once unpacked. Past these, it says why; split the data into several files.
- **Sign-in attempts.** 50 wrong attempts on one account within an hour lock it for 15 minutes, admins included. If you forget the password, use `reset-password` on the machine that runs the service.
- **Write-back: an allow list of its own.** An action's write-back (see [DETAILS](DETAILS.md)) sends only to a host the operator names in `ONTOPOC_WRITEBACK_HOSTS` on the machine that runs the service: comma-separated host names, IP addresses and CIDR networks, each with an optional port, for example `ONTOPOC_WRITEBACK_HOSTS=hooks.example.com, erp.internal.example:8443, 10.20.0.0/16`. An entry without a port allows ports 80 and 443 only; another port must be written (`host:port`, `[::1]:8080`, `10.20.0.0/16:8443`). Every address a host name resolves to is checked when the write-back is saved and again on every attempt (the checked address is the one dialled), and on every redirect; a private, loopback or link-local address must be named itself (127.0.0.1 only when the list says 127.0.0.1), and the cloud metadata addresses and names are refused whatever the list says (a name already when it is saved). Only a 307 or 308 redirect is followed, only to the same scheme, host and port; any other redirect ends the send. Each send carries an `Idempotency-Key` header, the same on every try and resend of it, for the receiver to drop repeats. Empty or unset, no write-back can be saved or sent. The list is read on every request, so a change takes effect without a restart. It is not `ONTOPOC_REST_HOSTS` (the REST source's list, same syntax) on purpose: reading data from a host and sending the team's rows to it are different grants, and one shared list would make every allowed data source a destination without anyone deciding so. The secret header values are sealed with `sources.key`, like the source passwords: back it up with `workspace.sqlite`.

## 6. Checks before going live

```bash
curl -s https://ontopoc.example.com/api/ontology/health      # {"ok": true}
PYTHONPATH=src:. python3 scripts/real_model_check.py --out /tmp/check   # checks the real model against SQL on the bundled data; only a wrong number counts as a failure
```

## 7. The public demo's watch

`.github/workflows/demo-watch.yml` checks the public demo every 30 minutes (and on Run workflow). It runs `deploy/demo/watch.sh`, which GETs the home page and `/api/ontology/health`: up means 200 on both and the health JSON saying `"ok": true`. A failure is tried twice more, 30 s apart, so one blip opens nothing. When the demo is down, it opens one issue labelled `demo-down` with the time, both status codes and the first 300 bytes of each response, and while it stays down, comments on that issue at most once every 6 hours (counted from the last comment), so a long outage does not notify every 30 minutes. When it is back, it comments "Back up" with the time and closes that issue. It uses only the built-in `GITHUB_TOKEN` (issues: write, contents: read). The demo's address is the `DEMO_URL` value at the top of the workflow: a new domain is that one edit. To check by hand: `sh deploy/demo/watch.sh https://<demo address>` (exit 0 up, 1 down).

**Planned maintenance:** set the repository variable `DEMO_WATCH_OFF` to `1` (Settings → Secrets and variables → Actions → Variables) before you start; scheduled and manual runs are then both skipped. Delete the variable when the demo is back.

GitHub turns off scheduled workflows in a public repository after 60 days with no repository activity; the Actions tab then shows the watch as disabled, and Enable workflow turns it back on.
