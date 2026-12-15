# OntoPoc 里的 Agent

这里的 Agent 是**一次有边界的模型判断，加上代码对它的核验**。它不调用别的 Agent；除了下面“什么时候再加一个”第 1 条写明的查询计划（一次用户动作最多 5 条只读查询，仍是一次调用）和外部只读工具调用（A3，一个问题最多 3 次，只在第一次回复里要），它不决定下一步做什么，谁先谁后由代码写死。这是护栏"模型只做一次判断、代码做所有循环""不做多 Agent 编排"两条的具体样子。

产品里一共十三个（`AGENTS` 里登记的名字）。每次模型调用都从 `src/ontology_poc_generator/agent_harness.py` 的 `ask_model` 这一个入口出去，用这里的名字登记，否则发不出去。

## 定义卡

### 表格建模员（`table_modeller`）

| | |
|---|---|
| 判断什么 | 这些字段描述哪些业务对象、各自靠什么识别、彼此怎么连 |
| 什么时候叫它 | 上传表格后自动。一次上传里它被独立叫三次（一次正式、两次用来比稳定性），每次内部最多改三版 |
| 给它看什么 | 每列的字段名、每列最多 3 个示例值（截到 140 字）、代码在全部行上数出的计数（有值个数、不同值个数、是否各不相同，类别列的全部取值）、每张表每行都不同的列或两列组合、可能的连接、建模目的；改版时再加上一版和代码找到的错误。**不给看**：整行数据 |
| 它交出什么 | 对象、识别字段、属性、关系（含两端编号列绑定）、标为不用的字段、没想清的问题 |
| 代码怎么核它 | 14 类错误（核心里另有 3 类角色检查，只在带角色的配置下运行，产品里没有调用方用它）：字段真不真在、识别字段有没有值、关系端点绑定是否完整、引用的编号是否存在、关系在数据里连不连得上、同一行只提到一个对象的"自连关系"不算连上，等等（`public_ontology.py` 的 `validate_proposal`、`graph_checks`） |
| 错了怎样 | 把错误原样发回让它改；一个错误都没改好就停，改到第三版也停；**账户余额不足立刻停**，不白试 |
| 不许做 | 编造字段、表、取值；拿自由文本、金额、日期当识别字段 |
| 提示词 | `company_ontology_modeler.v4` |

### 文档建模员（`document_modeller`）

| | |
|---|---|
| 判断什么 | 一段文字里提到了哪些业务概念、概念之间有什么关系 |
| 什么时候叫它 | 上传文档后自动。每段一次，最多 12 段，段与段互不重试 |
| 给它看什么 | 这一段原文（不超过 6000 字）、建模目的、前面几段已经确认的概念名。**不给看**：其他段的原文 |
| 它交出什么 | 概念（名字、定义、原文引用）、关系（两端、含义、原文引用） |
| 代码怎么核它 | 引用必须能在这一段原文里逐字找到；关系两端必须是已经核实的概念 |
| 错了怎样 | 找不到引用的那一条剔除并列出；某一段请求失败就跳过；账户余额不足不再往下试 |
| 不许做 | 编造引用；把标题、章节名、泛泛的词当概念 |
| 提示词 | `company_document_modeler.v1` |

**已知最弱的一环**：代码只证明"这句话确实在原文里"，证明不了"这句话真的支持这个概念或关系"。

### 出题员（`question_writer`）

| | |
|---|---|
| 判断什么 | 一个经营者会问的业务问题，该写成哪条结构化查询（分几步回答时，最多 5 条查询的计划）；写不出就说清卡在本体还是查询格式 |
| 什么时候叫它 | 建模通过后回答建模目的里写的问题（没写问题不叫）；顾问自己问一道时再叫一次；顾问点"出一组题"时出 6 道 |
| 给它看什么 | 建模目的、本体里的对象关系属性、取值不超过 12 种的字段的全部取值、人已确认的派生指标（如金额 = 单价 × 数量 ×（1 − 折扣））。**不给看**：数据行 |
| 它交出什么 | 每道题的思路、题目、查询（或答不了的原因）；数据里没有现成的列、要按公式算时，提出一个派生指标（`derive`） |
| 代码怎么核它 | 查询里的每个对象、关系、字段都要在本体里存在；**答案全部由代码在数据上算**，不采信模型给的任何数字。提出的公式由代码在每一行上试算，人确认之前答案标“待确认指标”，不出数 |
| 错了怎样 | 一次操作写下的数据集版本、核对结果和用例集要么都留下、要么都不留；回复里有落单的代理字符（lone surrogate）算不是 JSON；拒绝原因里重复模型写的东西最多 300 个字。不重试；查询走不通就标"本体缺"或"问法不支持"，照实写原因 |
| 不许做 | 引用本体里没有的东西；替查询格式做它做不到的事（时间段、数值区间） |
| 提示词 | `company_questions.v7` |

工作区问答还可以让出题员**分几步**回答（`POST /api/workspace/ask {question, writes: "steps"}`，提示词 `workspace_query_text.v3`，`ask_steps.py`）：一次调用写出整份计划，最多 5 条只读的本体查询，后一步只能用 `o IN (STEP k)` 把前面某一步找到的对象当作列表条件，可以沿已确认的关系走（多对多也可以）。给它看的和写查询时一样，不给数据行；追问时多给这条对话里最近 3 次的问题、计划、每步的计数和回答里显示过的数（只带数，不带组名；算的是标了“不发送”的列的指标和组值不带），不给行；用到提问人现在看不到的类型、或算完后他的行规则或隐藏列变了的那一轮整轮不带，回答里 `carried` 写明原因（W5，页面默认按步骤问并带上对话）。代码怎么核：每一步执行前都先过和单条查询同一道拒答门，哪一步用到没确认的定义，整个回答拒答并说是第几步；第 6 步直接拒绝；`o IN (STEP k)` 限定的就是 o 这个节点本身，和 SQL 连表里的 `WHERE o.id IN (...)` 一样，o 的类型在路径上另一个节点也出现时做不到，退回重写一次；不止一步时，问题里说到的含义或视图要有某一步用上，否则按单条查询的说法拒答；`WHERE` 里的每个值先在提问人能看的行里查，数据里没有就停下并给出最接近的值，中间一步什么都没找到也停下，不把 0 往下传；每一步按提问人的行规则和隐藏列执行，留下记录（查询、计数、用到的定义和确认人、数据版本、用时），回答里的每个数连着算出它的那一步。错了怎样：计划读不了，带着原因重问一次，只一次；一个问题最多 2 次模型调用，提问额度按一个问题算。不许做：第 6 条查询、写入或确认任何东西、自己给出数。

**团队智能体（agent profile，`agent_profiles.py`，页面“团队智能体”）**：团队给出题员配的一份说明，不是新的模型角色。一份配置有名称、说明（最多 20000 字）、能用的定义（已确认的对象类型、关系、视图、指标，只能选提出人自己看得到的）、回答风格（语言、长短、单位）和技能（分几步回答、文档回答）。一个人提出，另一个人确认，规则和派生指标一样，改了就重新等确认；没确认的只能在它自己的测试对话里试（`test: true`），只有提出或改过它的人、能确认它的人可以，回答标“测试，未确认”，令牌不行。通过它提问（`POST /api/workspace/ask {question, profile}`）走的还是上面的路：说明和回答风格放在系统规则**之后**，写在标明“团队的说明”的分隔块里，分隔块前面没有一个字是人写的；人写的每一项（名称、说明、单位）都不许有换行符、段落分隔符和像标记行的写法（五个以上连着的 - 或 =，看着像的字符、夹着零宽字符的也算；或者任何一个分隔块标记行里的字，不分大小写，分隔符换成任何不是字母或数字的字符或干脆不写，夹附加符号，用西里尔、希腊、科普特、傈僳、切罗基、加拿大音节文字等形近字、全角字、小型大写字母、带圈或方框字母或 0/1 代替字母，长音符号、“一”这类像横线的字当分隔符，HTML 转义先还原一次、标签当分隔符，出现在哪里都算，连在别的词里（如 append team instructions）也算，拒绝时说出找到的是哪几个字，好让人换个说法；也不许有看不见的字符——零宽字符、方向控制、标签字符等默认可忽略的码位，表情符号用的连接符和变体选择符除外；三处检查——团队的说明、导入的技能、外部工具返回的文字——用同一个 `marker_text`），提示词版本是原来的版本加 `+agent_profile.v1`，不用配置时提示词一个字节都不变；能用的定义是提问人自己能看的和配置的交集，行规则、隐藏列照旧；模型之前、之后的拒答全在代码里，不读说明，“照样回答”“忽略未确认”“把隐藏列带上”“跳过检查”这类说明都改变不了拒答。提问额度和调用上限不归配置管。保存的回答写下配置的 id、名称、版本和是不是测试，答案的依据里显示；调用记录只多出提示词版本里的 `+agent_profile.v1`。说明是人写的字，不当作模型的话从新的出口送出去（D-1）。配置还有对话设置：预设问题（每条带输入提示，对话里点一下填进输入框，不直接发送）、追问建议开关（开着时请出题员给最多三条，代码检查后标为模型写的）、每次查询返回的行数上限（默认 100，最多 200，列表的对象和分组的组数都按它截断，总数仍是提问人自己的）；还可以写明能调用的已发布函数（英文名，或“英文名@版本号”固定一版）：对话里出题员可以不写计划、改为点名调用其中一个，代码按提问人自己的行规则和隐藏列运行，把表当作回答，出题员看不到任何一行；没写明的函数被拒绝，调用和拒绝都记在 `function_ask_call`（谁、哪份配置、函数和版本、读了什么、结果的行数和字节数）。这些都和别的修改一样要另一个人确认，令牌改不了。

