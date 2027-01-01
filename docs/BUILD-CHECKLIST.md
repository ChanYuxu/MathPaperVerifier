# MathPaperVerifier 0.13 实现与验收索引

按后续设计决定更新最初的 44 项，保留原编号。原文图是审查依据，Lean 关系按编译结果提取。TeX 为默认权威原稿，指定 PDF 时有单独的版本义务。新颖性默认执行有范围的检索，正式的数学归约仍须证明。旧版数学规范的 43 项编号见 [SPEC-AUDIT](SPEC-AUDIT.md)。两组编号统计不同的对象。

表中链接是实现与检查入口。通过软件回归、历史回放、单项机器检查、整稿独立数学验收是四种不同证据。历史数据只允许用来回答当时发生了什么，以及新程序对该输入会如何调度。实际加速和质量须看同题、同范围、同模型的独立运行。

## 交付与执行

### 控制和证据

| 编号 | 能力 | 程序与审查边界 | 入口 |
|---|---|---|---|
| P0.01 | 保存当前版本基线 | code_manifest、历史策略和 SHA-256 基线 | [实现](../src/mathpaperverifier/project.py) · [回归](../tests/test_frozen_boundaries.py) |
| P0.02 | 三阶段统一控制器 | 运行边界、顺序、并行、外部和按阶段停止 | [实现](../src/mathpaperverifier/pipeline/controller.py) · [回归](../tests/test_pipeline_013.py) |
| P0.03 | 全程实时前端 | 预检、目录、控制和对应版本入口 | [实现](../src/mathpaperverifier/web/server.py) · [回归](../tests/browser/workbench.mjs) |
| P0.04 | 三阶段与七步统计 | 阶段与步骤按区间并集计时，缓存输入不重复计费 | [实现](../src/mathpaperverifier/pipeline/metrics.py) · [回归](../tests/test_pipeline_013.py) |
| P0.05 | 初始主干依赖图 | 先提取 TeX 标签、陈述和远置证明，再让独审查漏 | [实现](../src/mathpaperverifier/pipeline/tex_backbone.py) · [回归](../tests/test_pipeline_013.py) |
| P0.06 | 版本化依赖图 | 工作图、冻结图、前后差异和未决标识 | [实现](../src/mathpaperverifier/pipeline/backbone.py) · [回归](../tests/test_pipeline_013.py) |
| P0.07 | 独立自主形式化 | 连续编写主干、证明及合并，不按 UI 状态重开会话 | [实现](../src/mathpaperverifier/components/continuous.py) · [回归](../tests/test_continuous_author.py) |
| P0.08 | 自动 Lean 证据提取 | 从声明、标记和源位置生成候选，编译器确认实际类型 | [实现](../src/mathpaperverifier/components/author_capture.py) · [回归](../tests/test_author_capture.py) |
| P0.09 | 统一数学对象和证据库 | SQLite 状态、不可变成果、输入版本和会话来源 | [实现](../src/mathpaperverifier/core/store.py) · [回归](../tests/test_engine.py) |
| P0.10 | 数学论证级任务 | 同一段原文按论证分组，分项判断仍需全覆盖 | [实现](../src/mathpaperverifier/components/argument_review.py) · [回归](../tests/test_step2_evidence.py) |
| P0.11 | 具体问题级返工 | 追踪同一异议、答复、争议和独立裁决 | [实现](../src/mathpaperverifier/core/disputes.py) · [回归](../tests/test_dispute_safety.py) |
| P0.12 | 精确增量影响分析 | 逐项核对证据版本，保留有效的同批审查 | [实现](../src/mathpaperverifier/core/review_reuse.py) · [回归](../tests/test_compiled_review_inputs.py) |
| P0.13 | 安全暂停及恢复 | 暂停、恢复、过期尝试隔离及停滞诊断 | [实现](../src/mathpaperverifier/runtime/engine.py) · [回归](../tests/test_registry_handoff.py) |
| P0.14 | 性能统计基线 | 报告实际执行、重派、重叠与缺失用量，回放不推算实测加速 | [实现](../src/mathpaperverifier/runtime/timing.py) · [回归](../tests/test_handoff_accounting.py) |

### 数学组件与复核

