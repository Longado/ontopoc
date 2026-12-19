# 给一个团队用：部署要点

[English](DEPLOY.md)

服务本身只听本机（127.0.0.1:8767），不处理 HTTPS。给几个人用时，前面放一个做 HTTPS 的代理，服务和数据都留在这台机器上。下面按顺序做。

## 一条命令装好（Mac / Linux，先试用）

```bash
git clone https://github.com/Longado/ontopoc.git && cd ontopoc && ./scripts/ontopoc-start.sh
```

脚本会检查 Python 3.11+ 和 Node，建 `.venv`、装依赖、构建页面，第一次运行时让你建管理员，然后由服务自己提供页面，打开 `http://127.0.0.1:8767/` 即可。数据在 `~/.ontopoc/data`（`ONTOPOC_DATA_DIR` 可改），端口用 `ONTOPOC_PORT` 改。再次运行会跳过已完成的步骤。没设 `OPENROUTER_API_KEY` / `DEEPSEEK_API_KEY` 时，含义和建议功能关闭，其余照常。要给团队用、加 HTTPS，继续看下面的步骤（`--page-dir` 同样可以接在下面的启动命令后）。

## 1. 账号

没有默认账号和密码。第一个管理员有两种建法：

- **在页面上用设置码建。** 还没有账号时，服务每次启动都会生成一个一次性设置码，打在日志里（`No accounts yet. Open the page and make the first admin with this one-time setup code: ...`），同时写进数据目录里的 `first-admin-code` 文件，只有服务的账号能读。打开页面，输入设置码、账号和密码（至少 12 个字符），管理员就建好并已登录。设置码不会经 HTTP 发出。它只能用一次，30 分钟内有效，服务重启后失效，重启会生成新的。输错设置码和输错密码一样计数（同一地址试 5 次后要等，等待从 1 分钟起加倍；一小时内各处合计试 50 次，设置锁 15 分钟）。次数记在工作区里，重启服务不会解除锁定，重启只换一个新的设置码；下面终端里的 `create-admin` 任何时候都能用，锁没锁都一样。只要有了任何账号，设置接口就回 404，也不再生成设置码。服务开在公网上时，起来后尽快建管理员，缩短这段时间；陌生人打开页面也还要有设置码。
- **在服务所在的机器上用终端建**（一直可用，不要设置码）：

```bash
PYTHONPATH=src python3 -m ontology_poc_generator.accounts create-admin    # 问账号和密码（至少 12 个字符）；忘了用同一工具的 reset-password
```

终端的语言环境是英文（`LANG=en_US.UTF-8`）时这个工具说英文，否则说中文；`--lang en` 或 `--lang zh` 可以指定。公开演示站（`deploy/demo`）在服务启动前就建好了管理员，所以不会出现设置页。种子把这个管理员的密码写在演示数据文件夹里的 `demo-admin-password.txt`（只有所有者能读，不写进日志）；第一次登录后请删掉这个文件。

其他人由管理员在页面“用户”里建：**查看**只能看和提问，**建设**还能上传数据、改定义、确认别人的定义，**管理员**还能管人、数据源和权限。新账号第一次登录必须先改掉临时密码。令牌有两种：自己在“我的账号”里建的，在本人的角色范围内办事，但在团队应用里不能确认、批准或记核对过的数（这些要本人登录页面来做），给自己的脚本用；管理员在“智能体”页替某个人发的，默认只读、90 天到期，给外部智能体用。

## 2. 模型 key

key 只放在启动服务的那个进程的环境变量里，不写进任何文件：

```bash
export OPENROUTER_API_KEY=...    # 或 DEEPSEEK_API_KEY；只有 OpenRouter 时默认用 deepseek/deepseek-v4.1-flash
```

本机用钥匙串管理 key 时，可以用 `hk run "OpenRouter" -- <启动服务的命令>`，key 只进这条命令的环境。服务启动时如果模型名和接口对不上，会在第一行说明。