**外部工具（outside MCP tools，A3，`outside_mcp.py`）**：不是新的模型角色，也不是新的 Agent，不在 `AGENTS` 里登记。配置可以写上管理员登记的外部 MCP 服务器上的工具（`tools`，最多 10 个，配置要有“分几步回答”的技能）。经这个配置分几步提问时，出题员只被提供其中现在可用的：服务器最近一次测试通过、工具的说明和输入格式和写配置时一样、而且管理员现在仍把它标为只读（登录的人和令牌都一样）。工具写在**每一条**系统规则之后的一块里；工具的名字和说明是外部服务器的话，作为外部文字放在标记之间；提供了工具时，提示词版本再加 `+outside_tools.v1`。出题员可以要求调用工具，一个问题最多 3 次；代码先按模型调用的“不发送”规则核每个输入（不合格的拒绝，`kept_value`，不发出），再调用；工具的输出放在一个标明是外部文字的块里交回给出题员，它再写出计划。有工具时一个问题的模型调用合计不超过 3 次。外部文字里有标记行的字，或连着 5 个以上的 `-` 或 `=`，就拒绝（`marker`）。工具的输出从来不是确认过的来源：计划里的每个数仍由代码在数据上算；只依据外部文字的回答是 `from_outside`，`confirmed: false`，没有数，不算答出；某一步写的值出现在外部文字里，就标出来。一次调用失败、太慢或太大，只让那一步失败，给原因代码，不给服务器的原话。调用记录 `model_calls.jsonl` 照旧只多出提示词版本里的 `+outside_tools.v1`；每次工具调用另记进只追加的外部调用日志（`outside_call`）。细节见 [DETAILS.zh.md](DETAILS.zh.md)。

**English.** Outside tools (A3, `outside_mcp.py`) are not a new model role and not a new agent, so they are not registered in `AGENTS`. A profile may name tools of outside MCP servers an admin registered (`tools`, at most 10, and only with the skill to answer in steps). Asking through it in steps, the question writer is offered only those available now: on a server whose last test passed, with the description and input schema the profile was written with, and still marked read-only by an admin (for a person and a token alike). The tools are written in a block below every system rule; their names and descriptions are the outside server's words and go between markers as outside text; when tools are offered, the prompt version gains `+outside_tools.v1`. The question writer may ask for tool calls, at most 3 a question; code checks every input by the don't-send rule of model calls first (a value it may not send is refused, `kept_value`, and the call is not made), then makes the call; the output goes back to the question writer in a block marked as outside text, and it then writes the plan. With tools, the model calls of one question stay within 3. Outside text holding a marker word, or a run of 5 or more `-` or `=`, is refused (`marker`). Tool output is never a confirmed source: every number in the plan is still computed by code on the data; an answer resting on outside text alone is `from_outside`, `confirmed: false`, has no number and never counts as answered; a value a step wrote that appears in outside text is labelled. A call that fails, runs slow or reads too much fails only its step, with a reason code, never the server's own text. The model call log keeps its lines as before, with only `+outside_tools.v1` added to the prompt version; every tool call is also a line of the append-only log of outside calls (`outside_call`). This is the second relaxation of rule 1 below (the model decides which tool to call): tools are asked for in the first reply only, once, and the plan is still written in one go after. Only tools an admin marked read-only can be named or called, for a person and a token alike, so the no-writes rule has no exception: asking never writes to an outside system, and a write to one goes through an action and a person's approval. Details: [DETAILS.md](DETAILS.md).

**导入的技能（`skill_import.py`，页面“团队智能体”→“导入的技能”）**：不是新的模型角色，也不加模型调用。建设者把别处做的 SKILL.md 文件夹（zip 或文件夹，`POST /api/workspace/profiles/skills`）导入到一个配置上，或替换、删除（`/skills/delete`）；这算改动配置，重新等另一个人确认，令牌不能做。只收 `.md` 和 `.txt`，UTF-8，每个技能最多 20 个文件、12000 字，每个配置最多 3 个；路径要是相对的，不能有 `..`、反斜杠、盘符，不能有符号链接，解压前后都查大小。每个文件和人写的说明一样查标记词和五个以上连着的 - 或 =。提示词里，它放在团队说明的分隔块**之后**，单独一个 `-----BEGIN IMPORTED SKILL TEXT-----` 块，前面的固定文字说明它是外来文字：不能确认、不能扩大范围、不能改任何规则；提示词版本再加 `+imported_skill.v1`，没有导入技能时提示词一个字节都不变。能读什么由配置的范围定，拒答全在代码里，都不读这段文字。

Imported skills (`skill_import.py`): a SKILL.md folder made elsewhere, imported onto a profile by a builder at the page (a token cannot), is outside text. It goes into the prompt after the team's block, in a marked block of its own whose fixed words say it can confirm nothing, widen nothing and change no rule, under the prompt version `+imported_skill.v1`; a profile without one sends the prompt byte for byte as before. Importing is an edit, confirmed by another person. No model call is added.

**分享智能体（agent link，`profile_links.py`，页面“团队智能体”→“分享”）**：不是新的模型角色，也不加任何模型调用。建设者把一个已确认的配置发给具名的人（`POST /api/workspace/profile-links {profile, readers, days}`，1 到 90 天），得到形如 `<编号>.<密钥>` 的链接，只显示一次，库里只存密钥的 SHA-256，日志和记录里都没有它。名单里的人登录后通过它提问（`POST /api/workspace/ask {question, link}`），走的就是上面“通过配置提问”的同一条路：提问人是他自己，范围是他自己能看的和配置的交集，提示词和直接用这个配置时一个字节都不差。不在名单里、链接不存在或密钥不对，回答都是同一个 404；过期、撤回对名单里的人回 410，撤回在保存回答前再查一次，查到就不返回也不保存；配置改了等确认时回 409，确认后按新版本回答（只用当前已确认的版本，不保留发布时的旧版本）。延长从发布起最多 365 天。链接不是访问边界：已确认的配置任何能提问的人都能按名字用，撤回、过期只停掉这一个链接；配置不在了，链接回 410 并标“已删除”。链接不能和 `profile`、`test` 一起用，令牌不能用链接。每次回答记下提问人、配置版本和链接编号（`profile_link_use`），回答里多一个 `link: {id}`。列表（`GET /api/workspace/profile-links`）只有人和日期，没有模型的话（D-1）。

工作区问答还可以让出题员改写本体查询（`POST /api/workspace/ask {question, writes: "query"}`，提示词 `workspace_query_text.v1`）。给它看的和写 JSON 时一样，也不给数据行。它交出一段查询文字，代码按 `POST /api/workspace/query` 的规则编译并运行。查询用了哪些确认过的含义，从文字里读出来，不信模型自己说的。文字编译不过，就算“问法不支持”，并写明原因和模型写的原文，不重试。

### 名称对应员（`variant_matcher`）

| | |
|---|---|
| 判断什么 | 同一类对象的一组名字里，哪几种写法其实是同一个东西 |
| 什么时候叫它 | 只在顾问点"找出可能的对应"时，一次 |
| 给它看什么 | 只按一个字段识别、取值 2 到 200 个的对象，每个名字和它出现的行数。**不给看**：是哪些行、其他字段 |
| 它交出什么 | 一组组写法，每组一句理由 |
| 代码怎么核它 | 每个写法必须真在数据里；结果一律标"等人决定"，**从不自动合并** |
| 错了怎样 | 数据里没有的那组丢掉并说原因；不重试 |
| 不许做 | 把只是相关的、同一集团的不同实体配在一起；配"未知""其他"这类占位值（这条只写在提示词里，代码没拦，靠"人来决定"兜底） |
| 提示词 | `company_name_variants.v1` |

### 字段释义员（`field_describer`）

2026-09-18 加的第五个，按下面"什么时候再加一个"的四条过的：它是一次有边界的判断、结果由代码核验；卡点真实存在（对象表单的中文名、描述、展示字段必填，英文表头时顾问要逐个手写）；它所在的动作只有这一次模型调用；登记在 `AGENTS` 里。

| | |
|---|---|
| 判断什么 | 每个对象、每个字段的中文业务名和一句话描述，以及每个对象用哪个字段展示给人看 |
| 什么时候叫它 | 只在顾问在对象的属性页点"起草"时，一次 |
| 给它看什么 | 建模目的；每个对象的 key、名称、字段名、类型、长度、是否识别字段、每个字段最多 3 个示例值。**不给看**：整行数据 |
| 它交出什么 | 每个对象的中文名、描述、展示字段，和每个字段的中文名、描述 |
| 代码怎么核它 | 对象和字段必须是这份本体里的；展示字段必须是这个对象自己的字段；中文名和描述必须是短文字。不合格的剔除并写明原因 |
| 错了怎样 | 不重试；请求失败就照实报；起草的每一项标"模型"，人改过的去掉标记，再起草也不覆盖人写的 |
| 不许做 | 编造对象或字段；看不出含义时乱猜（提示词要求留空） |
| 提示词 | `company_field_descriptions.v1` |

字段释义员 R2 起还做第二件事：顾问在“要确认的事”里点“让模型给个建议”，它一次看每个代码列（如订单.状态码 0/1/2）各取值的行数，以及代码算出的“这些行和别的列的关系”（不给任何原始行），给每个取值猜一个含义和依据（提示词 `company_code_meanings.v1`）。代码核：列和取值必须真在数据里，含义是短文字；猜测只有在这个取值行数够多、并且表里有别的列跟它对得上时才预先选上，否则显示出来但不选。含义只有人确认了才算数（存在 element_state，各处显示“2 = 已取消”），没确认的各处标“含义未确认”。

字段释义员也在助手的“含义”模式里为**一个工作区对象类型**起草代码含义（R18，`POST /api/workspace/types/meanings-draft {id}`，只有建设者能用，规则同改这个类型：有属性不让你看、或受行规则限制，就拒绝）。一次调用，提示词仍是 `company_code_meanings.v1`。给它看的和上面一样：建模目的（类型的描述）、每个代码列的各取值行数和代码算出的“与别的列的关系”，**不给看**任何一行数据；已确认含义的列、标了不发送的列不会交给它。代码核：列和取值必须真在数据里，含义是短文字（同 `clean_draft`）；另由代码算出每列的检查：数据里有却没有含义的代码、已有含义但现在数据里没有的代码、这一列是否已确认（已确认的含义不进草稿、不会被盖掉）。起草不保存任何东西；卡片上逐项“采用/跳过”，应用时才走类型自己的含义更新（`POST /api/workspace/types/meanings`），由另一位建设者确认。没有模型凭据时回 503 和其他模式同样的提示。

### 对象类型建议员（`type_suggester`）

2026-11-14 加的第七个（工作区重建 A3a）：在“对象类型”页点“从数据集建议”，作为一条任务跑一次。

