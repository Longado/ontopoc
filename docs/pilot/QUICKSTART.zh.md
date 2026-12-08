# OntoPoc 试点快速上手（一页）

给 3 到 8 人的团队（运营、财务、数据）在一台机器上做 2 周试点。需要 Python 3.11+ 和 Node 22+。

## 1. 安装并启动

```bash
git clone https://github.com/Longado/ontopoc.git && cd ontopoc
scripts/ontopoc-start.sh
```

脚本会建虚拟环境、打包页面、问你第一个管理员的账号和密码（至少 12 个字符），然后在 **http://127.0.0.1:8767** 启动服务。以后再运行一次就是重新启动。

如果你的代码里还没有这个脚本，手动来（见 [README.zh.md](../../README.zh.md)）：`python3 -m venv .venv && . .venv/bin/activate && pip install -e '.[sources]'`，然后 `(cd landing-page && npm ci && npm run build)`，再 `PYTHONPATH=src python3 -m ontology_poc_generator.accounts create-admin`，最后 `PYTHONPATH=src python3 -m ontology_poc_generator.ontology_server`。也可以不跑 `create-admin`：还没有账号的服务，页面会要你输入服务打在日志里的一次性设置码（也写在数据目录的 `first-admin-code` 文件里），再填账号和密码，建好第一个管理员。见 [DEPLOY.zh.md](../DEPLOY.zh.md#1-账号)。

服务只听本机。别的电脑上的同事要用，前面放一个做 HTTPS 的代理（[docs/DEPLOY.zh.md](../DEPLOY.zh.md) 有 Caddy 和 nginx 的写法和 `--origin` 设置）；不要把 8767 端口直接开到网络上。

## 2. 加同事、分角色

用管理员登录，进入 **设置 > 用户 > 新建用户**。弹窗里有一段话（登录地址、用户名、初始密码），发给对方，初始密码只显示这一次；对方第一次登录必须改密码。

| 角色 | 能做什么 |
|---|---|
| 查看 | 看和提问；看不到原始数据行 |
| 建设 | 还能上传数据、建对象类型和管道、确认别人建的定义 |
| 管理员 | 还能管人、连数据库、设权限 |

**至少设两个“建设”。** 一份定义要由和提出人不同的另一位建设者确认；只有一个建设者时系统允许他自己确认，但日志会写明。试点建议：2 到 3 个建设（最懂数据的人），其余是只提问的查看。

## 3. 模型 key（可选）

```bash
export OPENROUTER_API_KEY=你的key     # 或 DEEPSEEK_API_KEY；在启动服务的那个终端里设
```

不要把 key 写进文件，也不要贴进聊天。**没有 key** 时，上传、定义、确认、待确认队列和各种检查都能用；关掉的是：对象类型建议、含义草稿，以及助手的自然语言回答（会提示缺 key）。模型只看到名称、类型、含义和取值少的列的取值，看不到数据行。

## 4. 数据在哪、怎么备份

用 `scripts/ontopoc-start.sh` 启动时全部在 `~/.ontopoc/data`（或 `ONTOPOC_DATA_DIR`）；手动启动时在检出目录的 `output/ontology-runs/`（或你用 `--data-dir` 指定的目录）：

| 文件 | 是什么 |
|---|---|
| `workspace.sqlite` | 全部数据集和版本、定义、确认记录、回答、日志，以及账号的密码哈希 |
| `sources.key` | 封存数据库密码的钥匙。丢了的话数据库来源要重新填 |

两样一起备份，**先停服务**，或用 `sqlite3 workspace.sqlite ".backup /备份路径/backup.sqlite"`。备份放在只有你能读的地方：sqlite 文件里有密码哈希。上传上限：一次 10 MB；一张表至多 100 万个单元格。

## 4b. 从 MySQL、PostgreSQL 或 SQL Server 读数据

管理员在 **数据 > 数据源** 里加数据库（需要 `pip install -e '.[sources]'`，启动脚本已经装好）。给 OntoPoc 一个只读账号。每张表读成一个数据集；**按主键更新** 会保留表里已删掉的行，**整张覆盖** 和表保持一致。

数据库在本机时加密默认 **不用**，否则默认 **必须（核对证书）**。“必须”会核对服务器证书*和它的主机名*。MySQL 自动生成的证书没有主机名，所以永远过不了，即使把它的 CA 贴进来也一样。数据库在别的机器上时，请 DBA 装一张按你连接用的主机名签发的证书（用公司 CA 签，把这个 CA 贴进数据源表单）。

**SQL Server**（默认端口 1433；命名实例有自己的端口，问 DBA 要）用 python-tds 连接，这是纯 Python 的驱动，在同一个 `[sources]` 里。给 OntoPoc 的登录名，其数据库用户只加入 `db_datareader`，或只授予所需表和视图的 SELECT 权限、别的都不给：**边界是这个登录名的权限。** SQL Server 没有只读会话，所以 OntoPoc 在自己这边再加一层防护（纵深防御）：发出的每条语句都先核对是一条不写东西的 SELECT，登录时声明只读意图，任何操作都不提交，一条语句按墙钟时间超过 60 秒就取消。这些都代替不了只读的登录名；连接测试会指出账号能不能写。两个限制：加密只支持 TLS 1.2（不支持需要 TLS 1.3 的 TDS 8 严格加密），证书和主机名照上面核对（没装证书时 SQL Server 自己生成的备用证书永远过不了）；服务器在登录时要把连接转到另一台服务器（可用性组监听器的只读路由，或重定向）时，OntoPoc 拒绝跟过去，因为那个地址没有核对过：请直接连那台副本自己的地址。服务器上没装驱动时，连接向导会把 SQL Server 显示为不可用，并写明要装的程序包。

## 4c. 从 dbt 项目开始

表已经在 dbt 里描述过的话：先把表作为数据集上传，再到 **对象类型** 点 **从 dbt 导入**，选 `dbt parse` 或 `dbt compile` 生成的 `target/manifest.json`（最多 20 MB）。OntoPoc 只读每个模型的名字和它的 `unique`、`not_null`、`relationships`、`accepted_values` 测试；不读 SQL、说明、列类型、source、seed、snapshot、指标和语义层，也不连你们的数仓、不运行 dbt。名字和某个数据集相同（不分大小写）、且有一列同时有 `unique` 和 `not_null` 的模型，会以那一列为主键提出一个对象类型；`relationships` 测试提出一个多对一关系；`accepted_values` 的列列成还要写含义的代码。写入之前先预览：会提出什么、跳过什么、为什么。所有提出都走和表单一样的检查，要另一位建设者确认；同一个 manifest 再导入一次，已经有的不会动。一次导入最多写入 50 项。

## 5. 下一步

照 [FIRST_DEFINITION.md](FIRST_DEFINITION.md) 用 [sample/](sample/) 里的样例数据走一遍，再按 [README.md](README.md) 的日程推进。右上角头像菜单里有 **Send feedback**（中文界面显示“反馈意见”）；启动服务前设 `ONTOPOC_FEEDBACK_URL`，可以让它指向你们自己的表单或群。
