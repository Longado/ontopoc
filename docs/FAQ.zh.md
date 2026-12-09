# 本体 FAQ

[English](FAQ.md) · 完整回答，从 [README](../README.zh.md) 搬来。

## 什么是 ontology engineering（本体工程）？

在这里，本体工程是把业务里的对象、识别方式、代码含义、算哪些行（视图）和对象之间的关系，写成可以检查的定义。在 OntoPoc 里，人或模型提出一个定义，代码对照数据检查，再由另一个人确认。

## Ontology 和 knowledge graph（知识图谱）有什么不同？

Ontology 先约定「有哪些对象、怎么识别、对象之间可以有什么关系」；knowledge graph 通常还包含具体的实例及其关系。OntoPoc 侧重前者，用的是复制进它自己工作区的数据。它不是知识图谱平台，也不提供持久的实例库。

## 这和自动生成本体有什么不同？

最近的一些工作让语言模型承担从文本建本体或图谱的大部分工作：AutoOntic（[arXiv 2611.15467](https://arxiv.org/abs/2611.15467)）归纳类型、层级和关系约束，Causals（[arXiv 2611.16267](https://arxiv.org/abs/2611.16267)）是从新闻建的图谱。两篇都写明了没测的部分：AutoOntic 的评测“不直接衡量抽取的精确率”，Causals 的发布版“没有有代表性的语义准确率估计”。OntoPoc 做的是起草之后的一步，主要面向表：每个定义由代码对照数据检查，由一位具名的人确认，数据变了就回到“需再看”。模型也可以起草定义，但在通过检查并被确认之前，问答和智能体都不会用它；在那之前，看板只对建设者和管理员显示依赖它的数，标灰并写明原因，查看者看不到。

## 这和 semantic layer（语义层）是什么关系？

语义层定义指标，但不记录谁确认过，也不管底下的数据变没变。OntoPoc 管的是这一段：每个定义带着确认人和数据版本，数据一动就回到“需再看”，在有人重新确认之前，AI 不会拿它回答。它用自己复制的一份数据。已经用 dbt 的，可以在对象类型页上传 `manifest.json`：OntoPoc 读其中的模型测试（unique、not_null、relationships、accepted_values），提出对象类型和关系，一次最多 50 个，写入前先给出预览；每一个仍要另一位建设者对着数据确认。复合主键、dbt 的 constraints、metrics、语义层和 dbt Cloud 都不读，manifest 之后的改动也不会跟着同步，导入本身不确认任何东西。目前也还不能导出到某个具体的语义层。

## OntoPoc 用 OWL 或 RDF 吗？

内部不用。团队应用用自己的对象模型，也不运行 OWL 推理机：OWL 按开放世界读数据，主键相同的两个对象会被读成同一个，而 OntoPoc 会拒绝重复的主键。登录的人（包括查看者）都可以从 `GET /api/workspace/agent/schema` 把自己能看到的已确认定义下载成两个 Turtle 文件（建设者和管理员在“AI 工具接入”页上也有下载链接）：OWL 写对象类型、主键、属性和关系，SKOS 写代码含义，SHACL 规则写主键、代码和基数的检查，以及 SHACL Core 写得出的已确认值规则（条件规则、月份先后、代码表不在文件里的代码规则只数出来，不写）。视图和派生属性在里面是文字，不是 OWL 公理，也不含任何数据行。OntoPoc 的测试里用 rdflib 和 pyshacl 读它们；ROBOT 和 HermiT 推理机在一个样例上手工跑过一次，不声称下载的文件属于哪个 OWL 语言子集。什么对应什么、哪些放不进去，见 [docs/STANDARDS.zh.md](STANDARDS.zh.md)。早期界面另有一个自己的 Turtle 导出。

## 什么是 ontology MCP？可以怎么用？

这里的 ontology MCP 指智能体通过 MCP 工具读一个团队已确认的本体。设了 `ONTOPOC_TOOLSET=read` 或用只读令牌时，OntoPoc 的 MCP 服务给智能体 11 个读的工具（读定义、提问、列出和读这个令牌开过的团队对话、用 OntoPoc Query 直接算、列出未确认项、读派生属性、看每条定义现在是否已确认、核对实时技能包、列出和调用智能体配置允许的已发布函数），按个人令牌的权限算，供 Claude Code、Claude Desktop、Cursor 等客户端通过本机 stdio 调用。接法见 README 的 [MCP / Claude](../README.zh.md#mcp--claude) 一节，清单见 [docs/MCP.zh.md](MCP.zh.md)。

## OntoPoc 现在适合谁用？

想让 AI 回答自家表格问题、又希望它答不准时宁可拒答的小数据团队（三到八个人，运营、财务、数据）。建设者写定义、互相确认，查看者问问题、看看板。还没有作者以外的用户独立用过；页面只在 macOS 上实际用过。