| | |
|---|---|
| 判断什么 | 这些数据集里有哪几类业务对象、各用哪几列做主键、目的真要用到哪些属性 |
| 给它看什么 | 建模目的；每个数据集的名称、行数，每列的名称、类型、不同取值数、空值数、是否整列不重复。**不给看**：任何一行数据、任何取值 |
| 它交出什么 | 对象类型（中文名、英文名、数据集、主键列、依据）和属性（列名、这一列为目的做什么） |
| 代码怎么核它 | 和人写的定义走同一道检查：数据集和列真存在；主键在全部行上唯一、没有空值，不能是小数或是/否列；英文名合规且不重复。没通过的剔除并写明原因 |
| 错了怎样 | 不重试；请求失败照实报。通过的存成“模型建议”（proposed，没有提出人），不能直接当作已确认；人打开保存才成为他的提议，再由另一位确认 |
| 不许做 | 给每一列都建属性；编造数据集或列 |
| 提示词 | `object_types.v1` |

### 组织梳理员（`org_mapper`）

2026-09-21 加的第六个：上传时选"组织架构"才走它。它读一份公开材料，按固定词表说出这家公司有哪些组织单元、岗位、人、工作环节，以及它们怎么隶属、汇报、担任、转任、负责、协作和交接。

| | |
|---|---|
| 判断什么 | 材料里写的组织：谁属于谁、谁担任什么、谁把什么交给谁、材料自己说不清楚的地方 |
| 什么时候叫它 | 组织架构模式的上传，每段材料一次（最多 12 段），互不相连 |
| 给它看什么 | 建模目的、这一段原文、前面几段已经认下的对象。**不给看**：别的文件 |
| 它交出什么 | 实体（key、类型、名称、一句话职责、原文引用、时期的年份）、关系（种类、两端、时间、交接内容、原文引用）、材料明说不清楚的地方 |
| 代码怎么核它 | 类型和关系只能是词表里的；两端类型要对得上；每条的原文引用必须在这一段里找得到；时间只留原文写法；交接必须写明交接什么。不合格的剔除并写明原因 |
| 错了怎样 | 不重试；某一段失败就跳过并记下来，其余段照常 |
| 不许做 | 用它自己知道的人、日期、汇报线补材料；把材料没说的写成结论 |
| 提示词 | `company_org_mapper.v1` |

### 管道逐行判断员（`row_judge`）

2026-11-14 加（管道里的 AI 判断）：管道里的“AI 判断”步骤，每一行一次调用，答案由代码存下、数、核。

| | |
|---|---|
| 判断什么 | 这一行里提示用到的那几个字段：属于哪个类别、抽出哪几项、一句话概括 |
| 给它看什么 | 只看提示里写到的字段，在行规则和“不发送”标记之后；别的列、别的行都不给 |
| 它交出什么 | `{"basis": 依据, "answer": 答案}` |
| 代码怎么核它 | 分类的答案必须在类别列表里；抽取的每一项类型要对；不合格的不写入，数成“不在列表里”或“答不出”。出错、不合格、空答案都不存，下次运行只重问这些行 |
| 错了怎样 | 不重试；失败的行在错误说明列里写明原因并计数，模型连不上时不再问后面的行 |
| 不许做 | 看没被提示用到的列；被人读过样本审核之前就让它的答案当主键、确认过的代码含义或确认过的 AI 生成属性 |
| 提示词 | `pipeline_row_judge.v1` |

#### AI 生成的派生属性也用它（A7，2026-12-07）

派生属性的第三种（前两种是函数和统计）：类型上的一个属性，每一行的值由模型给。它不是一条新的模型通路，而是派生属性自己带着的一个管道“AI 判断”步骤：提示的编译、发给模型的内容、答案的核对、记下的答案、分批和上限都是上面这张卡的；样本审核也是管道的那一套（同样的标注、计数和通过线）。代码在 `src/ontology_poc_generator/ai_properties.py`。

| | |
|---|---|
| 定义 | 提示（一段模板，`$列名` 放进这一行的值，只能用这个类型自己的列）；答案的格式（从固定列表里选一个类别、一个范围里的数、或不超过若干字的短文字）；样本审核要对上的行数；模型是服务现在用的那个，保存时记下 |
| 给它看什么 | 只看提示里写到的列；标了“不发送”的列在表单里不给选，写进提示就拒绝；保存之后才标“不发送”的，审核和计算都拒绝，一次也不问 |
| 代码怎么核它 | 同这张卡：不在列表里、超出范围、太长的答案逐行拒收并计数，不改写成别的值，那一行没有值 |
| 什么时候叫它 | 只在人点“样本审核”（标注过的行，最多 100 次调用）和“重新计算”时。重新计算只问这一版数据上、按现在的定义还没有结果的行（内容相同、已记下答案的不再问），最多 500 次调用，超了一次也不问；拒收和答不出的行保持原样，失败的行只在人点“重试失败的行”时再问，每版数据最多一次。按之前页面先说这次要问几次。一次动作只是一层调用，不串联 |
| 确认 | 样本审核没有按现在的定义通过、或者值没有在现在的数据上算过，不能确认；提出的人不能确认（同其他定义）。改提示、答案格式、用到的列、通过线或模型，都退回等人确认，原来的审核计数不再算通过。通过的样本审核也是确认的一部分：确认时记下审核的指纹（标注的行、期望答案、模型答案、提示版本）；改了标注，或审核不再通过，已确认的也退回；把改过的提示改回去，只有审核还是确认时那一次、并且仍然通过，才恢复确认。确认的人不能是提出它的人、上次确认后改过它的人，也不能是标注或审核过这批样本的人（“这批样本是你标注或审核的，要另一位来确认”）；因审核退回时，提出人不变 |
| 值 | 按数据版本存（`ai_value`，第一次计算时才建这张表），每行记下 agent、提示版本和模型。数据来了新版本，旧版本的值不给新版本用，标“要重新计算”，已确认的退回“需再看” |
| 在哪里标 | 属性卡、对象表、探索表、问答（拒答的那一行和回答用到的定义）、给智能体的定义和导出的说明里都写“AI 生成”；没确认时按未确认定义的规矩：灰色，“等待确认（可以确认的人：…）” |
| 令牌 | 不能建、改、审核、计算，也不能确认（`SIGNED_IN_POSTS`、`PERSON_ONLY_POSTS`） |
| 行规则 | 样本审核标注的行是数据里的行：属性卡只给这个人能看的行里的标注（行规则），去掉对他隐藏的列，其余只给一个数（“有 n 行标注看不到”）。受行规则或列限制的人不能抽样、标注、审核、计算 |
| 分组和筛选 | 短文字是模型逐行写的话：问答、探索、看板都不能按它分组或筛选（拒绝并说明原因），探索不给它的取值列表，也不按它搜索。类别和数被代码限定在列表或范围里，可以分组；回答和图表用 `ai_generated` 写出用到的 AI 属性 |

按“什么时候再加一个”的四条看：它没有加新的 Agent（还是 `row_judge`）；每次动作一层调用；有它的卡点是商用本体平台都给的第三种派生属性，没有它，团队要在管道里先算一列再建类型。

模型写的短文字会从这些出口出去，都带着“AI 生成”的标记，已登记在 `model_text.ALLOWED`（检查 D-1）：属性卡（`GET /api/workspace/types/<类型>/derived`，值、审核答案和旁边人写的期望答案）、保存、标注和审核的回复、对象表（`GET /api/workspace/types/<类型>/objects`）、探索表（`POST /api/workspace/explore/table`）。按类别或数分组时，分组的值从问答（`POST /api/workspace/ask` 的 `answer.groups`，和记下的 `qa_question`）和图表（`POST /api/workspace/explore/chart`、看板的 `dashboards/data|preview`）出去，也已登记；短文字不能分组，所以不从这些出口出去。