| 编号 | 能力 | 程序与审查边界 | 入口 |
|---|---|---|---|
| P1.01 | 外部 Lean 工程导入 | 外部提交单独建档和编译，原始版本、重定位和修订分别记录 | [实现](../src/mathpaperverifier/pipeline/candidate.py) · [回归](../tests/test_pipeline_013.py) |
| P1.02 | Lean 持续编译反馈 | 增量编译、定位最先失败的导入和修复范围 | [实现](../src/mathpaperverifier/components/author_feedback.py) · [回归](../tests/test_author_build.py) |
| P1.03 | 数学库检索 | 按已声明的依赖和授权目录检索，不扫描共享库下的历史任务 | [实现](../src/mathpaperverifier/components/library_scope.py) · [回归](../tests/test_workbench_013.py) |
| P1.04 | 多 Agent 数学协作 | 共享基础接口、证明分工、分支隔离和整合 | [实现](../src/mathpaperverifier/components/core_team.py) · [回归](../tests/test_core_proofs.py) |
| P1.05 | 动态资源分配 | 主作者和编译预留，审查按就绪与容量调度 | [实现](../src/mathpaperverifier/runtime/process_slots.py) · [回归](../tests/test_review_queue.py) |
| P1.06 | 全文清点增量补充 | 程序绑定原文并校验清单，Agent 确认隐含数学对象和实质范围 | [实现](../src/mathpaperverifier/components/source.py) · [回归](../tests/test_inventory_first_delivery.py) |
| P1.07 | 三图关联 | 正式原文图和编译提取的依赖对照，Lean 视图按需生成 | [实现](../src/mathpaperverifier/core/fidelity.py) · [回归](../tests/test_dependency_alignment.py) |
| P1.08 | 主干双重语义审查 | 直接核对与 Lean 盲反译分开，独立比较 | [实现](../src/mathpaperverifier/components/review_packets.py) · [回归](../tests/test_section_execution.py) |
| P1.09 | 推理步骤级证明核验 | 关键局部义务、推理步、依赖差异和原路线判断 | [实现](../src/mathpaperverifier/core/obligations.py) · [回归](../tests/test_evidence_reconciliation.py) |
| P1.10 | 引用逐处核验 | 逐使用位置检查出处、前提及证书绑定 | [实现](../src/mathpaperverifier/components/citation_sources.py) · [回归](../tests/test_pipeline_evidence.py) |
| P1.11 | 新颖性与历史比较 | 有界公开检索与比较，正式归约另查隔离证据 | [实现](../src/mathpaperverifier/components/history.py) · [回归](../tests/test_literature_evidence.py) |
| P1.12 | 错误修复与结案 | 原文、常规补全、小修、实质补证和另证分别结案 | [实现](../src/mathpaperverifier/core/dispositions.py) · [回归](../tests/test_repair_positions.py) |
| P1.13 | 争议裁决与复审 | 异议位置、目标和处理结果精确绑定 | [实现](../src/mathpaperverifier/components/graph_adjudication.py) · [回归](../tests/test_graph_adjudication.py) |
| P1.14 | 全项目机器检查 | 全工程、隔离重建、占位符、公理、内核重放和覆盖 | [实现](../src/mathpaperverifier/components/lean.py) · [回归](../tests/test_section_execution.py) |
| P1.15 | 最终独审及程序验收 | 独立角色和程序验收，合成结果不得签发数学通过 | [实现](../src/mathpaperverifier/core/policy.py) · [回归](../tests/test_engine.py) |

### 工作台、发布与实验

