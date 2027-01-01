# 四个 Skills 的调研与优化

调研日期：2026-10-20。阅读对象是维护者仓库、原始论文和官方文档；这里只移植研究方法、
证据规则和工作组织方式，没有新增模型后端、复制第三方工程或复现其性能指标。
外部仓库的当前主分支会变化；有固定 commit 的比较记录保留在各 skill 的参考文件中。

## Collector：检索、回看原文、纠正证据

| 原始项目/来源 | 采用方法 | 在本项目的边界 |
| --- | --- | --- |
| [OpenScholar](https://github.com/AkariAsai/OpenScholar)、[原始论文](https://arxiv.org/html/2411.14199v1#S2) | 多次检索、证据评价和缺证据后补检 | 检索成功不代表读过原文，更不能证明问题仍然开放 |
| [PaperQA2](https://github.com/Future-House/paper-qa#paperqa2-algorithm)、[论文](https://arxiv.org/html/2409.13740) | 分开处理检索、证据选择与回答，保留可追溯原文位置 | 文献摘要和模型答案不进入已核实问题库 |
| [STORM / Co-STORM](https://github.com/stanford-oval/storm#how-storm--co-storm-works) | 从不同研究视角构造检索问题和覆盖提纲 | 覆盖矩阵需要实际搜索及阅读记录，不以 Agent 数量代替覆盖 |
| [Crossref API](https://www.crossref.org/documentation/retrieve-metadata/rest-api/tips-for-using-the-crossref-rest-api/)、[OpenAlex paging](https://help.openalex.org/api/paging/) | 精确版本/日期、游标、分页和失败恢复 | 元数据用于发现和去重；数学归属及解决状态仍需两端原文比较 |

新增主题/术语/年代/引用链覆盖矩阵、逐篇明确问题清单、缺证据后的定向补检、原问题与
后续解决文献的假设和结论并排比较。一般问题不能被特例“解决”；未知状态保留在待核区，
不编码成 `open`。完整范围任务继续补齐已知缺口，失败查询不推进水位。
见 [Collector playbook](../.agents/skills/pmr-collector/references/research-playbook.md)。

## Prover：路线竞争、局部引理与反例

| 原始项目/来源 | 采用方法 | 在本项目的边界 |
| --- | --- | --- |
| [Rethlas](https://github.com/frenzymath/Rethlas) | 递归拆分证明、原语境中的辅助引理、反例挑战 | 自然语言候选仍需独立挑战；原项目运行轮数不成为本任务隐含上限 |
| [Pharos](https://github.com/frenzymath/Pharos) | 比较路线的真实增量、瓶颈、失败证据和下一决定性检查 | 提交次数、文本改写或统计分数不能证明数学进展 |
| [DeepSeek-Prover-V2 原始论文 §2.1](https://arxiv.org/html/2504.21801v1#S2.SS1) | 把高层论证分解为带前提的局部子问题 | 不引入其模型或训练系统，不把未证明引理当作已完成依赖 |
| [LeanDojo 论文](https://arxiv.org/pdf/2306.15626v2)、[ReProver](https://github.com/lean-dojo/ReProver) | 按目标的局部语境检索可用引理和准确依赖 | Prover 不授予 Lean 形式化通过结论 |

新增路线表、关键障碍、引理依赖图、精确反例见证、最近原始结果的范围/新颖性比较。
独立路线研究与最终挑战分工；不因检查点窗口结束就缩减整篇或完整目标。用户明确限制仍生效。
见 [原始来源比较](../.agents/skills/pmr-prover/references/primary-source-comparison.md)。

## Verifier：完整源文、类型契约与真实内核证据

| 原始项目/来源 | 采用方法 | 在本项目的边界 |
| --- | --- | --- |
| [LeanBlueprint](https://github.com/PatrickMassot/leanblueprint)、[PFR](https://github.com/teorth/pfr) | 源文逐条索引、依赖图、自然语言和 Lean 声明的双向对应 | 图中的完成标记不能替代实际构建和源文审查 |
| [LeanFlow 的形式化流程](https://github.com/epfl-lara/LeanFlow/blob/main/leanflow_specs/workflows/formalize.md) | 固定陈述、模型和限定条件，组织实现与独立反馈 | 不采用以 `by sorry` 骨架结束的阶段作为本任务交付 |
| [Lean 官方验证文档](https://lean-lang.org/doc/reference/latest/ValidatingProofs/)、[lean4checker](https://github.com/leanprover/lean4checker) | 记录真实公理输出、依赖和 fresh 环境重放 | 内置 `leanchecker` 自 4.28 提供；仍是 Lean 内核，不声称独立实现 |
| [Comparator](https://github.com/leanprover/comparator)、[Lean4Lean](https://github.com/digama0/lean4lean) | 兼容时比较实际声明并增加检查 | Comparator 从 4.35 合入核心，不升级固定工具链来获取；Lean4Lean 共享实现谱系，不能消除全部共同错误风险 |
| [Lean LSP MCP](https://github.com/oOo0oOo/lean-lsp-mcp) | 已有工具可用于目标、诊断和引理搜索 | 可选能力，不增加运行依赖或自动安装连接器 |

作者提供的[原始中文提示词](../.agents/skills/pmr-verifier/references/full-paper-prompt.zh-CN.md)已逐字保存，
并融入固定工作契约：完整清单、复用基础设施、并行模块、独立数学与源文/形式化审查、持续
解决障碍、最终完整构建/公理依赖审计/内核重放，以及可复现 Lean 工程、逐条索引和 HTML。

代码层面同时区分 `strict_formalization_complete` 与原文证明正确性：证明路线改变不能
抹掉原文中的重大缺口；错误原结论保留原 ID，反驳与修改后结论分别记录。背景、开放问题、
发表过但未证明的公理均不能作为已验证前提。新运行采用严格策略；旧运行不追认升级。
测试数据始终标记 synthetic，不能产生数学完成结论。

生成的离线 HTML 包含完整源文覆盖、实际证明/背景依赖、声明映射、复用来源、错误与修正、
分别显示的检查状态及剩余义务。机器标志由实际记录检查得出，不能来自报告自己的 `proved` 标签。
词法占位符扫描也不能替代实际 Lean 声明/公理审计。
见 [Verifier playbook](../.agents/skills/pmr-verifier/references/research-playbook.md) 与
[整篇流程](../.agents/skills/pmr-verifier/references/whole-paper-workflow.md)。

## Writer：文章贡献、当前证明与有理由的审查

| 原始项目/来源 | 采用方法 | 在本项目的边界 |
| --- | --- | --- |
| [STORM / Co-STORM](https://github.com/stanford-oval/storm)、[PaperQA2](https://github.com/Future-House/paper-qa) | 先建立问题/来源/证据提纲，再组织连贯文章 | 检索提纲不代替数学文章的完整贡献与证明 |
| [AI Scientist 写作实现](https://github.com/SakanaAI/AI-Scientist/blob/main/ai_scientist/perform_writeup.py)、[AI Scientist-v2](https://github.com/SakanaAI/AI-Scientist-v2)、[原始论文](https://arxiv.org/abs/2504.08066) | 循环检查正文、来源、排版和最终交付 | 不移植实验型论文标准、自动评分或机器投稿批准 |
| [Agent Laboratory](https://github.com/SamuelSchmidgall/AgentLaboratory) | 研究、证据、写作与审查角色分离，保留真实反馈 | 多 Agent 一致不等于数学正确；对意见逐条给出证据和裁决理由 |

新增当前版本的结论/证明/来源清单、最近工作的逐条贡献比较、独立数学/来源贡献/编辑交付
审查，以及接受、部分接受、拒绝、延期的有理由裁决。保留作者修改、结构、公式和受限编辑
范围；局部语言润色不扩成全文改写。W01–W40 原目录及归属不变，条件要求按当前任务适用。
整篇交付检查实际 clean/marked 源码及 PDF，作者批准继续单独记录。
见 [Writer playbook](../.agents/skills/pmr-writer/references/research-playbook.md) 与
[证据及审查规则](../.agents/skills/pmr-writer/references/evidence-review.md)。

## 验证范围

本次验证针对技能格式、原生发现、启动入口、记录/验收程序、报告生成，以及独立的情景推演。
已运行一个真实 Lean 恒等式编译和 fresh 内核重放作为工具检查；没有执行整篇真实论文研究，
没有把这些软件测试当作四个研究工作流的数学验收。实际结果见 [VALIDATION.md](VALIDATION.md)。
