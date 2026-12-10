<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="landing-page/public/assets/ontopoc-logo.png">
    <img src="landing-page/public/assets/ontopoc-logo-light.png" alt="OntoPoc" width="360">
  </picture>
</p>

<h1 align="center">OntoPoc</h1>
<p align="center"><strong>本体支撑平台：表格和文档放进同一个有版本的模型，每一项都连着出处和确认它的人。回答只来自已确认的条目。</strong></p>

<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-AGPL--3.0-blue" alt="AGPL-3.0"></a>
  <img src="https://img.shields.io/badge/tested%20on-macOS-black" alt="tested on macOS">
  <img src="https://img.shields.io/badge/Python-3.11%2B-green" alt="Python 3.11+">
  <img src="https://img.shields.io/badge/Node-22%2B-green" alt="Node 22+">
  <img src="https://img.shields.io/badge/status-Alpha-orange" alt="Alpha">
</p>

<p align="center">
  <a href="README.md">English</a> ·
  <a href="https://longado.github.io/ontopoc/zh/">网站</a> ·
  <a href="#快速开始">快速开始</a> ·
  <a href="#mcp--claude">MCP / Claude</a> ·
  <a href="#更多文档">文档</a> ·
  <a href="https://x.com/linyutai120479">X</a>
</p>

<p align="center">
  <img src="docs/media/ontopoc-hero.gif" alt="OntoPoc：业务表格变成等人确认的定义" width="960">
</p>

## 它是什么

OntoPoc 是一个本体支撑平台。它把一个组织的表格和文档放进同一个有版本的模型：定义在表格上的术语和规则，以及这些规则引用的文档段落。每一项都连着它的出处、确认它的人，以及确认时的数据版本。从这个模型出发，它列出互相冲突的规则（同一列上两条条件规则，没有任何值能同时满足）、缺口（没有含义的代码、找不到定义来回答的问题），以及一处变更会把哪些东西退回去再看。回答只来自已确认的条目，缺什么就记下缺什么，不去猜。

这个模型分几层：来源、数据集、管道，然后是对象类型、关系、规则和动作，最上面是问答和通过 MCP 接入的 AI。三条性质贯穿每一层：

- **每一项都有证据和具名的确认人。** 代码在每一行上检查每个定义，逐字核对每句引文确实在它的文档里；再由另一个人确认。只有一个人能确认时，两人确认会自动关掉，每一次自己确认自己提出的定义都会标出来。一条值规则可以引用已确认文档里的一句原话。
- **变更波及范围。** 数据集有了新版本，读它的每个已确认定义都会重新检查；没通过的回到“需再看”，读它们的也一起回去。被引用的文档被退回或被替换时，引用它的每条规则都回去。一处变更确认之前，OntoPoc 会先列出它会让看板上哪些数字变。
- **不猜。** 问题用到了没确认的定义，就拒答，不拿旧含义或猜的含义来答。拒答说明在等什么，并且和回答一样保存下来。

现在是 Alpha 阶段。到目前为止只有作者一个用户，也只在 macOS 上跑过。

## 一个例子

这个例子在表格上展示这三条性质。

仓库里带了一份编造的示例数据，在 [docs/pilot/sample](docs/pilot/sample/)：150 张订单、40 个客户，`status_code` 列取值 0 到 5。

把 `amount` 列加起来是 162,960。加法没错，但这不是营收：已取消（4）和已退款（5）的订单也带着金额。表里没有任何地方写明这一点。

于是建设者 Ann 写了一个视图“有效订单”：状态是已付款、已发货或已送达。代码跑一遍，报告它留下 150 行里的 107 行。建设者 Bob 确认了它。这时问“有效订单的总金额是多少？”，回答是 **119,810**，旁边写着用了哪个视图、谁确认的、基于哪一版数据（订单第 1 版）。

接着 Ann 提出了一个对象类型“客户”，还没有人确认。Bob 问了一个关于客户的问题：

```text
问：深圳有多少客户？

没有回答：问题用到的定义不是已确认的状态。对象类型「客户」：已经提出，还没有另一位确认；可以确认的人：Bob、管理员
```

大模型根本没有被调用，这段话是代码写的。（“管理员”是管理员账号的显示名。）