| 编号 | 能力 | 程序与审查边界 | 入口 |
|---|---|---|---|
| P2.01 | 实时工作台完善 | 创建、查找、查看、暂停、继续、复核、下载 | [实现](../src/mathpaperverifier/assets/workbench.js) · [回归](../tests/browser/workbench.mjs) |
| P2.02 | 多种依赖图 | 主结论、简图、全图、编译依赖、差异与改动视图 | [实现](../src/mathpaperverifier/assets/reader.js) · [回归](../tests/browser/check.mjs) |
| P2.03 | PDF 与 Lean 双向定位 | 实时按页加载和版本校验，离线嵌入，连续阅读和双向定位 | [实现](../src/mathpaperverifier/web/media.py) · [回归](../tests/browser/workbench.mjs) |
| P2.04 | Lean 工程目录 | 陈述和证明按实际编译位置定位，按小节、目录和导入查看 | [实现](../src/mathpaperverifier/pipeline/navigation.py) · [回归](../tests/test_pipeline_013.py) |
| P2.05 | 证明忠实性页面 | 原证明、路线和修复按步骤展示 | [实现](../src/mathpaperverifier/core/fidelity.py) · [回归](../tests/test_dependency_reader.py) |
| P2.06 | 引用和新颖性页面 | 逐处引用、新颖性、证据限制和历史回执 | [实现](../src/mathpaperverifier/readmodel.py) · [回归](../tests/test_literature_evidence.py) |
| P2.07 | 审查与返工记录 | 审查、退回和重复工作可追踪 | [实现](../src/mathpaperverifier/runtime/timing.py) · [回归](../tests/test_review_history.py) |
| P2.08 | 性能与资源面板 | 操作系统资源、尝试墙钟、模型用量和编译记录 | [实现](../src/mathpaperverifier/monitoring.py) · [回归](../tests/test_handoff_accounting.py) |
| P2.09 | 人工反馈与重新核验 | 问答与正式异议分离，原版本保持只读，异议需新独审 | [实现](../src/mathpaperverifier/web/workspace.py) · [回归](../tests/test_workbench_013.py) |
| P2.10 | 离线 HTML | 单文件离线报告和实际浏览器检查 | [实现](../src/mathpaperverifier/components/delivery.py) · [回归](../tests/browser/check.mjs) |
| P2.11 | 源码 ZIP | 候选与正式 ZIP 分离，复现与清单绑定 | [实现](../src/mathpaperverifier/pipeline/bundles.py) · [回归](../tests/test_section_execution.py) |
| P2.12 | 旧记录兼容 | 旧版任务只读，不能通过新工作台改写验收 | [实现](../src/mathpaperverifier/web/workspace.py) · [回归](../tests/test_workbench_013.py) |
| P2.13 | 规范与 Skill 同步 | 规范和 Skill 一并冻结，保留 43 条旧核验要求 | [实现](../src/mathpaperverifier/project.py) · [回归](../tests/test_frozen_boundaries.py) |
| P2.14 | 浏览器与程序回归 | 真实 Chrome 离线打开、导航和下载，未执行不能当作通过 | [实现](../src/mathpaperverifier/assets/report_check.mjs) · [回归](../tests/test_browser_runtime.py) |
| P2.15 | 论文贡献对照 | 同一稿件内区分覆盖、独立判断、证据定位和运行效率 | [实现](../src/mathpaperverifier/pipeline/checkpoints.py) · [回归](../tests/test_pipeline_013.py) |

## 组件协作

| 编号 | 要求 | 确定的边界 | 追溯 |
|---|---|---|---|
| J01 | 整体软件架构 | 单一 Python 项目，内部模块化，暂不采用微服务 | P0.02 P2.01 |
| J02 | 三阶段与七步骤 | 三阶段定义运行及交付边界，七步骤定义核验规范 | P0.02 P0.04 |
| J03 | 阶段独立性 | 三阶段各有明确输入输出，支持单独、顺序及并行运行 | P0.02 P1.01 P2.10 |
| J04 | 核心程序 | 只控制任务、状态、资源、证据和验收，不固定数学方法 | P0.07 P1.15 |
| J05 | 组件替换 | 根据组件能力调用，减少具体实现名称判断 | P0.02 P0.12 |
| J06 | Agent 数量 | 逻辑角色与实际会话分离，默认精简，按需动态扩展 | P1.04 P1.05 |
| J07 | 原文清点 | 程序提取，主作者确认，独立审查重点检查遗漏与数学关系 | P0.05 P1.06 |
| J08 | 证据生成 | 优先从已有数学工作自动提取，避免重复生产证明 | P0.08 |
| J09 | 统一数据层 | SQLite、不可变证据文件及稳定 ID，减少跨组件数据复制 | P0.09 |
| J10 | 统一数学工具 | 所有组件共享 Lean 服务、编译调度及检索基础设施 | P1.02 P1.03 |
| J11 | 独立审查与终审 | 保留全部验收义务，允许批量判断及已有独立证据复用 | P1.08 P1.15 |
| J12 | 实时界面 | 从任务开始提供，读取统一证据，和执行过程解耦 | P0.03 P2.01 |
| J13 | 缓存与增量 | 根据实际证据版本和影响范围失效，避免整篇重新处理 | P0.12 P1.13 |
| J14 | 当前代码问题 | A01–A12 全部加入后续代码建设及验收清单 | A01–A12 |