**上限、份额和关闭开关。** 每次模型调用都记在 `workspace.sqlite` 里（谁问的、产品的哪一处、发出了哪些列名、词元数、结果；从不含提示词、回答或取值）。管理员可以用 `POST /api/workspace/model/limits`（`{cap_tokens, off, share_pct}`；只有在页面上登录的管理员，令牌不行）设置：整个组织每个日历月（UTC）可用的词元**上限**（`null` 即默认，不设上限）、一个人可以用掉上限的**份额**（1 到 100 个百分点，默认 20；定时任务算建它的人，令牌算它背后的人）和**关闭开关**。每次调用都从文件里读这三项，所以跨进程有效，并会拦住后台提问、定时任务、构建任务、外部智能体的提问和管道的下一批行；关闭优先于上限。一次调用如果会超过上限或份额，或开关已关，就不会发出：提问的人收到一句白话的 503，`code` 为 `model_cap` 或 `model_off`（关闭会把这个人这小时的提问次数退回，上限不退），记录里每人每分钟最多留一行这样的拒绝。每次修改在审计日志里是一条链式行，带修改前后的值。本月用量是已结算的加上在途调用预留的；调用一直没回来的预留 15 分钟后清掉。**升级后，把用到数据目录的每个进程都停掉再启动：**仍在跑旧版本的进程不会按上限预留，也不读关闭开关。

## 3. 启动服务和 HTTPS 代理

```bash
PYTHONPATH=src python3 -m ontology_poc_generator.ontology_server \
  --data-dir /srv/ontopoc/data \
  --origin https://ontopoc.example.com
```

- `--origin`：页面所在的地址。只有这个地址发来的写请求会被接受；配了 https 的地址后，登录 cookie 带 Secure。可以写多个。
- `--trusted-proxy`：哪个地址的代理可以信。配了 https 的 `--origin` 时默认只信本机，代理和服务在同一台机器上就不用写。
- 页面在 `landing-page` 里用 `npm run build` 打包到 `landing-page/dist/client/`，由代理直接发出（团队应用是 `index.html`，早期界面是 `legacy.html`）；`/api/` 开头的请求转给服务。

Caddy：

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

nginx（只列转发那一段）：

```
location /api/ {
    proxy_pass http://127.0.0.1:8767;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-For $remote_addr;    # 覆盖成代理看到的来访地址，不要追加客户端自己写的
}
```

服务只信 X-Forwarded-For 的最后一个地址，并按它算登录次数限制，所以代理必须覆盖这个头（nginx 如上），或者像 Caddy 那样在末尾追加它自己看到的地址。不要让客户端能直接连到 8767 端口。

`--no-auth`（关掉登录）只给自己机器上的试用，和 `--origin` 一起用会被拒绝。

### 管道里的 Python 步骤（可选）

不装、管理员不在“设置”里打开，就不运行；公开演示站从不运行。建设者写的 Python 代码在沙箱里对一个步骤的行运行（为 WASI 编译的 CPython，在 wasmtime 里，放在子进程中；不能联网、不能读写文件、不能开别的进程）。要在这台机器上用：

```bash
pip install --require-hashes -r requirements/python-step.txt          # wasmtime 48.0.0，按哈希核对
python -m ontology_poc_generator.pipeline_python install                # 固定版本的 CPython 3.15.2 WASI 构建，按 sha256 核对，放到 ~/.cache/ontopoc/python-wasi
python -m ontology_poc_generator.pipeline_python check                  # {"available": true, ...}，或者说出为什么不行
```

CPU 限额（5 秒）用 wasmtime 的燃料计，每秒多少燃料按架构（`platform.machine()`）取实测值：aarch64 每秒 2.3e10，x86_64 每秒 2.5e9（2026-12-08 在 GCE e2-small、Intel Xeon @ 2.20GHz 上测得 2.51e9–2.89e9，中位数 2.7e9）；没测过的架构取最低值，限额只会提早停。运行环境每次启动编译一次：在单独的子进程里，CPU 限额 120 秒；有工作区打开了 Python 步骤时在启动时编译，否则在第一次用时编译。编译结果放进 `~/.cache/ontopoc/python-wasi-compiled`（或 `ONTOPOC_PYTHON_COMPILED`）下一个新建的私有目录。这个目录要属于服务的用户，上面各级目录都不能让别人写（所以不能放在 `/tmp`）。退出时删掉，从不复用。同一个用户的几个服务可以共用这个文件夹：各自的目录各自留着，之后启动的服务只删掉已经停了的服务留下的目录。在那台 e2-small 上编译用了约 18 秒（17.5 秒 CPU），日志里记一行（`python steps: compiled ...`）；之后一个简单的步骤用 0.8 秒。测量细节见 [design/PYTHON-STEP.md](design/PYTHON-STEP.md) 第 4 节。

