# OntoPoc pilot quick start (one page)

For a team of 3 to 8 (ops, finance, data) running a 2-week pilot on one machine. Needs Python 3.11+ and Node 22+.

## 1. Install and start

```bash
git clone https://github.com/Longado/ontopoc.git && cd ontopoc
scripts/ontopoc-start.sh
```

The script sets up a virtual environment, builds the page, asks you for the first admin's name and a password (12 characters or more), and starts the service at **http://127.0.0.1:8767**. Run it again any time to start the service again.

If the script is not in your checkout yet, do it by hand (see the main [README.md](../../README.md)): `python3 -m venv .venv && . .venv/bin/activate && pip install -e '.[sources]'`, then `(cd landing-page && npm ci && npm run build)`, then `PYTHONPATH=src python3 -m ontology_poc_generator.accounts create-admin`, then `PYTHONPATH=src python3 -m ontology_poc_generator.ontology_server`. You can also skip `create-admin`: on a service with no account yet, the page asks for the one-time setup code the service prints in its log (and writes to `first-admin-code` in its data folder), then a name and a password, and makes the first admin. See [DEPLOY.md](../DEPLOY.md#1-accounts).

The service listens on this machine only. For teammates on other computers, put an HTTPS proxy in front of it ([docs/DEPLOY.md](../DEPLOY.md) has Caddy and nginx snippets and the `--origin` setting); do not open port 8767 to the network.

## 2. Add teammates and roles

Sign in as the admin, then **Settings > Users > New user**. The dialog gives you a message with the sign-in address, username and an initial password to send to that person (shown once). They must choose a new password at first sign-in.

| Role | Can |
|---|---|
| Viewer | Read and ask questions; cannot see raw data rows |
| Builder | Also upload data, create object types and pipelines, and confirm what others built |
| Admin | Also manage users, connect databases, set permissions |

**Make at least two Builders.** A definition is confirmed by a different builder than the one who proposed it; with a single builder, the service lets that person confirm and the log says so. For a pilot, a good split is 2 to 3 Builders (whoever knows the data) and the rest Viewers who ask questions.

## 3. Model key (optional)

```bash
export OPENROUTER_API_KEY=your-key     # or DEEPSEEK_API_KEY; set it in the terminal that starts the service
```

Never write the key into a file or paste it into chat. **Without a key**, uploads, definitions, confirmation, the review queue and the checks all work. What turns off: suggestions of object types, drafted meanings, and the Assistant's natural-language answers (it says the key is missing). The model sees names, types, meanings and values of low-variety columns, never rows.

## 4. Where data lives and backups

With `scripts/ontopoc-start.sh` everything is in `~/.ontopoc/data` (or `ONTOPOC_DATA_DIR`); started by hand, it is `output/ontology-runs/` in the checkout (or the folder you pass as `--data-dir`):

| File | What it is |
|---|---|
| `workspace.sqlite` | All datasets and versions, definitions, confirmations, answers, logs, and the accounts' password hashes |
| `sources.key` | The key that seals database passwords. Lose it and database sources must be re-entered |

Back up both **with the service stopped**, or run `sqlite3 workspace.sqlite ".backup /path/to/backup.sqlite"`. Keep backups where only you can read them: the sqlite file contains password hashes. Upload limit: 10 MB per upload; a table at most 1 million cells.

## 4b. Reading from MySQL, PostgreSQL or SQL Server

Admins add a database under **Data > Sources** (needs `pip install -e '.[sources]'`, which the start script does). Give OntoPoc a read-only account. Each table becomes a dataset; **Update by key** keeps rows that vanished from the table, **Replace whole table** mirrors it.

Encryption is **None** by default for a database on the same machine and **Required** otherwise. "Required (verify certificate)" checks the server's certificate *and its host name*. MySQL's auto-generated certificate has no host name, so it never passes, even when you paste its CA. For a database on another machine, have the DBA install a certificate issued for the host name you connect to (from your company CA; paste that CA in the source form).

**SQL Server** (default port 1433; a named instance listens on a port of its own, so ask the DBA for it) goes through python-tds, a pure-Python driver in the same `[sources]` extra. Give OntoPoc a login whose database user is only in `db_datareader`, or one granted SELECT on the tables and views it needs and nothing else: **the login's rights are the boundary.** SQL Server has no read-only session, so OntoPoc adds defence in depth on its side: every statement it sends is checked to be one SELECT that writes nothing, the login asks for read-only intent, nothing is ever committed, and a statement that runs past 60 seconds of wall-clock time is cancelled. None of that replaces a read-only login; the connection test says when the account can write. Two limits: encryption is TLS 1.2 only (TDS 8 strict encryption, which needs TLS 1.3, is not supported), with the certificate and host name checked as above (the fallback certificate SQL Server makes for itself when none is installed never passes); and a login the server routes to another server (read-only routing on an availability group listener, or a redirect) is refused rather than followed, since that address was never checked: connect to the replica's own address instead. If the driver is not installed, the source guide shows SQL Server as unavailable and names the package.

## 4c. Starting from a dbt project

If your tables are already described in dbt, upload them as datasets, then on **Object types** choose **Import from dbt** and pick the `target/manifest.json` that `dbt parse` or `dbt compile` writes (at most 20 MB). OntoPoc reads each model's name and its `unique`, `not_null`, `relationships` and `accepted_values` tests, and nothing else: not SQL, descriptions, column types, sources, seeds, snapshots, metrics or the semantic layer, and it never connects to your warehouse or runs dbt. A model whose name matches a dataset (letter case aside) and has one column with both `unique` and `not_null` becomes a proposed object type keyed on that column; a `relationships` test becomes a proposed many-to-one relation; `accepted_values` columns are listed as codes whose meanings you still write. The preview shows what would be proposed and what is skipped, with the reason, before anything is written. Everything goes through the same checks as the forms and waits for a second builder to confirm; importing the same manifest again leaves what is already there alone. At most 50 proposals are written per import.

## 5. Next

Run [FIRST_DEFINITION.md](FIRST_DEFINITION.md) with the sample data in [sample/](sample/), then follow the schedule in [README.md](README.md). The **Send feedback** link in the avatar menu (top right) opens the feedback page; set `ONTOPOC_FEEDBACK_URL` before starting the service to point it at your own form or chat.