## 实时界面

| 编号 | 要求 | 确定的边界 | 追溯 |
|---|---|---|---|
| W01 | Web 使用方式 | 独立本地 Web 工作台，与 Codex、Python CLI 共享核心程序 | P2.01 |
| W02 | 前端风格 | 保留现有视觉风格，紧凑布局，增加任务管理首页 | P2.01 |
| W03 | 启动任务 | 上传论文即可默认完整运行，其他参数放入高级设置 | P0.02 P2.01 |
| W04 | 实时展示 | 从接稿开始持续展示，逐步补充三阶段成果和证据 | P0.03 P0.06 |
| W05 | 运行监控 | 保留三阶段、七步、时间、Token、Agent 及资源监控 | P0.04 P2.08 |
| W06 | 状态设计 | 运行状态、数学核验状态、交付状态分别显示 | P1.15 P2.01 |
| W07 | 阅读界面 | TeX 渲染优先，支持连续 PDF、完整 Lean 源码和双向定位 | P2.03 P2.04 |
| W08 | AI 交互 | 支持针对任意数学对象提问，按需加载上下文，单独统计消耗 | P2.09 |
| W09 | 持续审查 | 用户可以正式要求局部复核及修复，保留历史核验结果 | P2.09 P1.12 |
| W10 | 实时技术 | 事件驱动、增量加载、断线恢复，保留现有前端代码 | P2.03 P2.14 |
| W11 | 最终交付 | 离线 HTML、Lean 源码 ZIP、完整核验包，支持阶段快照 | P2.10 P2.11 |
| W12 | 自动验收 | 浏览器回归、源码隔离重建、版本一致性及交付完整性检查 | P2.14 P1.14 |

## 架构检查发现的问题

| 编号 | 原问题 | 处理 | 追溯 |
|---|---|---|---|
| A01 | 新模式追加任务缺少 `capability` | 计划和动态任务都绑定组件所需能力，创建前拒绝缺项。 | P0.02 |
| A02 | 三阶段通过旧工作流过滤实现 | 阶段边界独立于七步编号，可导入候选或从已核验检查点交付。 | P0.02 P1.01 |
| A03 | 第一阶段检查点主要根据任务完成判断 | 区分部分候选、已建目录和已覆盖初始主干，均不授予数学通过。 | P0.08 P1.01 |
| A04 | 默认 `execution` 仍为 `legacy` | 符合空白整稿条件时默认并行，局部或修订路径继续兼容。 | P0.02 |
| A05 | 终审无条件要求 PDF 存在 | 只有指定版次或 PDF 输入要求逐页独审。 | P0.05 P2.03 |
| A06 | 引用获取后再启动部分历史研究 | 研究模式按机器清点就绪派发，无需等待引用分支。 | P1.10 P1.11 |
| A07 | 归约和严格推广默认需要历史 Lean 比较回执 | 区分检索支持的可能关系和具有隔离 Lean 证明的正式比较。 | P1.11 |
| A08 | 部分增量复核通过 `codex.exec` 判断 | 复用、分片、提前检索与重建依赖实现声明的能力。 | P0.12 |
| A09 | 部分核心逻辑直接引用具体组件 | 核心保留证据合同和签发权。组件从注册表选择，运行时按能力启用优化。 | P0.02 J05 |
| A10 | 证明路线的枚举值使用不统一 | 统一常规补全的审查词表，修复类型单独记录。 | P1.09 P1.12 |
| A11 | Web 服务主要绑定单个运行任务 | 统一任务管理，旧任务只读，正式复核另建版本。 | P2.01 |
| A12 | 浏览器检查不可用时允许返回未执行结果 | 缺少浏览器观测不能形成正式导出，检查本身绑定最终 HTML。 | P2.14 |

## 可复核的论文贡献