想放到别处，设 `ONTOPOC_PYTHON_RUNTIME`（`install` 和服务要用同一个值）。没有网络时，给它发布包：`... pipeline_python install python-3.15.2-wasi_sdk-33.zip`。Docker 镜像只有用 `--build-arg PYTHON_STEP=1` 构建时才带上它。限额、记录了什么、威胁模型见 [design/PYTHON-STEP.md](design/PYTHON-STEP.md)（英文）。

## 4. 数据和备份

数据目录里要一起备份的两样：

| 文件 | 是什么 |
|---|---|
| `workspace.sqlite` | 全部数据集、定义、确认记录、回答、日志，以及账号的密码哈希和登录会话 |
| `sources.key` | 封存数据源密码的钥匙。没有它，数据源的密码读不出来，要重新填 |

两样文件只给运行服务的那个系统账号读写（服务启动时会收紧权限）。备份同样要放在只有自己能读的地方：拷走 `workspace.sqlite` 等于把密码哈希交了出去。请用下面的备份命令，不要手工拷文件。这个文件用 SQLite 的预写日志（WAL）模式：服务运行时，最近的提交可能还在旁边的 `workspace.sqlite-wal` 里，运行中只拷 `workspace.sqlite` 一个文件会漏掉它们；备份命令把两个当作同一个快照一起读。数据目录要放在本机磁盘上：日志要用共享内存，网络文件系统给不了。

**备份、恢复和检查（`ontopoc backup`、`ontopoc verify-backup`、`ontopoc restore`）。** 用运行服务的那个用户，在放数据的那台机器上运行，不要用 root（用 root 会被拒绝：只读地打开 WAL 文件会在旁边留下 `-wal`、`-shm`，root 创建的这两个文件服务就改不了）。没有网页、HTTP 接口或 MCP 工具能做这件事。

```bash
ontopoc backup --data-dir ~/.ontopoc/data --to /srv/backups/ontopoc --keep 14 --verify
ontopoc verify-backup /srv/backups/ontopoc/ontopoc-backup-20260101T021700Z-ab12 [--key /safe/place/sources.key] [--json]
ontopoc restore /srv/backups/ontopoc/ontopoc-backup-20260101T021700Z-ab12 --data-dir ~/.ontopoc/restored [--key /safe/place/sources.key]
```