然后 `orders_update.csv` 到了，里面出现了一个没人写过含义的状态码 6。代码含义、订单类型和“有效订单”视图都回到“需再看”。有效订单那个问题会一直被拒答，直到有人给 6 写上含义、另一位建设者确认。

两个人大约 40 分钟可以走一遍：[docs/pilot/FIRST_DEFINITION.md](docs/pilot/FIRST_DEFINITION.md)（英文）。应得的数字在 [expected_numbers.txt](docs/pilot/sample/expected_numbers.txt)。拒答的更多情况见 [docs/REFUSALS.zh.md](docs/REFUSALS.zh.md)。

## 快速开始

需要 Python 3.11+ 和 Node 22+。模型 key（DeepSeek 或 OpenRouter）可选。没有 key 时，问答和建议会说明缺 key，其余照常。

### 一条命令（Mac / Linux）

```bash
git clone https://github.com/Longado/ontopoc.git && cd ontopoc && ./scripts/ontopoc-start.sh
```

它会装依赖、构建页面、第一次运行时建管理员，然后在 `http://127.0.0.1:8767/` 提供全部服务。数据在 `~/.ontopoc/data`（用 `ONTOPOC_DATA_DIR` 换目录，`ONTOPOC_PORT` 换端口）。给团队用、走 HTTPS，见 [docs/DEPLOY.zh.md](docs/DEPLOY.zh.md)。想和团队试两周，用[试点包](docs/pilot/README.md)（中文一页纸：[QUICKSTART.zh.md](docs/pilot/QUICKSTART.zh.md)）。

### 让 AI 助手来装

把下面这段粘贴到 Claude Code 或 Codex：

```text
请在本机安装并运行 OntoPoc（https://github.com/Longado/ontopoc）：
1. 阅读仓库的 README.zh.md，按"快速开始"操作。
2. 检查 python3 --version ≥ 3.11、node --version ≥ 22；不满足时告诉我安装方法，并暂停后续步骤。
3. 克隆仓库，在仓库根目录执行 python3 -m pip install -e '.[sources]'（[sources] 另装连 PostgreSQL / MySQL / SQL Server 的驱动；系统 Python 不允许直接安装时，先建虚拟环境），在 landing-page 目录执行 npm ci。
4. 向我索取模型 key（DeepSeek 或 OpenRouter），仅写入当前终端的环境变量 DEEPSEEK_API_KEY 或 OPENROUTER_API_KEY，不要写入任何文件。
5. 在仓库根目录先建管理员：PYTHONPATH=src python3 -m ontology_poc_generator.accounts create-admin（账号和密码由我自己输入）。
6. 再启动服务：PYTHONPATH=src python3 -m ontology_poc_generator.ontology_server --origin http://127.0.0.1:5178
7. 另开一个终端启动页面：cd landing-page && npm run dev -- --host 127.0.0.1 --port 5178 --strictPort
8. 打开 http://127.0.0.1:5178/ 登录，上传 docs/pilot/sample/orders.csv 和 customers.csv，告诉我两个数据集各有多少行。
```

### 手动安装

```bash
git clone https://github.com/Longado/ontopoc.git && cd ontopoc
python3 -m pip install -e '.[sources]'   # 系统 Python 不允许时，先 python3 -m venv .venv && . .venv/bin/activate
# 可选：管道里的 Python 步骤（管理员打开前不运行），见 docs/DEPLOY.zh.md 的“管道里的 Python 步骤”
(cd landing-page && npm ci)

# 第一次：建管理员（问账号和密码，密码至少 12 个字符）
PYTHONPATH=src python3 -m ontology_poc_generator.accounts create-admin

# 终端 1：服务（端口 8767，数据在 output/ontology-runs/；--data-dir 可换数据目录）
export OPENROUTER_API_KEY=你的key          # 或 DEEPSEEK_API_KEY；可选
PYTHONPATH=src python3 -m ontology_poc_generator.ontology_server --origin http://127.0.0.1:5178

# 终端 2：页面
cd landing-page && npm run dev -- --host 127.0.0.1 --port 5178 --strictPort
```