| 研究问题 | 原始证据 | 统计口径 |
|---|---|---|
| 规范能否区分原文正确与另证成功 | 原文判断、实际 Lean 主干、推理步、修复前后和路线判断 | 对每一项独立标注，分别统计原文和修订的判断，不把替代证明当作原证成功 |
| 程序是否强制同一标准 | 实际覆盖、公理与重放、异议状态、错误回执拒收、独审来源 | 插入缺失、越界、过期和与目标不符的证据，按义务计漏收和错拒 |
| 读者能否查证 | 离线浏览器导航记录、可复现场景和定位任务 | 浏览器成功率与真实读者完成时间分别报告 |
| 连续作者和并行复核能否节省工作 | 角色、进程、时间区间、缓存、重审和 Token | 分阶段报告实际时间、重叠、重复成本和缺测比例。未完成任务不能视为完成更快 |

自动化测试仅能表明程序在给定输入上按规则工作。尚未测量的人类查证效率、跨领域效果和真实论文速度保持未测。

## 场景验收 G01–G15

以下场景横跨已有的 44 项。每项给出可程序核对的证据，以及仍需独立判断的边界。编号用于追溯，不能作为论文通过标记。

| 编号 | 场景 | 证据与操作 | 对应实现 |
|---|---|---|---|
| G01 | 数学项跨版本身份 | 登记 ID、版本、原编号、标签、Lean 名称和内容摘要。改名与拆并只给出匹配线索，交给独审。 | [版本比较](../src/mathpaperverifier/pipeline/migration.py) · P0.12 |
| G02 | 依赖与实质推理分别核对 | 源图、逐步前提、Lean 路径和复核判断分别保存，保留差异。 | P1.07 P1.09 |
| G03 | 独立的源码重组 | 先列出陈述和证明各自的位置，再按指定模块生成新源码包、隔离构建及重放。跨节拆分或方法改变进入正式核验。 | [重组入口](../src/mathpaperverifier/pipeline/reorganization.py) · [回归](../tests/test_migration_layout_013.py) |
| G04 | 旧工程与证据迁移 | inspect-legacy 检查旧格式，compare-bindings 核对环境，compare-evidence 分离声明、证明、位置和待复核项。原始结论不直接迁移。 | P2.12 P1.01 |
| G05 | 分维度结案 | 定理、原文论证、引用、优先权和交付分开显示，缺证据保留未决。 | P1.12 P1.15 P2.06 |
| G06 | 逐处引用及 Lean 依赖 | 逐处区分背景和证明前提，检查实际依赖。程序可重附无关原件，版本与适用性仍需独审。 | P1.09 P1.10 |
| G07 | 新材料与补审 | 已停止任务的补件生成新请求和清单，原版只读，按证据版本重开。 | P2.09 P0.12 |
| G08 | 进程与数学状态 | 观测服务、控制器、工作进程及交付分别判断，无活动信号时停止推进计时。 | P0.03 P2.08 |
| G09 | 多个必须子目标 | 清点现有子句、用途和义务，足额覆盖并检查声明与证书。独审判断是否漏项。 | P0.10 P1.09 P1.14 |
| G10 | 原工具和修复分别评价 | 外接候选冻结原貌。补全与修复另存，不能把补做的数学工作归给原工具。 | P1.01 P1.12 |
| G11 | 阅读、决策、交接成本 | 新返工优先，旧记录按需打开，精确模板允许小范围改动，按实测区分字节、用量和返工。 | [作者交接](../src/mathpaperverifier/components/author_returns.py) · P0.11 P0.14 |
| G12 | 重复争议与退出 | 同一争议升级独立裁决，未决则保留影响并允许无关任务结束。 | P1.13 P2.07 |
| G13 | 关键路径和有效并行 | 显示最长有证据依赖链、作者与审查重叠、作者间重叠和已提交的合并任务。任务重叠包括等待，不能直接折算为实际加速。 | [计量](../scripts/measure_pipeline.py) · [阅读页](../scripts/render_profile.py) |
| G14 | 运行中撤销 | 以已核定的输入版本为准，撤回受影响资格，过期结果不能覆盖当前结果。 | P0.06 P0.12 |
| G15 | 环境迁移 | 比较运行绑定，检查源码及工具链，必要时用隔离构建和新审查重建证据。第三方工程须显式信任构建脚本。 | P0.13 P1.14 P2.11 |