- **备份是什么。** `--to` 下的一个文件夹 `ontopoc-backup-<UTC 时间>-<4 位十六进制>`，服务运行时就能做（不停服务，也不往服务的数据目录里写）：`workspace.sqlite`（一份一致的拷贝）、`files/`（运行文件和它们的文件夹，视图要用）和 `MANIFEST.json`（每个文件的大小和 sha256、计数，不含名称或数据）。文件夹定名之前，拷贝会被读回来检查：哈希、完整性、审计日志的哈希链。备份失败不留任何东西。`jobs/`、`staged/`、`model_calls.jsonl`、`first-admin-code` 和升级留下的 `workspace.sqlite.before-v<N>` 不在备份里；数据目录里其他不认识的名字会被跳过并给出提示。
- **钥匙不在备份里。** `sources.key` 从不被复制进去。请把这个 32 字节的文件一次性存到另一个地方，和备份分开（密码管理器或密钥库；至少放在同一块加密盘的另一个文件夹）。数据库拷贝加上钥匙能打开所有封存的口令；和钥匙分开，封存的值什么也看不出来。没有钥匙也能恢复，但数据源、邮件密码、外部 MCP 服务器和回写目标的口令要重新填（恢复报告会说有几个）。给 restore 和 verify-backup 加 `--key`，可检查存着的钥匙能不能打开它们。
- **这个文件夹有多敏感。** 备份文件夹和线上的工作区文件一样敏感：里面有账号的密码哈希、登录记录和全部数据集。请只让自己能读写（备份文件夹不属于你或别人可写，命令会拒绝），把它复制到加密或有访问控制的存储、离开这台机器，不要只放在同一块磁盘上。清单里的哈希只能发现损坏，发现不了篡改：**能往备份文件夹写文件的人，可以把数据库和清单一起改掉，恢复后就是管理员。** 请限制谁能往那里写。
- **保留 N 份。** `--keep N`（N 至少为 1）保留最新的 N 份备份（含这次新做的），在一次成功的备份之后才删除更早的，失败时绝不删。只删名字像备份、是真正的文件夹、属于你、里面有清单的文件夹；链接、别人的文件夹或其他东西都留着，并在提示里说明。不加 `--keep` 就从不删除。
- **恢复。** 恢复到不存在的文件夹（建成 0700），或你自己的、里面没有 `workspace.sqlite`、`sources.key` 和运行文件的现有文件夹。没有 `--force`：要替换现有安装，先停掉用它的服务、把旧文件夹移开（这也是回退办法）。旧版本 OntoPoc 做的备份会被升级到当前版本，并留下它自己的 `workspace.sqlite.before-v<N>`。所有人都会被退出登录（拷贝里的会话被删掉），审计日志加一行 `restore`。API 令牌保留，报告里给出数量；如果备份可能过旧或已被偷走，请在用户页吊销。备份里的数据库如果带有本版本不会建立的触发器、视图、索引或表，会被拒绝（可能被人改过）；运行视图会被删掉，再由运行文件重建。
- **检查。** `ontopoc verify-backup` 在备份所在的文件夹下的私有临时文件夹里打开备份的一份拷贝（所以那里要有约三倍备份大小的空闲空间），检查清单、每个哈希、数据库的结构、完整性、审计链，以及它能不能正常打开；只输出计数，不输出名称、行或路径。每周对最新的备份跑一次；这一步，加上在备用文件夹里演练一次恢复，就是备份可用的证明。退出码：0 通过，1 检查失败，2 用法错误，3 文件比这个 OntoPoc 新，4 给的是链接而不是文件夹（链接不会被跟随）。
- **同一块磁盘不算备份。** `--to` 和数据在同一块磁盘上时命令会提示。恢复点就是你两次运行的间隔；恢复时间就是 `verify-backup` 在你自己的文件上跑出来的时间。

*用系统自己的定时器来跑*（不用服务里的：服务停了备份也要能跑）：