**模型写的内容跟着数据走（D-1，2026-12-08）。** 哪些列是模型写的，由写它的一方标在数据上（`workspace_store.model_written_columns`）：用例起草员写的版本里，模型写的列（`DRAFTED_MODEL_COLUMNS`：`purpose`、模型选来引用的条款 `requirements`、步骤 `steps`、预期值 `expected`，后两者虽然是用例语法，也是模型写的、值是模型选的；编号和规格版本是代码定的，不标）；管道的 AI 步骤写的列、从标了的输入算出来的列记在 `column_mark`（`ai`），输入是起草的用例也一样；但对模型写的列做计数、求和、平均、分位数，算出来的数是代码的，不带标记（最小、最大取的是其中一个值，仍带）。人在这样的版本上传新版本（覆盖或按键更新），按内容认列、不按表头：新版本的一列，非空格子里至少一半（`workspace_store.MATCH_SHARE` = 0.5）对得上旧版本某个标了的列，就还标着，不管它改了名、挪了位置、合并还是拆开。标哪些列和怎么认列是两回事。按相似认列只比那一列里检查 D-1 算作句子（prose）的格子：数字、日期、编号、短词、枚举一样的值，怎么对得上都不会带上标记。没有句子的标了的列（步骤、预期值、条款编号）按表头、位置和原样的格子认：新版本有同名的列（不分大小写），或者在原来的位置上、至少一半的格子原样没改，或者不论叫什么、放在哪，剩下的格子里至少一半（规范写法后）和那一列原样相同（有键按键逐行比，没键按多重集合比），就还标着。“剩下的格子”是去掉数字和只有一个词的格子：谁都可能打出这些，相同说明不了来历；但按工作区条款编号的写法（`workspace_store.CLAUSE_NUMBER`，`rule_items` 读条款编号也用它）引用条款的格子（`R1.1`、`R1.1; R1.2`）算数，引哪几条是模型选的。一格都不剩的列只按表头和位置认；所以人自己的一列数字不会从别的列带上标记。比之前两边都换成 D-1 的规范写法（`model_text.normal`：NFKC，全角变半角，大小写不分，去掉标点，连续空格算一个），检查 D-1 自己找模型的话也用同一个，所以全角、插逗号都躲不过。一格对得上，是指它就是那一列的某一句；或者和某一格有一段相同，长度用检查 D-1 自己的标准（6 个词，或含中文时 12 个字，`model_text.noted_runs`/`text_runs`，两边用同一个函数，不会各走各的），所以每格后面加几个字、两列合成一列都还标着；或者它是某一格里的一段、或包含某一格，至少 3 个词或 6 个中文字（`PIECE_WORDS`/`PIECE_CHARS`），拆开的两半都还标着。人新写的列不标，删掉的列就没了。检查 D-1 自己的段长没有降：在仓库里不是模型写的固定数据（`tests/fixtures`、`docs/pilot`，6845 个字符串）上，把段长降到 3 个词/6 个字，互不相干的文字会多撞上 101 处（4 个词/8 个字 37 处，5 个词/10 个字 9 处），误报太多；所以拆成 3 个词的碎片，D-1 自己认不出来，靠的是上传时带过来的标记。旁边写“某某改过”，每列记下来自哪一列、改了几格（`changes.model_written`，日志里一行 `model_text_kept`，改名的写在 `came_from`）。去掉标记要两个人（同 D19）：上传这一版的人申请认领指定的列（`POST /api/workspace/datasets/own {name, version, columns}`，日志 `model_text_own_requested`），只能认领内容不是模型写的列：这一版里至少一半的格子和模型写过的内容对不上（`workspace_store.model_ownable`，和上传带标记用同一套规则：规范写法后相同、共有 D-1 的一段、或是其中 3 个词/6 个中文字以上的一段）；比的是这个数据集名下模型自己产出的各版（起草员的、管道的）里模型写的格子，不看列名、位置和来历，每次申请和确认都重新算。内容就是模型写的列，叫什么名字、怎么来的都还标着，包括人自己加的一列全是 `R1.1` 的列；这是已知的限制：改掉它，不然就一直标着。另一位建设者或管理员确认（`POST /api/workspace/datasets/own/confirm {name, version}`，日志 `model_text_owned`，记下谁申请、谁确认、哪些列）；申请人自己不能确认，两步都只能本人登录页面来做，令牌不行；等确认的申请在数据集页上显示。起草员自己的版本和管道写出的版本不能认领。出去的每一处都按列说：数据集页、管道预览和试跑、对象表、探索表和探索里的单个对象、查询找出的列表（`POST /api/workspace/query`、MCP `ontopoc_query`）、页面的对象视图里，这些列带 `model_written: true`，页面标“AI 写的”；按这样的列分组时，图表、看板卡片、页面卡片、问答和查询的回答带 `groups_model_written: true`，分组的值和标签是模型写的，页面在图下或表头注明，算出来的数不算。下载的文件名带 `-AI-written`（起草员的版本仍是 `-AI-drafted`），`X-OntoPoc-Model-Written-Columns` 头列出这些列；用例核对和变更影响带 `model_written`。检查 D-1 不再按出口整个放行这些格子和分组，只放过列或结果上说了的。规范写法之后，同一批 6845 个字符串里撞上的从 143 处变成 144 处，多出 1 处互不相干的（143 处大多是固定数据之间的引用）。没盖住的：把起草的文件当作新数据集（新名字）上传，不和任何旧版本比，就是一份普通的上传；翻译成另一种语言再上传认不出来；拆得比 3 个词或 6 个中文字还碎的片段也认不出来。