管理员在“用户”页里建其他人。角色和令牌见 [docs/ACCOUNTS.zh.md](docs/ACCOUNTS.zh.md)。

## MCP / Claude

智能体以某位同事的身份接入，用管理员在“AI 工具接入”页给这个人发的个人令牌。先启动服务，再在仓库根目录运行：

```bash
claude mcp add ontopoc -- env ONTOPOC_TOKEN=<你的令牌> ONTOPOC_TOOLSET=read PYTHONPATH=$PWD/src python3 -m ontology_poc_generator.mcp_server
```

设了 `ONTOPOC_TOOLSET=read`，智能体只拿到 11 个读的工具，能看到的范围和这个人一样（`ask` 和 `call_function` 还会留下调用记录）：

| 工具 | 做什么 |
|---|---|
| `describe_definitions` | 列出已确认的定义 |
| `ontopoc_query` | 按一条 [OntoPoc Query](docs/QUERY.zh.md) 算一个数，不经模型 |
| `ask` | 用一句话提问；`thread` 开一个团队对话或接着问 |
| `list_threads` | 列出这个令牌开过的团队对话 |
| `read_thread` | 读其中一个，每个答案按这个人现在能看的给出 |
| `list_unconfirmed` | 列出还不能用的定义和原因 |
| `read_derived_property` | 读一个已确认的派生属性 |
| `definition_standing` | 每条定义现在是否已确认、谁确认的、在哪一版数据上 |
| `use_live_skill` | 用实时技能包回答前先核对；依据的定义变了就拒答 |
| `list_functions` | 列出这个人能调用的已发布函数 |
| `call_function` | 经写明了它的智能体配置，运行一个已发布函数（搭建者写的 Python，在沙箱里跑，不调用模型），返回运行记录 |

凡是用到没确认的定义的，一律拒答，拒答原样连同原因转给智能体。请一直设着 `ONTOPOC_TOOLSET=read`：不设时，范围是“全部”的令牌还会带出早期界面的写入类工具。Claude Desktop、Cursor 等客户端：“AI 工具接入”页给出一段 JSON。完整清单见 [docs/MCP.zh.md](docs/MCP.zh.md)。

团队自己的代码通过 `/api/v1` 读同一份已确认的本体（OpenAPI 3.1，`sdk/python` 里有一个小的 Python 客户端）：见 [docs/API.zh.md](docs/API.zh.md)。

## 它做什么

- 账号，三种角色：管理员、建设者、查看者。
- 数据来自 CSV、Excel，或只读连接的 PostgreSQL、MySQL 和 SQL Server。表是复制进来的，每次拉取最多 50 万行、约 200 MB。每次上传都是一个新版本。
- 定义：对象类型和主键、代码含义、关系、视图、派生属性、值规则。
- 值规则可以引用已确认文档里的一段原话；有一项检查会列出没有任何值能同时满足的成对规则。
- 动作：一个人提出改某一个对象，另一个人批准，改动写成数据的一个新版本。
- 两人确认，连同数据版本一起记下。
- 问答、看板和 MCP 工具只按已确认的定义回答。
- 从已确认的文档（合同、手册）里逐字引用原话来回答。
- 轻量管道和血缘。
- 已确认的定义可以下载成 OWL、SKOS 和 SHACL（Turtle 格式）。

大模型看到的是表结构、已确认的含义，以及取值很少的列的取值。它看不到你们的数据行。文件和结果都留在运行服务的那台机器上。

## 它不做什么

- 大数据量。
- 直接查询你们的数据库。它用自己复制的一份。
- 知识图谱平台：实例就是它复制进来的数据集里的行。
- 导出到某个具体的语义层。

已知问题见 [docs/KNOWN_ISSUES.zh.md](docs/KNOWN_ISSUES.zh.md)。

## 接下来往哪走