```cron
# cron，用服务的用户（crontab -e）：每天 02:17，保留 14 份，每份都演练检查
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

再加一个每周的定时器（`OnCalendar=weekly`），运行 `ExecStart` 为 `ontopoc verify-backup <最新的文件夹>` 的 `.service`；最新的文件夹用 `ls -d /srv/backups/ontopoc/ontopoc-backup-* | tail -1` 找。

*在 Docker 里*，服务以 uid 10001 运行，所以备份文件夹必须是这个 uid 拥有的卷（root 拥有的会被命令拒绝）：`docker run --rm -v ontopoc-backups:/backups alpine chown 10001 /backups && chmod 700 /backups`，再把 `ontopoc-backups:/backups` 加到服务的卷里，然后运行

```bash
docker compose exec -T ontopoc ontopoc backup --data-dir /data --to /backups --keep 14 --verify
docker cp ontopoc:/data/sources.key /safe/place/sources.key   # 只做一次，存到另一个地方
```

之后把备份文件夹复制出这台机器（`docker cp`，或同步这个卷），钥匙和它分开保管。

**升级：结构版本与备份。** `workspace.sqlite` 带一个结构版本（SQLite 的 `PRAGMA user_version`，可用 `sqlite3 workspace.sqlite "PRAGMA user_version"` 查看）。在有版本之前做的文件读出来是 0，这个版本第一次打开时静默记为 1，并在审计日志里写一行 `schema_upgrade`（署名 OntoPoc）。以后的版本改了文件结构，升级后的第一次启动会先在旁边做一份私有备份 `workspace.sqlite.before-v<N>`（N 是文件原来的版本），再在一个事务里完成升级。备份权限 0600，因为里面有和文件一样的密码哈希和加密的来源口令；`sources.key` 不会被复制。同名备份已经存在时不覆盖，新的叫 `workspace.sqlite.before-v<N>.<UTC 时间>`。OntoPoc 不会删除这些备份：确认升级无误后自行删除；要退回，先停服务，再把备份放回成 `workspace.sqlite`。只有数据目录属于运行服务的用户、且组和其他人都不可写（用 `chmod 700`）时才会备份和升级；否则启动停止，提示里写明目录，文件保持原样。某一步失败会整体回滚：文件仍是旧版本，提示里写明是哪一步。

**文件比程序新。** 文件的版本高于程序认得的版本时（例如退回旧版本后），程序拒绝打开：服务不启动，只打印一条中英文提示，写明两个版本（“这个工作区文件的结构版本是 3，当前的 OntoPoc（x.y.z）最高只认到 2。请用更新的 OntoPoc 打开它。没有做任何改动。”），并以非零退出码结束，文件里什么也不写。请重新启动更新的版本，或还原一份这个版本认得的 `.before-v<N>` 备份。这项检查加入之前的版本不会拒绝：不要用它们去打开已被更新版本打开过的文件。

**升级后重启旧进程。** 版本只在进程打开文件时检查。新版本升级文件时，仍在运行旧版本的服务并不知道，会继续按旧规则写（文件自身结构里的约束对它仍有效；只写在新程序里的约束则管不到它）。每次升级后，把用到这个数据目录的所有进程（服务、`reset-password`、各种脚本）都停掉再启动，使它们都是新版本。

**同时计算的回答数。** 问答和本体查询的回答能在 SQLite 里算的就在 SQLite 里算；交给 Python 引擎算的，要把用到的表整张读进来（50 万行约 1.6 GB）。所以同时只算 `ONTOPOC_HEAVY_SLOTS` 个回答（默认 2）；再来的最多 `ONTOPOC_HEAVY_QUEUE` 个（默认 32）按先来后到排队，每个最多等 `ONTOPOC_HEAVY_WAIT` 秒（默认 120）。一个人、一个 API 令牌同时在算和在等的回答最多 `ONTOPOC_HEAVY_PER_PERSON` 个（默认 4）。超出任何一项的请求返回 503 和 `Retry-After`。在问模型之前被拒的提问不计入这个人每小时的提问次数；模型已经回复之后才被拒的要计入。问模型的时候不占位置。其他整张表的读取也占同样的位置：受行规则限制的对象列表、探索和看板读视图、图表、派生属性、动作、发布函数的输入、AI 属性读的行、外部工具的提问。存行的构建也占一个。这样的读取一直占着位置，到这个请求有了回复或要问模型为止（一批模型调用要等位置交回之后才开始），人已经走了也一样（服务要到写回复时才知道连接断了）。持有上传锁的写入不占位置，一次只有一个。要调大，先确认内存够。管理员在就绪检查（`GET /api/workspace/readiness` 的 `query_engine`）里能看到这些设置、正在算和在等的数量，以及有多少回答交回 Python 引擎算、原因是什么。

**导入上限。** 一次上传、一次从数据库拉取能带进来多少，都是设置。不设时就是公开演示用的上限：`ONTOPOC_UPLOAD_MAX_BYTES`（一个表格文件，默认 10 MB）、`ONTOPOC_UPLOAD_MAX_CELLS`（一个 CSV 文件表头以下的单元格数，100 万行 20 列就是 2000 万；默认 100 万；不超过 10 MB、连表头算不超过 100 万个单元格的文件仍和以前一样整个读入；Excel 文件不管这里写多少都是 100 万）、`ONTOPOC_PULL_MAX_ROWS`（一次拉取的行数，默认 50 万）、`ONTOPOC_PULL_MAX_BYTES`（一次拉取的数据量，默认 200 MB）和 `ONTOPOC_STATEMENT_SECONDS`（数据库数据源的一条语句最多跑多久，默认 60 秒）。`ONTOPOC_IMPORT_COPY_ROWS`（默认 10 万；0：整张表一次写入）让暂存的大表按这么多行一次写进工作区，中间让其他写入进来。每项都填整数；不是整数或太小的值不用，服务日志里会说。管理员在就绪检查（`GET /api/workspace/readiness` 的 `limits`）里能看到在用的值和对应的设置；登录的人都能看到值。要调大，先确认内存和磁盘够。拉取的表，以及页面发来的表格文件（`POST /api/workspace/datasets/stage`，请求体就是文件本身，`application/octet-stream`，文件名放在 `X-Filename`；上传时用 `{"staged": id}` 指它），都先暂存在数据目录的 `staged/` 里，一行一行地读；磁盘空闲不到这次最多要写的约两倍，或（超过下面说的演示上限的导入）写完后空闲会少于 `ONTOPOC_DISK_RESERVE_BYTES`（1 GiB）时，导入会被拒绝。暂存的文件只归上传的人，用一次就删，一小时后也会删；每人最多留 `ONTOPOC_STAGED_FILES`（100 个，也是一次上传最多的文件数）、合计 `ONTOPOC_STAGED_BYTES`（不设时为这么多个文件乘以单个文件上限）；超过了再暂存会被拒绝并说明原因，页面放弃一次上传时会把它暂存的文件删掉。超过演示用的上限（一个文件 10 MB 或 100 万个单元格，一次拉取 50 万行）时，文件不能按主键更新、不能预览，新版本也不逐行和上一版比较，写入要等上面说的位置。

## 5. 权限要注意的地方

- **行规则只管一个数据集。** 给对象类型加的行规则，限制的是读同一个数据集的那些类型的行。别的数据集里如果有同样的编号或金额（例如订单明细表里也有客户编号），要另外给那些类型加名单或行规则。
- **按人的属性的行规则。** 一条“每个人，按自己的属性”的规则（例如 区域 = 自己的部门）管所有人；人的属性在“用户”页由管理员填，改了马上生效、记进日志。没填这个属性的人从这条规则看不到行。试点前先给每个人填好属性，再加规则。
- **属性的可见范围。** 管理员可以让一个属性只给勾选的人看（“权限”页最下面）。对没勾上的人，这个类型就像没有这个属性：页面、探索、图表、问答、关系图里都没有它，读它的视图、派生属性、关系、行为也看不到；这个类型的数据集只有看得到全部属性的人能开，他们也不能在这个类型上定义或确认东西。编号列不能单独藏。改动记进类型日志。
- **批准后通知。** 行为可以写“批准后通知”：点名的人、按人的属性（这一行的某列 = 人的属性），或经一个关系按人的属性。也可以写怎么通知（站内、邮件或两种都发），以及只在被改对象满足条件时才通知（比一个属性，或经一个关系算个数、合计、平均、最小值、最大值）。改动一经批准且条件成立，就在收件人的“消息”页出现一条、或发出邮件，只发给看得到那一行、通知里引用的每一列和条件读到的全部数据的人，批准的人自己不收。条件和每次通知的结果，只给看得到它读到的每一列、每一行的人看；别人看到“一个你看不到的条件”，也不能改这个通知。每次通知按人记下结果（已发、排队、失败，或跳过：看不到、没有地址），并写进日志。
- **邮件。** 管理员在“设置”页设好邮件服务器（SMTP）之前不发邮件：主机、端口、发件地址、STARTTLS、SSL 或不加密（有密码时，不加密只能连本机的邮件服务器）。密码像数据源的一样用 `sources.key` 封存，不显示、不进日志、不出现在任何回复里。每个人的地址是“用户”页上他的 `email` 属性。邮件从不在产生它的请求里发：批准或关注的运行只把它排进队列，服务里一个发送线程逐封发出，每封总共最多 20 秒，不重试。失败时记一个固定的原因（connect_failed、tls_failed、auth_failed、rejected_recipient、rejected_message、send_failed、timeout）和服务器的状态码，从不记服务器自己的原话。服务停下时正在发的那封记为中断，不再重发；还在队列里的，下次启动后发出。
- **关注。** 建设者可以关注一个已确认的数（一个类型或视图、一个度量、一个阈值或“变化超过 N”），并写谁收；查看者可以订阅自己看得到的关注。数据每有新版本（上传、拉取或定时、管道、批准的改动）或点“现在检查”，关注就重算一次；它除了自己的运行记录什么也不写。它读到的定义在等确认时，只说在等，不给数。
- **行为参数的可选值。** 行为改的属性可以限定“只能从某个对象类型的某一列里选”（如 订单.客户编号 从 客户.客户编号 里选）。表单只列出这个人看得到的行里的值，提交和批准时都会再查；这是行为定义的一部分，改了要重新确认。
- **早期界面只给不受限制的人。** 按“运行”组织的早期界面（`legacy.html`、`/api/ontology/*`）存的是整张表，不按名单和行规则过滤；只有管理员和不受任何名单、行规则限制的建设者能打开，其他人用团队应用。
- **REST API 数据源：允许名单。** 管理员可以添加读 JSON 接口的数据源（数据源 → 添加 REST 数据源），但主机必须在服务所在机器的 `ONTOPOC_REST_HOSTS` 里：用逗号分隔的主机名、IP 地址和 CIDR 网段，每项可以带端口，例如 `ONTOPOC_REST_HOSTS=api.example.com, erp.internal.example:8443, 10.20.0.0/16`。不写端口的项只允许 80 和 443；别的端口要写明（`host:port`、`[::1]:8080`、`10.20.0.0/16:8443`）。不设或为空时，任何 REST 数据源都不能保存或拉取。每次请求都重新读这个名单，从名单里拿掉的主机下一次拉取就不能用了。每个主机在 DNS 解析后检查，每次重定向和每个下一页链接再检查一次（重定向到名单外会被拒绝），连接的就是检查过的那个地址。解析到内网、本机或链路本地地址的主机会被拒绝，除非这个地址或它的网段也写在名单里（所以 `127.0.0.1` 只有写进名单才能用）；云元数据地址写进名单也拒绝。地址的查询串里有像密钥的参数会被拒绝：名字里含 `key`、`token`、`secret`、`session`、`jwt` 或 `signature`（不分大小写，所以 `appkey`、`clientSecret` 也算），或者叫 `password`、`auth`、`sig` 一类，改用“查询参数里的密钥”。令牌、请求头密钥或查询参数密钥和数据库密码用同一个钥匙文件加密（`sources.key`），只发给配置的主机，不会出现在页面、错误、拉取记录或日志里；服务器把它写回的值换成 `***` 并计数。每次请求到了时限或整次拉取到了总时限（先到者为准）就切断，不管服务器发得多慢；一次拉取所有页合计默认最多 50 MB（`max_total_bytes`，最大 200 MB），到了就报错停下或在记录里写明，和最多页数一样。数据源及其调度只能由本人登录页面来设置、测试和拉取：API 令牌会被拒绝，数据库数据源也一样。
- **外部 MCP 工具：单独的允许名单。** 管理员可以登记外部 MCP 服务器，让智能体配置调用它的工具（见 [DETAILS](DETAILS.zh.md)），但主机必须在服务所在机器的 `ONTOPOC_MCP_HOSTS` 里，写法和 `ONTOPOC_REST_HOSTS` 一样：用逗号分隔的主机名、IP 地址和 CIDR 网段，每项可以带端口，例如 `ONTOPOC_MCP_HOSTS=tools.example.com, 10.30.0.0/16:8443`。不写端口的项只允许 80 和 443；别的端口要写明。不设或为空时，任何外部工具都不能调用。每次请求都重新读这个名单，从名单里拿掉的主机下一次调用就不能用了。每个主机在 DNS 解析后检查，每次重定向再查一次，连接的就是查过的那个地址；内网、本机或链路本地地址要在名单上单独写出，云元数据地址写进名单也拒绝。服务只用 MCP 的 streamable HTTP 和 HTTP+SSE，从不为工具启动本机进程。服务器的密钥和数据源密码一样用 `sources.key` 加密：和 `workspace.sqlite` 一起备份。服务器只能由管理员本人登录页面来登记、测试、修改或删除：API 令牌会被拒绝。
- **上传上限。** 单个文件或一次上传合计 10 MB；一个 CSV 或 Excel 至多 100 万个单元格；Excel 解压后至多 50 MB。超过时会说明原因，拆成几个文件即可。
- **登录次数。** 一小时内同一账号错 50 次会锁 15 分钟，管理员也一样；忘了密码在服务所在的机器上用 `reset-password`。
- **写回：单独的允许名单。** 行为的写回（见 [DETAILS](DETAILS.zh.md)）只发往运维在运行服务的机器上用 `ONTOPOC_WRITEBACK_HOSTS` 列出的主机：逗号分隔的主机名、IP 地址和 CIDR 网段，每项可以带端口，例如 `ONTOPOC_WRITEBACK_HOSTS=hooks.example.com, erp.internal.example:8443, 10.20.0.0/16`。不带端口的项只允许 80 和 443 端口；别的端口要写出来（`host:port`、`[::1]:8080`、`10.20.0.0/16:8443`）。主机名解析出的每个地址在保存写回时检查，每次尝试时再查一次（拨的就是查过的地址），每次重定向也查；内网、本机或链路本地地址要在名单上单独写出（名单写了 127.0.0.1 才允许 127.0.0.1），云服务商的元数据地址和主机名不论名单怎么写都拒绝（主机名在保存时就拒绝）。只跟 307 和 308 重定向，而且只跟到同一个协议、主机和端口；别的重定向结束这次发送。每次发送带 `Idempotency-Key` 请求头，这次发送的每次尝试和重发都一样，对方可以据此丢掉重复的。名单为空或没设，任何写回都不能保存，也不会发送。名单在每次请求时读取，改了不用重启。它特意不和 `ONTOPOC_REST_HOSTS`（REST 数据源的名单，写法相同）共用：从一个主机读数据和把团队的数据发给它是两种授权，共用一份名单会让每个允许的数据源都自动成了可以发往的地方，而没有人这样决定过。密钥请求头的值和数据源密码一样用 `sources.key` 加密：和 `workspace.sqlite` 一起备份。

## 6. 上线前自检

```bash
curl -s https://ontopoc.example.com/api/ontology/health      # {"ok": true}
PYTHONPATH=src:. python3 scripts/real_model_check.py --out /tmp/check   # 在内置数据上对照 SQL 检查真实模型；只有错数才算失败
```

## 7. 公开演示的值守

`.github/workflows/demo-watch.yml` 每 30 分钟检查一次公开演示（也可以点 Run workflow 手动跑）。它运行 `deploy/demo/watch.sh`，GET 首页和 `/api/ontology/health`：两个都返回 200，且健康检查的 JSON 里是 `"ok": true`，才算正常。失败会再试两次，间隔 30 秒，偶尔一次抖动不会开 issue。演示挂了，就开一个带 `demo-down` 标签的 issue，写上时间、两个状态码和每个响应的前 300 字节；之后一直没恢复，最多每 6 小时在这个 issue 下评论一次（从上一条评论算起），长时间宕机不会每 30 分钟提醒一次。恢复后评论 "Back up" 和时间，并关闭这个 issue。只用内置的 `GITHUB_TOKEN`（issues: write、contents: read）。演示地址只写在工作流顶部的 `DEMO_URL` 里：换域名只改这一处。手动检查：`sh deploy/demo/watch.sh https://<演示地址>`（退出码 0 正常，1 挂了）。

**计划内维护：**开始前把仓库变量 `DEMO_WATCH_OFF` 设为 `1`（Settings → Secrets and variables → Actions → Variables），定时检查和手动运行都会跳过。演示恢复后删掉这个变量。

公开仓库 60 天没有任何活动时，GitHub 会停用定时工作流；Actions 页面会显示值守已停用，点 Enable workflow 重新打开。