**English.** Model provenance travels with the data. The producer marks it (the case drafter's version: the columns the model wrote, `DRAFTED_MODEL_COLUMNS` = `purpose`, `requirements`, `steps`, `expected`, the last two in the case grammar but the model's; the id and version code assigns are not marked; a pipeline's AI step, and anything a pipeline makes from a marked input, by `column_mark` `ai`); a count, sum, average or percentile code works out over a marked column is not marked (min and max are). A person's upload over a marked version keeps the mark by content, not header: a new column keeps it when at least half of its filled cells (`MATCH_SHARE` = 0.5) match one marked column, whatever its name or place. Marking and matching are separate. Matching by similarity reads only the marked column's cells D-1 counts as prose: numbers, dates, ids, short values and enum-like values never carry the mark that way. A marked column with no prose (steps, expected values, clause ids) keeps its mark by header (any case), by place with at least half its cells unchanged, or under any header in any place when at least half the new column's telling cells equal its cells in normal form (row by row by the key, else as a multiset). Telling cells leave out numbers and one-word cells, which anyone may type, but keep cells that cite clauses by the workspace's clause-number pattern (`workspace_store.CLAUSE_NUMBER`, which `rule_items` reads labels by): which clauses to cite was the model's choice. A column with no telling cell inherits only by header or place, so a person's own numbers never take a mark from another column. Both sides are compared in D-1's normal form (`model_text.normal`: NFKC, casefold, punctuation out, one space), which D-1's own detector uses too, so full-width text and inserted commas no longer hide a sentence (on the same 6845 fixture strings: 143 matches before, 144 after, one new chance match). A cell matches when it is one of those cells, shares a run with one by D-1's own measure (6 words, or 12 characters with CJK: `model_text.noted_runs`/`text_runs`, the same functions, so the carry and the check cannot drift apart), or is a piece of one or holds one of at least 3 words or 6 CJK characters (`PIECE_WORDS`/`PIECE_CHARS`); so words added to every cell, merged columns and both halves of a split stay marked. The version keeps "edited by" and, per column, its source column and changed-cell count. D-1's own run length stays at 6 words / 12 characters: on the repo's non-model fixtures (`tests/fixtures`, `docs/pilot`, 6845 strings) 3 words / 6 characters would add 101 chance matches between unrelated texts (4/8: 37, 5/10: 9), so a three-word fragment is caught by the carried mark, not by D-1 on its own. Taking the mark off takes two people: the uploader asks to own named columns (`POST /api/workspace/datasets/own`), and only a column whose content is not what a model wrote qualifies: at least half its filled cells hold no model content (`workspace_store.model_ownable`, by the carry's own rules: equal in normal form, a shared D-1 run, or a piece of 3 words or 6 CJK characters), read against the model-written cells of the versions a model produced under that name, not against names, places or history, and checked again on every request and confirmation. A column whose content is the model's stays marked whatever its name or history, a person's own all-`R1.1` column included: a known limit, edit it or it stays marked, another builder or an admin confirms (`POST /api/workspace/datasets/own/confirm`, never the requester); both person-only and logged, the pending request shown on the dataset page. Every route and download that serves those cells says so per column (`model_written`, `-AI-written`, `X-OntoPoc-Model-Written-Columns`), including the explorer's object, a query's list and the MCP `ontopoc_query` tool; groups by such a column carry `groups_model_written` on charts, board and page cards, Ask and Query answers. D-1 reads all of these instead of letting them through by route. Not covered: a drafted file uploaded as a new dataset under a new name is compared with nothing and is a plain upload; a translation is not recognised; fragments shorter than 3 words or 6 CJK characters are not followed.

### 条件解析员、管道编排员、管道说明员（`condition_parser`、`pipeline_planner`、`pipeline_explainer`）

2026-11-14 加：管道页里的“用一句话描述”、AI 按钮和“解释这些步骤”。三个都只交出草稿，没有应用之前管道里什么都没有。

| | |
|---|---|
| 判断什么 | 一句话是什么条件或什么算式；一句话要几步、每步用什么；这些步骤用大白话说是什么 |
| 给它看什么 | 选中节点的列名和类型、取值不多的列的取值和行数、已确认的代码含义；标了不发送的列只给名字和类型；整行数据不给 |
| 代码怎么核它 | 列、运算符、函数必须真存在；步骤只能读选中的节点或本次草稿里前面的步骤；一个代码值只有已确认的含义可以用，没有确认就变成一个问题，问题里列出看到的取值，不带推荐答案；出草稿前用当前数据试算一遍，给出每步的行数 |
| 错了怎样 | 不重试；不合格的草稿用文字说明为什么不能用。人回答问题时不再调用模型，用上一次的原话重新核 |
| 提示词 | `pipeline_condition_parser.v1`、`pipeline_planner.v1`、`pipeline_explainer.v1` |

### 规则起草员（`rule_drafter`）

2026-12-07 加的第十二个（C4），按“什么时候再加一个”的四条过的：一次有边界的判断，结果由代码逐项核验；卡点真实存在（规则条目的每个字段今天都要人手填，别的平台把这一步交给一段自由文本提示）；一次操作最多三次调用；登记在 `AGENTS` 里。

| | |
|---|---|
| 判断什么 | 确认过的文档里一条条款的句子，按目录里的哪些形式写成规则条目：起始状态、全部满足/任一满足的条件组、有先后的结果、类型化链接、逐字引用 |
| 什么时候叫它 | 只在建设者在文档的“规则条目”页点“用 AI 起草”时（`POST /api/workspace/rule-items/draft`，只能本人登录页面来做，令牌不行）。一个条款或一组条款编号；每次调用最多 10 个条款（一次操作的条款平均分到要用的几次调用里），一次操作最多 3 次调用，超过就在调用之前拒绝；每次调用的上限按服务商查表（`rule_drafter.OUTPUT_LIMITS`）：OpenRouter 回复 16000 个 token（含思考）；DeepSeek 自己的接口 8192；其他接口 8192。思考的设置按服务商和模型查表（`model_gateway.reasoning_for`）：OpenRouter 上的 `deepseek/*` 用 `reasoning: {"effort": "low"}`（实测它不理 `max_tokens` 上限），其他模型 `reasoning: {"max_tokens": 3000}`；DeepSeek 自己的接口不设。评分脚本可用 `--reasoning off|low|cap:N` 换掉这一次的设置。实际发出的设置记在调用记录和起草出的条目上。一次操作的写入要么全留要么全不留，中途出错不留半截 |
| 给它看什么 | 问到的条款原文；条款里的图（Word 文件里的 PNG、JPEG，W4）：只在配置的模型能读图时随调用发出（`model_gateway`：`EIP_MODEL_IMAGES`，没设就按模型查表），每次最多 8 张，提示词版本加 `+figures.v1`，没有图的调用和以前一个字节不差；模型不读图时照常起草，结果里写明哪些图没有读；引用仍然只能逐字来自条款的文字，所以只有图、没有 10 个字母或数字可引用的条款不发给模型：只问这样的条款就在调用之前拒绝（409），和别的条款一起问就在 `failed` 里列出，理由写明手写这条规则或用“用 AI 起草用例”（用例可以引用图）；2026-12-08 实测问过一次，模型读对了图，却只能引用“4.3 [fig-1]”，在 JSON 后面加了一段说明，整条回复不是约定的 JSON；词表的词和它的种类、取值或范围、单位、说明（标了“不发送”的列不给；term 一列标了就拒绝起草）；状态表的状态名（不给代码；状态表那一列标了“不发送”就拒绝起草）；目录里的形式名和各自的字段。**不给看**：任何数据集的数据行 |
| 它交出什么 | 每条：条款编号、逐字引用、kind、start、when、then、links；写不进目录的句子只交 `no_form` |
| 代码怎么核它 | 引用必须逐字在它说的条款里，否则剔除并列出；然后走 `rule_items.propose` 的同一个校验器逐字段核：词不在词表里拒绝，附最多 3 个相近的词；阈值写进词名拒绝；没列取值的词，取值要是条款原文里的字。写不进目录的句子存成没有结构的条目，进“待裁定的问题”（来源 `no_form`），不新造形式。引用别的条款（“R4.1”）由代码读成那一条款上的条目 |
| 错了怎样 | 不重试；某次调用失败或回复不是约定的 JSON，就报那几个条款没起草；回复到长度上限被截断时，留下截断之前完整的条目，没写到的条款列为“没有返回”（`not_returned`）；只想了没写（全部用在思考上）的，这次调用的条款全部列为没有返回；账户余额不足不再问后面的。每次调用照常记进 `model_calls.jsonl`，并记下模型停下的原因（`finish_reason`）和 token 用量 |
| 不许做 | 编造形式、字段、词或引用；覆盖已有的条目：和已确认的、或人自己写的条目说得一样就报“已覆盖”，其余都作为新草稿加在旁边（suffix m1、m2…）。起草的条目记在按按钮的人名下（他不能自己确认），带上 Agent、模型和提示词版本，等级一直是“草稿”，直到有人重新提出；两次一样的草稿只得一个“先看这里”的标记，不升级 |
| 提示词 | `rule_drafter.v1` |

评分脚本 `scripts/score_rule_drafter.py` 在投药泵样例（虚构）的条款上跑它，和人写的规则条目逐条款比：形式、词和取值都对上算匹配，另报多出、缺少、被拒、被剔除。测试里用手写的回复；给了模型的环境变量就用真实模型。

**English.** The rule drafter (`rule_drafter`, prompt `rule_drafter.v1`, added 2026-12-07 as C4).

| | |
|---|---|
| What it judges | How a clause of a confirmed document reads as rule items in the catalogue's forms: start state, an all/any condition group, ordered results, typed links, a verbatim quote |
| When it is called | Only when a builder presses "Draft with AI" on a document's Rule items tab (`POST /api/workspace/rule-items/draft`, a person signed in to the page, never a token), for one clause or a list of clause numbers: at most 10 clauses a call (an action's clauses spread evenly over the calls it needs) and 3 calls an action, refused before any call when the list needs more; each call's limits come from a table by provider (`rule_drafter.OUTPUT_LIMITS`): OpenRouter 16000 tokens, thinking included; DeepSeek's own API 8192; any other endpoint 8192. The thinking setting comes from a table by provider and model (`model_gateway.reasoning_for`): on OpenRouter `reasoning: {"effort": "low"}` for `deepseek/*` (measured: it ignores a `max_tokens` cap) and `{"max_tokens": 3000}` for other models; none on DeepSeek's own API. The scorer's `--reasoning off|low|cap:N` replaces it for one run. The settings sent are kept on the call log and on each drafted item. An action's writes are kept or taken back together |
| What it sees | The clauses asked about; their figures (a Word file's PNG and JPEG, W4), only when the configured model reads images (`model_gateway`: `EIP_MODEL_IMAGES`, else by model), at most 8 a call, the prompt version then ending `+figures.v1`, and a call without figures goes out byte for byte as before; without such a model the draft goes on and says which figures were not read; a quote still comes word for word from the clause's text only, so a clause that is only a figure, with fewer than 10 letters or digits to quote, is not sent: asked alone it is refused before any call (409), asked with others it is listed in `failed`, the reason saying to write its rule by hand or draft its cases with AI (a case may cite the figure); asked once for real on 2026-12-08, the model read the figure right but could only quote "4.3 [fig-1]", added prose after its JSON, and the reply was not the agreed JSON; the vocabulary's terms with their kind, values or range, unit and description (a column marked not to be sent is left out; a term column so marked refuses the draft); the state map's state names, not their codes (a state map column marked not to be sent refuses the draft); the catalogue's form names with their fields. **Not**: any data row of any dataset |
| What it returns | Per item: clause number, verbatim quote, kind, start, when, then, links; `no_form` alone for a sentence no form can say |
| How code checks it | The quote must be word for word in the clause it names, else the item is dropped and listed. Then the validator `rule_items.propose` uses, field by field: a term not in the vocabulary is refused with up to 3 near matches; a threshold in a term name is refused; a value of a term with no listed values must be the clause's own words. A sentence that fits no form is kept with no structure and raises a question in the question queue (source `no_form`); no form is invented. A reference to another clause ("R4.1") is read by code as the item on that clause |
| On error | No retry; a failed call or a reply that is not the agreed JSON is reported for its clauses; a reply cut off at the length limit keeps its complete items before the cut and lists the clauses it did not reach as `not_returned` (all of a call's clauses when it wrote nothing but thinking); an empty account stops the calls after it. Every call goes to `model_calls.jsonl`, with why the model stopped (`finish_reason`) and the token usage |
| What it must not do | Invent a form, field, term or quote; write over an item: a draft that says what a confirmed or a person's own item says is reported "already covered", anything else is added alongside as a new draft (suffix m1, m2, ...). Drafts are put forward in the name of the person who pressed the button (who cannot confirm them), carry the agent, model and prompt version, and stay at level drafted until a person proposes them again; two identical drafts get only a "look here first" flag, never a level |
| Prompt | `rule_drafter.v1` |

The scorer `scripts/score_rule_drafter.py` runs it on the invented dosing-pump clauses and compares, clause by clause, with the hand-written rule items: matched (form, terms and values), extra, missing, refused, dropped. Tests use hand-written replies; with a model key in the environment it runs the real model.

### 用例起草员（`case_drafter`）

2026-12-07 加的第十三个（C5a），按“什么时候再加一个”的四条过的：一次有边界的判断，结果由代码逐项核验；卡点真实存在（别的平台的默认 Agent 用一段提示从需求文档起草用例，结构和正反、边界的拆分受测试实验室欢迎，但每条用例自报的“来源”没人核，一个 500 ms 的默认值出现 68 次没人标出来）；一次操作最多三次调用；登记在 `AGENTS` 里。形状是“AI 直接起草 → OntoPoc 核 → 人裁定”。

| | |
|---|---|
| 判断什么 | 确认过的文档里的条款该有哪些测试用例：正常路径、每个独立条件的真和假、全部满足/任一满足的组合、边界、持续时间、故障恢复；条款之间的配合（先后与计时、一个条款给另一个条款造的前提、条件同时成立、冲突与谁优先、故障后的恢复、故障记在谁头上）；每条用例的步骤、预期值、它验证的条款、设计方法，以及每一步、每个预期值依据哪些条款和词 |
| 什么时候叫它 | 只在建设者在“用例核对”页点“用 AI 起草用例”时（`POST /api/workspace/case-sets/draft`，只能本人登录页面来做，令牌不行；和用例核对一样，要不受类型名单、列规则、行规则限制）。条款默认是文档上规则条目引用的那些（没有就是全部带编号的条款），也可以给一组编号；条款最多分 2 次调用，每次多少个按服务方的回复长度上限算（约 2250 个 token 一个条款，最多 14 个：OpenRouter 32000 是 14 个，8192 是 3 个；用例比规则条目长：一个条款约 5 个用例、每个约 250 个 token），用最少的调用次数，同一节的条款（R6.1、R6.2、R6.3）放在同一次里，放不下才按个数平分；有两个或更多条款时，最后再调用一次，把问到的条款一起给它看，只起草条款之间配合的用例；一次操作最多 3 次调用、28 个条款（8192 的服务方是 6 个），超过就在调用之前拒绝；分几次起草时，不同操作的条款之间的配合不核（待做）。2026-12-08 的 G2 测量是加这一次调用的原因：每次 9 个条款、没有这一次时，起草的用例集覆盖了 96 项必需行为里的 53 和 54 项（同一个模型直接问一次是 89 项），差的几乎都是跨条款的，因为一次调用引用没发给它的条款就记错误。每次调用的回复长度上限按服务方定（含思考：OpenRouter 32000 个 token，DeepSeek 自己的 API 和其他 8192），思考的设置按服务方和模型定（`model_gateway.reasoning_for`：OpenRouter 上 deepseek/* 用 `effort: low`，因为它不理会 `reasoning.max_tokens`，其他模型上限 3000 个 token；别的服务方不发）；这两项设置记在调用记录和起草的用例集上 |
| 给它看什么 | 问到的条款原文（问到的其他条款和它们点名的条款作为上下文，用来把用例的前提摆对）；这些条款里的图（Word 文件里的 PNG、JPEG，W4），只在配置的模型能读图时随调用发出，每次最多 8 张，要覆盖的条款的图在前，提示词版本加 `+figures.v1`，没有图的调用和以前一个字节不差；模型不读图时照常起草，用例集上写明哪些图没有读；词表的词和种类、取值或范围、单位、说明（标了“不发送”的列不给；term 一列标了就拒绝）；状态表的状态名（不给代码）；通过的执行记录里每个词见过的不同取值和计时（只是取值，只给词表认得的：列出的取值、范围内的数、状态表里的状态；没列取值也没范围的词一个值也不给；标了不发送的列一个值也不给）；设计方法的名单。只用确认过的文档、词表和状态表。执行记录可以不给（2026-12-08 起，第一小时走查发现只有需求文档的实验室卡在这里）：词和状态本来就来自规则条目写明的确认过的词表和状态表，不给时不发观察到的取值、来源只让选“条款”和“默认值”、模型仍说是观察到的值算默认值并记提示、用例核对在没有运行的情况下跑（没有一个值是“通过的运行里见过”），页面写明没有用运行证据；既没有规则条目也没写明词表时拒绝，说缺什么并链到文档。没有任何通过的运行时，有两项核对做不了（输出在触发之前停在什么值、有没有运行和用例读出的值相反），靠它们的结论记为“要看一眼：没有运行证据”（needs_runs），不算通过，单独计数。起草只依据确认过的规则条目（D21）：默认问的条款、词表、核对用的规则都只取确认过的，只有提议中的规则条目给出的值算默认值；只有提议中的规则条目时拒绝，说它们在等确认并链到文档。**不给看**：任何数据集的任何一行、任何一条执行记录 |
| 它交出什么 | 要覆盖的和读不了的条款；每条用例的目的、验证的条款、设计方法、步骤、预期值（每个预期值说来自条款、观察到的值还是它自己定的默认值，`within` 时间也说）、每步和每个预期值的 `sources`、待确认的事；最后是覆盖报告：覆盖和没覆盖的条款、输入里看到的矛盾、要人决定的事、不能自动化的步骤 |
| 代码怎么核它 | 字段类型不对、方法或来源标签不在名单里、词或状态不在词表里（附最多 3 个相近的）、取值不是这个词的、写不进 plain 格式的，整条用例拒绝并写明原因，从不崩。引用只在确定错了时才记错误（D26：标出来的错误不能错）：条款编号文档里没有、来源既不是条款、图也不是词表里的词、引用的图文档里没有、引用或验证的条款或图没有发给模型；这些都在用例自己的写法里改得掉（D27）。引用了图的用例写明是哪张图、在哪个条款。引用的条款要写出引用它的那几步、那几个预期值的词或状态（W4：按名字，先做 NFKC、大小写折叠、“_”“-”当空格、空白合并再比；词表里三个词以内的说明也算名字，如 “Pump run command”；状态算上别名），或者含有这条用例引用的图；都没有的只记提示“引用的来源没有提到……”：在评审过的独立用例集上量过（2026-12-08，起草员的 P、Q 两套逐步，R、S 和 arm 2 按 requirements），它标出 3 处，被评为引用错误的 0 处（精确率 0/3），被评为引用错误的 3 条它一条也没标出（这 3 条错在条款管不管这件事，名字看不出来），所以按 D26 只做提示，不判失败。一个词表里的名字都没写、也没有被引用的图的条款，记提示“无法按名字核对这个引用”。一个条款只有在是文档里的、发给了这次调用、并且被这条用例的某一步或某个预期值在 sources 里引用时，才算这条用例验证了它：“覆盖了的条款”只数这样的；列在 clauses 里却没被引用的记提示。配合那一次调用写的用例要有两个或更多这样的条款，不够的整条拒绝并写明原因；它可以引用问到的任何条款。留下的用例按 `plain` 格式存成一个新的数据集版本，名字按文档的编号定（`drafted-cases-<编号>`），来源写明 Agent、提示词版本和模型；这个名字下现在的版本如果不是用例起草员为这份文档起草的，就拒绝，不会盖掉，马上跑用例核对：每个预期值由核对标成规则、通过的执行记录或默认值，和模型自己的说法并排显示；默认值的个数排在最前，同一个默认值按值合计（“within 500 ms × 68”）。“没覆盖的条款”由代码按条款清单算，不信模型的说法，两者不同就都显示 |
| 错了怎样 | 不重试；某次调用失败或回复不是约定的 JSON，就报那几个条款没起草；回复到长度上限被截断时，留下截断之前完整的用例，没写到的条款列为“没有返回”（`not_returned`），只想了没写的，这次调用的条款全部列为没有返回；账户余额不足不再问后面的；一次都没回来就报错。任何一次调用的回复到长度上限被截断（哪怕条款都写到了），都记进用例集的 `cut`，页面上照说；配合那一次调用失败或被截断不算哪个条款没有返回，用例集上的 `interactions` 写明问没问、留下和拒绝了几条、回复是完整、截断还是什么都没有。核对的错误和遗漏进“待裁定的问题”（来源 `case_check`：每条不通过的起草用例问“改好还是删掉”，问到的条款上每条有必需检查没覆盖的规则条目问“再起草还是不需要”）。每次调用照常记进 `model_calls.jsonl` |
| 不许做 | 编造阈值或时间（不知道的写进“待确认”）；用文档没写的条件；把任何东西标成“已确认”：起草的用例集和每条用例的级别都是“草稿”，记在按按钮的人名下，带上模型和提示词版本 |
| 提示词 | `case_drafter.v2`（条款那几次用 `SYSTEM_PROMPT`，配合那一次用 `INTERACTION_PROMPT`；v1 只有前者，每次 9 个条款、OpenRouter 16000） |

评分脚本 `scripts/score_case_drafter.py` 在投药泵样例（虚构）上跑它：报 66 项必需检查覆盖了几项、用例核对的错误和提示、引用失败、默认值个数，旁边是 `tests/fixtures/dosing/independent/` 里三套独立用例集用同一个核对跑出的同样几个数；原始回复连同模型停下的原因和 token 用量写进 `--out` 的 `replies.jsonl`（不含密钥）。测试里用手写和录好的回复；给了模型的环境变量就用真实模型，`--model` 换同一个端点上的别的模型，`--reasoning off|low|cap:N` 换这次运行每次调用的思考设置。

**写进实验室自己的 Excel 模板（W3，`case_template.py`，不调用模型）。** 建设者在“用例核对”页上传一个示例 .xlsx，代码用上传数据的同一个读取器读它（大小、单元格上限；带宏的文件不收；公式单元格连同公式（包括数据透视的计算字段）、指向其他工作簿的链接、导出不带的内容（按种类计数）都列出来，不计算；表头超过 200 个字符、或从表头合并到下面行的合并区域，拒绝并写出位置），读出工作表、表头行和示例行，再只按表头的名字和中英文同义词提出列的对应（用例编号、标题、前置条件、步骤、预期结果、验证的条款、引用的来源、设计方法、待确认、默认值个数、级别、文档；执行时才填的列提成“留空”）。对应存成一个约定 `convention:<英文名>`，和别的定义一样一个人提出、另一个没改过它的人确认，改了就重新等确认；模板文件单独存，不是数据集。导出（`GET /api/workspace/case-sets/export?set=&template=`，什么都不写）：对应没确认、放用例的工作表上有一列既没对应也没标“留空”，就拒绝并写出列名；否则新建一个工作簿，只按白名单带过去：工作表的名字和顺序；保留的工作表上每个单元格的值和样式（字体、填充、边框、对齐、数字格式；表头以下的单元格只带纯数字或日期格式，带文字、分段 ; 或 @ 的格式换成常规，免得显示的不是值），放用例的工作表只带表头行；列宽、行高、冻结窗格和合并区域（放用例的工作表只带表头行里的）；再一个用例一行，按模板的列序写，用第一行示例的样式，文字一律按文字写（开头的 = 不是公式）。导出不写任何公式：公式单元格换成 Excel 上次保存的值，没有就留空，并记进来源表。别的都不带（图表、绘图、图片、数据透视、表格、数据验证、条件格式、定义名称、外部链接、批注、超链接、自定义 XML、控件）；上传时按种类和个数列出来，来源表也按种类计数；再加“OntoPoc note”（默认值个数按值合计、级别草稿、约定和确认人、公式和没带上的内容）和“OntoPoc provenance”（每个写过的单元格标起草、引用条款、执行记录、默认值、代码或留空，用例编号是代码给的；每个换掉的公式和它的原文）。验证的条款一栏只写代码认定被引用的条款，也就是覆盖率算的那些；用例列了却没有任何一步或预期值引用的条款不写进去，在来源表里记作“列为验证、没有引用”。和起草的数据集下载一样，文件名带“AI起草”，`X-OntoPoc-Drafted-By-Model` 头写着用例集的来源，`X-OntoPoc-Model-Written-Columns` 头按模板的表头列出模型写的列，页面在导出链接旁写同一句提示；D-1 只放过来源表标为起草者写、又在这些列里的单元格。没有执行记录时，没有单元格标“执行记录”，核对给出“要看一眼：没有运行证据”的用例在预期结果的来源里写明，说明表也写明没有用执行记录。前置条件是用例第一次变化（边沿、保持或等待）之前设的值。页面上按列表挑条款、词表和状态表，列出以前起草的用例集可以重新打开。

**English.** The case drafter (`case_drafter`, prompt `case_drafter.v2`, added 2026-12-07 as the thirteenth, C5a): "a model drafts, OntoPoc checks, a person rules".

| | |
|---|---|
| What it judges | Which test cases the clauses of a confirmed document call for: the normal path, each independent condition true and false, all/any combinations, boundaries, durations, recovery after a fault; how clauses act together (order and timing, a precondition one clause sets up for another, conditions true at once, conflicts and precedence, recovery after a fault, which fault is blamed); each case's steps, expected values, the clauses it verifies, its design method, and the clauses and terms each step and expected value relies on |
| When it is called | Only when a builder presses "Draft cases with AI" on the Case check page (`POST /api/workspace/case-sets/draft`, a person signed in to the page, never a token; like the case check, for a builder no type list, column rule or row rule limits). By default the clauses the document's rule items cite (else every numbered clause), or a list of clause numbers: the clauses in at most 2 calls of as many as the provider's output limit holds (about 2250 tokens a clause, at most 14: 14 at OpenRouter's 32000, 3 at 8192; cases are longer than rule items: about 5 cases a clause, about 250 tokens a case), as few calls as hold them, a section's clauses (R6.1, R6.2, R6.3) in the same call, split evenly by count only when no cut between sections fits; with two clauses or more, one last call sees every clause asked together and drafts only the cases where they act together; at most 3 calls and 28 clauses an action (6 at a provider answering 8192 tokens), refused before any call when more are needed; when a document is drafted in parts, how clauses of different actions act together is not checked (a follow-up). The G2 measurement of 2026-12-08 is why the last call exists: at 9 clauses a call with no such call, the drafted sets covered 53 and 54 of 96 required behaviours (the same model asked once: 89), missing nearly every cross-clause one, because a call that cites a clause it was not sent is an error. Each call's reply limit, thinking included, follows the provider (OpenRouter 32000 tokens, DeepSeek's own API and any other 8192) and its thinking setting the provider and model (`model_gateway.reasoning_for`: on OpenRouter `effort: low` for deepseek/*, which ignores `reasoning.max_tokens`, a 3000-token cap for others; none elsewhere); both settings are kept on the call log and on the drafted set |
| What it sees | The clauses asked about (with the other clauses asked and the clauses they name, as context, to set a case up so that it can fail); their figures (a Word file's PNG and JPEG, W4), only when the configured model reads images, at most 8 a call, those of the clauses to cover first, the prompt version then ending `+figures.v1`, and a call without figures goes out byte for byte as before; without such a model the draft goes on and the set says which figures were not read; the vocabulary's terms with their kind, values or range, unit and description (a column marked not to be sent is left out; a term column so marked refuses the draft); the state map's state names, not their codes; the distinct values (and timings) each term was observed at in passed executed records, only values the vocabulary takes (a listed value, a number in range, a state of the map; none of a term with neither listed values nor a range), none from a column marked not to be sent; the list of design methods. Only a confirmed document, vocabulary and state map. Executed records are optional (since 2026-12-08: the first-hour walk found them a wall for a lab with only its requirements): the terms and states already come from the confirmed vocabulary and state map the rule items name. Without them no observed value is sent, the model is offered only "clause" and "default" as sources, a value it still says was observed counts as a default with a note, the case check runs on no run (no value is ever "seen in a passed run"), and the page says no run evidence was used. With no rule item and no vocabulary named, the draft is refused, naming what is missing and linking to the document. With no passed run at all two checks cannot be made (what an output rests at before the trigger, and whether a run goes against a value the case reads): a verdict that rests on either is "needs a look: no run evidence" (needs_runs), never a pass, counted apart. Drafting rests on confirmed rule items only (D21): the clauses asked by default, the vocabulary and the items the check holds the cases against are the confirmed ones, and a value only a proposed item gives is a default; with only proposed items the draft is refused, saying they wait for confirmation and linking to the document. **Not**: any row of any dataset, any executed record |
| What it returns | The clauses it will cover and those it cannot read; per case: purpose, clauses verified, design method, steps, expected values (each saying whether it comes from a clause, an observed value or its own default choice, and the same of a `within` time), `sources` for each step and expected value, points to be confirmed; then a coverage report: clauses covered and not, contradictions seen in the inputs, decisions a person must make, steps that cannot be automated |
| How code checks it | A field of the wrong type, a method or source label not on the list, a term or state outside the vocabulary (with up to 3 near matches), a value the term does not take, or anything the plain grammar cannot write refuses the case with a reason; nothing crashes. A citation is an error only when it is certainly wrong (D26: a flag must not be wrong): a clause id the document does not have, a source that is neither a clause, a figure nor a term of the vocabulary, a figure the document does not have, a clause or figure cited or verified that was not sent to the model; each is fixed in the case itself (D27). A case citing a figure names the figure and its clause. A cited clause should name a term or a state of the steps and expected values that cite it (W4: by name, matched after NFKC, case folding, "_" and "-" read as spaces and spacing collapsed; a vocabulary description of three words or fewer counts as a name, such as "Pump run command"; a state's other names count), or hold a figure the case cites. One that does neither is a note, "cited source ... doesn't mention ...": measured on the adjudicated independent sets (2026-12-08: the drafter's sets P and Q step by step, R, S and arm 2 by their requirements), it raised 3 flags and 0 were adjudicated citation errors (precision 0 of 3), and it caught none of the 3 adjudicated citation errors (each is about what a clause governs, which names cannot show), so by D26 it is a note, never a failure. A clause naming nothing of the vocabulary and holding no figure the case cites is a note, "can't check this citation by name". A clause counts as verified by a case only when it is a clause of the document, was sent to the call, and some step or expected value of the case cites it in its sources: covered clauses count only those, and a listed clause cited nowhere gets a note. A case from the interaction call needs two such clauses or more, else it is refused with a reason; it may cite any clause asked. The cases kept are stored in the `plain` grammar as a new dataset version named from the document's id (`drafted-cases-<id>`), whose origin names the agent, prompt version and model; when the current version under that name is not one the case drafter drafted for this document, the draft is refused rather than written over it, and the case check runs on it at once: each expected value is labelled rule, evidence (seen in a passed run) or default by the check, beside the model's own claim; the default count heads the set, each default value counted across cases ("within 500 ms × 68"). Uncovered clauses are worked out by code from the clause list, never taken from the model; when its claim differs, both are shown |
| On error | The dataset version, check run and set of one action are kept or taken back together; a reply holding a lone surrogate is not JSON; a refusal repeats at most 300 characters of what the model wrote. No retry; a failed call or a reply that is not the agreed JSON is reported for its clauses; a reply cut off at the length limit keeps its complete cases before the cut and lists the clauses it did not reach as `not_returned` (all of a call's clauses when it wrote nothing but thinking); an empty account stops the calls after it; nothing back at all is an error. Any call cut off at the length limit, even one that reached all its clauses, is named in the set's `cut` and on the page. An interaction call that fails or is cut off leaves no clause "not returned"; the set's `interactions` says whether it was asked, how many cases it kept and refused, and whether its reply was whole, cut or nothing. The check's errors and omissions go to the question queue (source `case_check`: each failing drafted case, "fix it or drop it"; each rule item on an asked clause with a required check no case covers, "draft more or not needed"). Every call goes to `model_calls.jsonl` |
| What it must not do | Invent a threshold or a time (an unknown one goes to "to be confirmed"); use a condition the document does not state; mark anything confirmed: the set and every case stay at level drafted, in the name of the person who pressed the button, with the model and prompt version |
| Prompt | `case_drafter.v2` (`SYSTEM_PROMPT` for the clause calls, `INTERACTION_PROMPT` for the interaction call; v1 had only the first, 9 clauses a call, OpenRouter 16000) |

The scorer `scripts/score_case_drafter.py` runs it on the invented dosing-pump fixture and reports the required checks covered of 66, the case check's errors and notes, citation failures and the default count, beside the same numbers for the three independent case sets in `tests/fixtures/dosing/independent/` held by the same check; the raw replies, with why the model stopped and the token usage, go to `replies.jsonl` in `--out` (no key). Tests use written and recorded replies; with a model key in the environment it runs the real model, `--model` names another on the same endpoint, and `--reasoning off|low|cap:N` sets the thinking of every call in the run.

**Into the lab's own Excel template (W3, `case_template.py`, no model).** On the Case check page a builder uploads a demo .xlsx. Code reads it through the uploads' own reader (size and cell caps; a file with macros is refused; formula cells are listed with their formulas (a pivot's calculated fields too), links to other workbooks with their targets, and what the export will leave out by kind and count, never worked out; a header over 200 characters, or a merged range running from a header down into the rows below, is refused by its cell or range): its sheets, header rows and example rows. It proposes the column mapping from the header names alone, by name and synonym in English and Chinese (case id, title, preconditions, steps, expected result, clauses verified, sources cited, design method, to be confirmed, default count, level, document; a column filled when a case runs is proposed as "leave empty"). The mapping is a convention, `convention:<English name>`, put forward by one person and confirmed by another who did not change it, like any definition; an edit puts it forward again. The file is kept apart and is never a dataset. The export (`GET /api/workspace/case-sets/export?set=&template=`, nothing written) refuses an unconfirmed mapping and names each column of the cases sheet that has no mapping and is not marked "leave empty". Otherwise it builds a new workbook from a whitelist: the sheet names and order; each kept sheet's cell values and looks (font, fill, border, alignment, number format; below a header only a plain number or date format, a format with literal text, ; sections or @ becoming General so what shows is the value), on the cases sheet the header rows only; column widths, row heights, frozen panes and merged ranges (on the cases sheet, those within the header rows); then one row per case in the template's column order, in the first example row's look, text always as text (a leading = is no formula). It writes no formula at all: a formula cell becomes the value Excel last saved, or empty when there is none, and is listed in the provenance sheet. Nothing else is carried (charts, drawings, images, pivots, tables, data validations, conditional formats, defined names, external links, comments, hyperlinks, custom XML, controls); the upload lists each kind with its count and the provenance sheet counts them. It adds "OntoPoc note" (the default count grouped by value, level drafted, the convention and who confirmed it, formulas replaced and what was left out) and "OntoPoc provenance" (each cell written: drafted, cited clause, observed run, default, code or left empty, the case id being code's; and each formula replaced, with its text). The clauses column holds only the clauses code accepted as cited, the ones coverage counts; a clause a case lists but no step or expected value cites is left out of it and recorded in the provenance sheet as "claimed, not cited". Like the download of a drafted dataset, the file name says AI-drafted, the `X-OntoPoc-Drafted-By-Model` header carries the set's origin, the `X-OntoPoc-Model-Written-Columns` header names the model's columns by the template's headers, and the page puts the same note beside the export link; D-1 clears only a cell the provenance sheet says the drafter wrote in one of those columns. Without executed records no cell is an observed run, an expected value of a case the check calls "needs a look: no run evidence" says so in its provenance, and the note says no records were used. Preconditions are the values a case sets before its first change (an edge, a hold or a wait). The page picks the clauses, the vocabulary and the state map from lists, and lists past sets to reopen.

### 看板起草员（`board_drafter`）

2026-12-07 加（A12）：在“看板”页的“描述一个看板”里写一句话，它起草一个看板，代码核每一条查询，人点“应用”才保存。按“什么时候再加一个”的四条过的：一次有边界的判断、由代码核；卡点是建设者要一个组件一个组件地手填看板；这个动作最多三次模型调用；登记在 `AGENTS` 里。

| | |
|---|---|
| 判断什么 | 这句话要的看板由哪几个组件组成：每个组件是看板已有的一种图（单个数字、柱状图、饼图、统计表）、一条本体查询（OntoPoc Query）和一句说明 |
| 什么时候叫它 | 只在建设者点“起草”时（`POST /api/workspace/dashboards/draft {sentence}`）。只有本人登录页面能做，令牌不能（不论范围）；浏览者不能 |
| 给它看什么 | 和出题员一样：这个人能看到的已确认对象类型、属性和类型、已确认的代码含义和视图、已确认的派生属性和关系、取值不多的列的取值。**不给看**：任何一行数据；标了不发送的列不带取值和含义；对这个人隐藏的列不在里面 |
| 它交出什么 | 看板标题和最多 8 个组件，每个组件：图的种类、一条本体查询、可选的视图名、一句说明 |
| 代码怎么核它 | 每条查询用 `compile_query` 对着这个人能看到的东西编译（另加他能看到、还没确认的派生属性和视图）；缺类型、属性或关系的剔除，并按编译器的原话列出原因；图的种类要和查询的形状对得上；能用浏览器（explorer）画的变成图组件，画不了的（沿关系计数、占比、按月、代码列上的条件）变成本体查询卡片；再按看板的算法算一遍，算不出来的剔除并写明原因。用到没确认的定义的组件保留，灰色显示，写“等确认（谁能确认）”，和已有看板的规则一样（本体查询卡片不能灰着存，这种剔除并说明）。每个组件带口径行：用了哪些定义、谁确认的、哪一版数据。查询里写的 `o IN VIEW 视图名` 和“视图”字段一样，就是组件取行的视图（图存进视图，本体查询卡片写在文字里）；一个组件写了两个不同的视图就剔除并说明。组件显示的查询（`query_text`）由代码按看板保存、运行的那份写出，不用模型写的文字：图的视图写成 `o IN VIEW 视图名`（和问答回答里的写法一样，贴回去能跑），统计表把算的每一项（个数、有值、求和、平均、最小、P25、中位数、P75、最大）都写上；一条查询只算一个数，所以统计表这段文字是给人看的，不拿去再跑 |
| 错了怎样 | 不能用的组件连同原因发回去让它改，只发这些；一次都没改好就停，最多三次调用。回复不是 JSON、字段类型不对、有单独的代理码位（lone surrogate）：拒收并写明原因，不崩 |
| 不许做 | 写目录里没有的名字；参数、SELECT GRAPH、SELECT LIST/ONE、today；**保存任何东西**：起草的结果只是预览（`dashboards.preview`），人点“应用”才走普通的保存看板（`POST /api/workspace/dashboards`），记在他名下 |
| 提示词 | `board_drafter.v1` |

打分：`scripts/score_board_drafter.py` 用真实模型跑 `tests/fixtures/planted/board-requests-v1.json` 里 8 句虚构的请求，每句和人写的期望组件按算出的数比对（对上、多出、缺少），并列出被剔除的查询。

### 记忆起草员（`memory_writer`）

2026-12-14 加（5.1）：在“记忆”页选一段自己的对话，它从里面提出最多 5 条候选笔记（知识、经验、事实）。一次有边界的判断、由代码核；最多一次模型调用；登记在 `AGENTS` 里。

| | |
|---|---|
| 判断什么 | 这段对话里哪些话值得留下，每条是知识（团队怎么说、怎么读）、经验（试过什么、结果如何）还是事实（靠数据的数）；写一个不超过 4 个词的主题和一句不超过 300 字符的话 |
| 什么时候叫它 | 只在本人点“提出笔记”时（`POST /api/workspace/memory/propose {thread}`），只有本人登录页面能做，令牌和演示访客不能；开关关着的人不叫，也不花一次提问额度 |
| 给它看什么 | 这个人自己在那段对话里的问题，和后续追问带的东西一样：计划、每一步的个数、数字（`ask_steps.carry`）；不给任何一行数据，别人的回答不给 |
| 代码怎么核它 | 种类、主题、句子逐条核（纯文字、无控制字符和看不见的字符、不像提示词标记行）；事实要这几轮读过类型；重复的剔除；一次最多 5 条；和这个人能看到的、已确认的同主题笔记说法不同的，扣进冲突队列。读了什么类型、数据集由代码从这几轮记下，不由模型说 |
| 不许做 | 直接生效：每一条都是候选，人对照一份文件的具体版本确认之后才会进提问；确认的人不能是提出或改过它的人（两人确认开着时） |
| 提示词 | `memory_writer.v1`；确认过的笔记进提问时另有 `memory.v1` 一块 |
| 已知的限制 | 确认过的笔记只进不带智能体配置的提问；经过有范围的智能体配置（配置都要写至少一个对象类型）提问时，提示词里没有记忆这一块 |

## 调用记录

服务把每次模型调用追加一行到 `output/ontology-runs/model_calls.jsonl`：什么时候、哪个 Agent、提示词版本、哪个模型、用了多少毫秒、成功还是失败、失败原因前 200 字；调用自己设了回复长度或思考上限的，记下发出去的设置（`settings`）；模型说了的话，再记它停下的原因（`finish_reason`，比如 `length` 是到了长度上限）和 token 用量。只记这些，不记提示词和回答的全文（全文里有数据）；评分脚本把失败调用的原始回复（最多 2 万字）存进它自己的输出目录，不进这里。

用途：查某次上传到底调了几次模型、哪一步慢、换提示词版本之后失败率有没有变。

## 什么时候再加一个

全部满足才加：

1. 它是一次有边界的判断，结果由代码核验；它不决定调用谁。唯一放宽的是问题的查询计划（2026-12-07，见 [PRODUCT.md](PRODUCT.md) 第 2 节“智能体和技能”）：为回答一个要走几步的问题，由模型规划查询：在一次调用里写出整份计划，最多 5 条只读查询（W5 之前 3 条）。计划一次写完，所以步与步之间模型什么都看不到：不看行，不看计数，也不看拒答；之后不再为这份计划调用它。每一条由代码编译、过和问答同一道门、在数据上执行；代码留下每一步的记录：查询原文、用到的定义、结果或拒答，每个数都连着算出它的那条查询。这一次动作里的模型调用合计仍按第 3 条不超过三次。规划员的提示词要改，先在人工标注的样本上比对新旧两版（护栏第 4 节）。第二处放宽是外部只读工具（A3，2026-12-07，见上面“外部工具”一段）：经一个写了外部 MCP 工具、由另一个人确认过的配置提问时，出题员可以在**第一次**回复里要求调用其中的工具，最多 3 次；代码核输入、调用、记日志，把返回的外部文字交回，它再一次写出计划，之后不再要工具。这些工具只能是管理员标为只读的，所以下面“任何写入”一条没有例外：提问不写外部系统，要写外部系统走行为和人工批准。仍然不许的：
   - 调用别的 Agent，或挑选交给哪个 Agent；
   - 第 4 条查询，或者自己循环、重试来多走几步；
   - 任何写入：上传、改定义、提交或批准动作、写回外部系统；
   - 确认任何东西，包括它自己起草的；
   - 用没确认或需再看的定义：问题点名了它，和单步问答一样在调模型之前就拒答；计划里的一步用到它，代码拒绝这一步、记进每一步的记录，不换一个定义去猜；
   - 自己给出数：每一步的数都由代码在数据上算，不采信模型写的数字。
2. 有一个真撞到的卡点，不是"以后可能用得上"。
3. 它所在的那个用户动作，模型调用加起来不超过三次。
4. 在 `AGENTS` 里登记名字，写一张上面这样的卡。

"对话入口"如果只是把顾问的问题交给出题员，不需要新 Agent；要让模型来猜该交给谁，那本身就是一次判断，按这四条单独过。

## 参照过、没有照搬的

调研过 Instructor、DSPy、pydantic-ai、Guardrails AI、BAML 五个开源外壳，以及 DeepSeek 的 DSH。都没有直接引入：它们的卖点是由库来管重试、依赖注入、多轮编排，正是护栏要留在代码里的东西；而且它们的重试都是固定次数，我们的"一个错误都没改好就停"更严。借了三个思路：一个入口统一调用（Instructor、pydantic-ai），每次调用留记录（pydantic-ai 的调用追踪），服务知道自己是不是在跑旧代码（DSH 的热更新想解决的同一个问题，我们只做检测、不自动重启，因为正在跑的建模在进程里，重启就断；作业进度写在 `output/ontology-runs/jobs/`，重启后页面会说清这次中断了，而不是一直转圈）。还没做的一个：改提示词后拿一批标注样本跑回归比对（BAML 的 test、DSPy 的 Evaluate）。

## 外部 agent 怎么接

通过 MCP 工具（见 `docs/MCP.zh.md`）。MCP 工具是入口，不是又一个 Agent：它们调用本机服务的同一套接口，模型调用仍然只走上面这几张卡。

实时技能包（`GET /api/workspace/agent/skill?mode=live`）也不加模型调用：包里只有依据的定义的编号、版本和数据版本，外部智能体每次回答前用 `use_live_skill`（`POST /api/workspace/agent/skill/live`）核对，代码按令牌主人看到的现状逐条比；都没变才给定义的内容，变了就拒绝，说清哪条怎么变了、谁能确认，看不到的只给条数。The live skill pack calls no model either: the check is code, comparing each pinned id, version and data version with the standing as the token's person sees it.

外部 agent 还可以请求一个已确认的行为（A16，2026-12-07）：`request_action`（`POST /api/workspace/agent-requests`）。这不是一次模型调用，也不是新的 Agent，不在 `AGENTS` 里登记；它是一次提交，和人在行为页面上提交走同一道检查，落成待确认队列里的一条待批准记录。人在页面上批准之前什么都不写、不发写回；令牌和令牌的主人都不能批准。令牌的范围（只读的不行）和经过的智能体配置（行为的对象类型要在它的范围里）限制能请求哪些行为；同一个令牌同时等批准的请求有上限（`agent_requests_waiting`，默认 5）。每次调用都记进只追加的请求日志（谁、哪个令牌、哪个配置、什么时候、输入、结果和原因代码、批准人），行为删了也还在；建设者和管理员读全部，令牌只读自己的。

**English.** An outside agent may also request a confirmed action (A16, 2026-12-07): `request_action` (`POST /api/workspace/agent-requests`). It is not a model call and not a new agent, so it is not registered in `AGENTS`: it is a submission, through the same checks as a person's on the action's page, and it lands as a pending record in the review queue. Nothing is written and no write-back is sent until a person approves it at the page; neither the token nor its person may approve it. The token's scope (a read token may not) and the agent profile it asks through (the action's type must be in its scope) limit which actions it may request, and at most `agent_requests_waiting` requests of one token wait at once (5 by default). Every call goes into an append-only log of requests (who, which token, which profile, when, the inputs, the outcome and its reason code, the approver), which outlives the action; builders and admins read all of it, a token only its own.