OntoPoc 往完整的本体平台长：一个团队从一个商用本体平台能得到的，这里都要有，另外加上它的信任层。信任层有五部分：每条规则连着它出自的原句和具名的确认人；冲突、缺口和一次改动的波及从模型算出来；没确认的东西在调模型之前就拒答；每一份 AI 草稿都由代码核（引用、用词、默认值各数出来）；每一次裁定连同裁定人记下来（全文见 [docs/PRODUCT.md](docs/PRODUCT.md) 第 1 节）。平台包括：数据从文件和连接的来源进来（复制进来，从不现查）、管道、由类型、属性和关系（包括多对多）组成的本体、由智能体回答的问题（包括要走几步的）、AI 起草的规则条目和测试用例、智能体和技能、看板、低代码页面、通知、带写回的动作。每一部分都在一条守住信任层的边界里长（[docs/PRODUCT.md](docs/PRODUCT.md) 第 2 节）：

- 新的数据来源只读拉取，每次拉取是一个新版本，内容一变，读到它的东西就退回。
- 管道算子都报出自己的计数，从不悄悄丢行或改行。沙箱里运行的 Python 节点要先过安全评审才做。
- 动作写回只发往管理员允许的主机，在批准之后、数据写完之后才发；发出去的内容原样记下。
- 智能体一次用户动作最多规划 3 条只读查询，由代码执行，每一步留下记录；它从不写数据，也从不确认。
- 看板和低代码页面的每个组件带着它用到的定义的状态；用到没确认的定义的组件画成灰色。

已经做了：用一套封闭的条件形式目录写的规则条目，每条引用一份已确认文档里的一个条款；两版需求文档之间按条款比对差异，以及这次改动波及哪些东西；用例核对，拿一套现成的用例去对规则条目；问题队列，列出还没定的判断，每一项由具名的人裁定；新的文档版本影响哪些用例；管道里按行拆分（`split_rows`）；规则条目的页面表单；Excel 导入保真。

在做：多对多关系、画布式的管道编辑、规则起草员、用例起草员。每一份 AI 草稿都由代码核（引用、用词、默认值各数出来），再等具名的人确认。

## 常见问题

**这和语义层有什么不同？** 语义层定义指标。OntoPoc 记下每个定义是谁、在哪一版数据上确认的，数据一动就不让 AI 再用它。它可以把 dbt `manifest.json` 里的测试导入成提议。

**用 OWL 或 RDF 吗？** 内部不用。已确认的定义可以下载成 Turtle 文件。SHACL 文件 `shapes.ttl` 里也有已确认的值规则，有三种除外，只数出来、不写：条件规则、两个月份比先后的规则、代码表不在文件里的代码规则。见 [docs/STANDARDS.zh.md](docs/STANDARDS.zh.md)。

**团队里只有一位建设者怎么办？** 这时他可以确认自己提出的定义，日志里会标明每一次这样的确认。

更多问题见 [docs/FAQ.zh.md](docs/FAQ.zh.md)。

## 更多文档

| 文档 | 内容 |
|---|---|
| [docs/REFUSALS.zh.md](docs/REFUSALS.zh.md) | 各种拒答，以及确认流程的完整说明 |
| [docs/DETAILS.zh.md](docs/DETAILS.zh.md) | 各部分的详细说明、隐私、怎么参与 |
| [docs/FAQ.zh.md](docs/FAQ.zh.md) | 本体 FAQ |
| [docs/MCP.zh.md](docs/MCP.zh.md) | MCP 工具 |
| [docs/QUERY.zh.md](docs/QUERY.zh.md) | OntoPoc Query |
| [docs/pilot/README.md](docs/pilot/README.md) | 两周试点包（英文） |
| [docs/LEGACY_SCREEN.zh.md](docs/LEGACY_SCREEN.zh.md) | 早期按运行建模的界面（`legacy.html`）；操作它的 Claude Code 插件见 [DETAILS](docs/DETAILS.zh.md#安装补充) |

## 开发

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -q   # 后端；先装 ".[check,sources]"
npm --prefix landing-page run test:unit                    # 页面
```

提 PR 之前先读[开发红线](docs/DEVELOPMENT_GUARDRAILS.zh.md)。欢迎提 issue 和 PR；可以从哪里帮忙，见 [docs/DETAILS.zh.md](docs/DETAILS.zh.md#参与共建)。

## 许可证

[AGPL-3.0](LICENSE) © Yutai Lin。v0.2.0 及更早的版本仍按 MIT 发布。需要商业许可，见 [NOTICE.md](NOTICE.md)。
