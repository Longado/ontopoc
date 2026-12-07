# 给一个团队用：部署要点

[English](DEPLOY.md)

服务本身只听本机（127.0.0.1:8767），不处理 HTTPS。给几个人用时，前面放一个做 HTTPS 的代理，服务和数据都留在这台机器上。下面按顺序做。

## 一条命令装好（Mac / Linux，先试用）

```bash
git clone https://github.com/Longado/ontopoc.git && cd ontopoc && ./scripts/ontopoc-start.sh
```

脚本会检查 Python 3.11+ 和 Node，建 `.venv`、装依赖、构建页面，第一次运行时让你建管理员，然后由服务自己提供页面，打开 `http://127.0.0.1:8767/` 即可。数据在 `~/.ontopoc/data`（`ONTOPOC_DATA_DIR` 可改），端口用 `ONTOPOC_PORT` 改。再次运行会跳过已完成的步骤。没设 `OPENROUTER_API_KEY` / `DEEPSEEK_API_KEY` 时，含义和建议功能关闭，其余照常。要给团队用、加 HTTPS，继续看下面的步骤（`--page-dir` 同样可以接在下面的启动命令后）。

## 1. 账号

在服务所在的机器上建第一个管理员（没有默认账号和密码）：

```bash
PYTHONPATH=src python3 -m ontology_poc_generator.accounts create-admin    # 问账号和密码（至少 12 个字符）；忘了用同一工具的 reset-password
```

其他人由管理员在页面“用户”里建：**查看**只能看和提问，**建设**还能上传数据、改定义、确认别人的定义，**管理员**还能管人、数据源和权限。新账号第一次登录必须先改掉临时密码。令牌有两种：自己在“我的账号”里建的，在本人的角色范围内办事，但在团队应用里不能确认、批准或记核对过的数（这些要本人登录页面来做），给自己的脚本用；管理员在“智能体”页替某个人发的，默认只读、90 天到期，给外部智能体用。

## 2. 模型 key

key 只放在启动服务的那个进程的环境变量里，不写进任何文件：

```bash
export OPENROUTER_API_KEY=...    # 或 DEEPSEEK_API_KEY；只有 OpenRouter 时默认用 deepseek/deepseek-v4.1-flash
```

本机用钥匙串管理 key 时，可以用 `hk run "OpenRouter" -- <启动服务的命令>`，key 只进这条命令的环境。服务启动时如果模型名和接口对不上，会在第一行说明。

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

## 4. 数据和备份

数据目录里要一起备份的两样：

| 文件 | 是什么 |
|---|---|
| `workspace.sqlite` | 全部数据集、定义、确认记录、回答、日志，以及账号的密码哈希和登录会话 |
| `sources.key` | 封存数据源密码的钥匙。没有它，数据源的密码读不出来，要重新填 |

两样文件只给运行服务的那个系统账号读写（服务启动时会收紧权限）。备份同样要放在只有自己能读的地方：拷走 `workspace.sqlite` 等于把密码哈希交了出去。备份时先停服务，或用 `sqlite3 workspace.sqlite ".backup /path/backup.sqlite"`。

## 5. 权限要注意的地方

- **行规则只管一个数据集。** 给对象类型加的行规则，限制的是读同一个数据集的那些类型的行。别的数据集里如果有同样的编号或金额（例如订单明细表里也有客户编号），要另外给那些类型加名单或行规则。
- **按人的属性的行规则。** 一条“每个人，按自己的属性”的规则（例如 区域 = 自己的部门）管所有人；人的属性在“用户”页由管理员填，改了马上生效、记进日志。没填这个属性的人从这条规则看不到行。试点前先给每个人填好属性，再加规则。
- **属性的可见范围。** 管理员可以让一个属性只给勾选的人看（“权限”页最下面）。对没勾上的人，这个类型就像没有这个属性：页面、探索、图表、问答、关系图里都没有它，读它的视图、派生属性、关系、行为也看不到；这个类型的数据集只有看得到全部属性的人能开，他们也不能在这个类型上定义或确认东西。编号列不能单独藏。改动记进类型日志。
- **批准后通知。** 行为可以写“批准后通知”：点名的人、按人的属性（这一行的某列 = 人的属性），或经一个关系按人的属性。改动一经批准，就在收件人的“消息”页出现一条，只发给看得到那一行的人，批准的人自己不收。只有站内消息，不发邮件。
- **行为参数的可选值。** 行为改的属性可以限定“只能从某个对象类型的某一列里选”（如 订单.客户编号 从 客户.客户编号 里选）。表单只列出这个人看得到的行里的值，提交和批准时都会再查；这是行为定义的一部分，改了要重新确认。
- **早期界面只给不受限制的人。** 按“运行”组织的早期界面（`legacy.html`、`/api/ontology/*`）存的是整张表，不按名单和行规则过滤；只有管理员和不受任何名单、行规则限制的建设者能打开，其他人用团队应用。
- **REST API 数据源：允许名单。** 管理员可以添加读 JSON 接口的数据源（数据源 → 添加 REST 数据源），但主机必须在服务所在机器的 `ONTOPOC_REST_HOSTS` 里：用逗号分隔的主机名、IP 地址和 CIDR 网段，每项可以带端口，例如 `ONTOPOC_REST_HOSTS=api.example.com, erp.internal.example:8443, 10.20.0.0/16`。不写端口的项只允许 80 和 443；别的端口要写明（`host:port`、`[::1]:8080`、`10.20.0.0/16:8443`）。不设或为空时，任何 REST 数据源都不能保存或拉取。每次请求都重新读这个名单，从名单里拿掉的主机下一次拉取就不能用了。每个主机在 DNS 解析后检查，每次重定向和每个下一页链接再检查一次（重定向到名单外会被拒绝），连接的就是检查过的那个地址。解析到内网、本机或链路本地地址的主机会被拒绝，除非这个地址或它的网段也写在名单里（所以 `127.0.0.1` 只有写进名单才能用）；云元数据地址写进名单也拒绝。地址的查询串里有像密钥的参数会被拒绝：名字里含 `key`、`token`、`secret`、`session`、`jwt` 或 `signature`（不分大小写，所以 `appkey`、`clientSecret` 也算），或者叫 `password`、`auth`、`sig` 一类，改用“查询参数里的密钥”。令牌、请求头密钥或查询参数密钥和数据库密码用同一个钥匙文件加密（`sources.key`），只发给配置的主机，不会出现在页面、错误、拉取记录或日志里；服务器把它写回的值换成 `***` 并计数。每次请求到了时限或整次拉取到了总时限（先到者为准）就切断，不管服务器发得多慢；一次拉取所有页合计默认最多 50 MB（`max_total_bytes`，最大 200 MB），到了就报错停下或在记录里写明，和最多页数一样。数据源及其调度只能由本人登录页面来设置、测试和拉取：API 令牌会被拒绝，数据库数据源也一样。
- **上传上限。** 单个文件或一次上传合计 10 MB；一个 CSV 或 Excel 至多 100 万个单元格；Excel 解压后至多 50 MB。超过时会说明原因，拆成几个文件即可。
- **登录次数。** 一小时内同一账号错 50 次会锁 15 分钟，管理员也一样；忘了密码在服务所在的机器上用 `reset-password`。

## 6. 上线前自检

```bash
curl -s https://ontopoc.example.com/api/ontology/health      # {"ok": true}
PYTHONPATH=src:. python3 scripts/real_model_check.py --out /tmp/check   # 在内置数据上对照 SQL 检查真实模型；只有错数才算失败
```
