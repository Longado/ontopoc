# Running it for a team: deployment notes

[中文](DEPLOY.zh.md)

The service listens on this machine only (127.0.0.1:8767) and does not do HTTPS. For a few people, put a proxy that does HTTPS in front of it, and keep the service and the data on this machine. Follow the steps below in order.

## One command to install (Mac / Linux, to try it out)

```bash
git clone https://github.com/Longado/ontopoc.git && cd ontopoc && ./scripts/ontopoc-start.sh
```

The script checks for Python 3.11+ and Node, creates `.venv`, installs the dependencies, builds the page, asks you to create an admin on the first run, and then the service serves the page itself: open `http://127.0.0.1:8767/`. Data lives in `~/.ontopoc/data` (change it with `ONTOPOC_DATA_DIR`), and the port changes with `ONTOPOC_PORT`. Running it again skips the steps already done. Without `OPENROUTER_API_KEY` / `DEEPSEEK_API_KEY`, the meaning and suggestion features are off and everything else works. To run it for a team with HTTPS, carry on with the steps below (`--page-dir` can be added to the start command below too).

## 1. Accounts

Create the first admin on the machine that runs the service (there is no default account or password):

```bash
PYTHONPATH=src python3 -m ontology_poc_generator.accounts create-admin    # 问账号和密码（至少 12 个字符）；忘了用同一工具的 reset-password
```

(The comment says: it asks for the account and password, at least 12 characters; if you forget it, use `reset-password` in the same tool.)

The admin creates everyone else on the Users page. A **viewer** can only look and ask; a **builder** can also upload data, change definitions and confirm other people's definitions; an **admin** can also manage people, sources and permissions. A new account must change its temporary password on first sign-in. There are two kinds of token. One a person makes on My account works within that person's role, but in the team app it cannot confirm, approve or record a checked number (the person must do those signed in to the page); it is for their own scripts. One an admin issues for someone on the AI tool access page is read-only by default and expires after 90 days; it is for outside agents.

## 2. Model key

The key lives only in the environment of the process that starts the service, never in a file:

```bash
export OPENROUTER_API_KEY=...    # 或 DEEPSEEK_API_KEY；只有 OpenRouter 时默认用 deepseek/deepseek-v4.1-flash
```

(The comment says: or `DEEPSEEK_API_KEY`; with OpenRouter only, the default model is `deepseek/deepseek-v4.1-flash`.)

If you keep keys in the Keychain on this machine, you can use `hk run "OpenRouter" -- <the command that starts the service>`, and the key goes only into that command's environment. If the model name and the endpoint do not match when the service starts, the first line it prints says so.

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
    proxy_set_header X-Forwarded-For $remote_addr;    # 覆盖成代理看到的来访地址，不要追加客户端自己写的
}
```

(The comment says: overwrite it with the address the proxy sees; do not append to what the client wrote.)

The service trusts only the last address in X-Forwarded-For, and counts sign-in attempts by it. So the proxy must overwrite this header (nginx as above), or append the address it saw itself at the end, as Caddy does. Do not let clients reach port 8767 directly.

`--no-auth` (sign-in turned off) is only for trying it out on your own machine; together with `--origin` it is refused.

## 4. Data and backups

Two things in the data folder must be backed up together:

| File | What it is |
|---|---|
| `workspace.sqlite` | All datasets, definitions, confirmation records, answers and logs, plus the accounts' password hashes and sign-in sessions |
| `sources.key` | The key that seals the source passwords. Without it, the source passwords cannot be read and must be entered again |

Only the system account that runs the service may read and write these two files (the service tightens their permissions when it starts). Keep backups somewhere only you can read too: copying `workspace.sqlite` hands over the password hashes. Stop the service before backing up, or use `sqlite3 workspace.sqlite ".backup /path/backup.sqlite"`.

## 5. What to watch in permissions

- **A row rule covers one dataset.** A row rule on an object type limits the rows of the types that read the same dataset. If another dataset holds the same numbers or amounts (for example, the order lines table also has the customer number), those types need their own lists or row rules.
- **Row rules by a person's attribute.** A rule "Everyone, by their own attribute" (for example Region = their own Department) covers everyone. Admins fill in people's attributes on the Users page; a change takes effect at once and is logged. A person with no value for that attribute sees no rows under this rule. Before a pilot, fill in everyone's attributes first, then add the rule.
- **Who may see a property.** An admin can make a property visible only to the people ticked (at the bottom of the Permissions page). For anyone not ticked, the type is as if it had no such property: it is not on the pages, in explore, charts, Q&A or the relation graph, and the views, derived properties, relations and actions that read it are hidden too. The type's dataset can be opened only by people who can see all its properties, and they cannot define or confirm anything on this type either. A key column cannot be hidden on its own. Changes are recorded in the type's log.
- **Notify on approval.** An action can name who to notify on approval: named people, by a person's attribute (a column of this row = a person's attribute), or by a person's attribute through a relation. Once a change is approved, an entry appears on the recipients' Notifications page, sent only to people who can see that row; the approver does not get one. It is in-app only, no email.
- **Choices for an action's parameters.** A property an action changes can be limited to "choose only from one column of an object type" (for example 订单.客户编号 chosen from 客户.客户编号, an order's customer number from the customers' numbers). The form lists only values in rows this person can see, and they are checked again on submit and on approval. This is part of the action's definition; changing it means confirming it again.
- **The earlier screen is only for people with no limits.** The earlier screen organised by run (`legacy.html`, `/api/ontology/*`) keeps whole tables and does not filter by lists or row rules. Only admins, and builders not limited by any list or row rule, can open it; everyone else uses the team app.
- **Upload limits.** 10 MB for one file or one upload in total; at most 1 million cells in one CSV or Excel file; at most 50 MB for an Excel file once unpacked. Past these, it says why; split the data into several files.
- **Sign-in attempts.** 50 wrong attempts on one account within an hour lock it for 15 minutes, admins included. If you forget the password, use `reset-password` on the machine that runs the service.

## 6. Checks before going live

```bash
curl -s https://ontopoc.example.com/api/ontology/health      # {"ok": true}
PYTHONPATH=src:. python3 scripts/real_model_check.py --out /tmp/check   # 在内置数据上对照 SQL 检查真实模型；只有错数才算失败
```

(The second comment says: checks the real model against SQL on the bundled data; only a wrong number counts as a failure.)
