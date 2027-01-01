# Verifier specification audit — program-driven edition

This audit retains all 43 original requirement IDs. “Implemented” means the new
program has an explicit gate/record/review obligation and report surface; it does
not mean natural-language mathematics is decidable by code. Each row separates
program evidence from Agent judgment. Regression references are software fixtures,
real Lean boundary checks or browser checks; none is a real-paper acceptance claim.

## Findings and remaining conditions

The migration also retains reader questions/append-only notes as non-verdict sidecars.
Fixed controller guards validate delivery artifacts even for a replacement renderer.
Definition/statement corrections retain program-generated before/after actual Lean
evidence and final independent classification. Documentary or novelty findings do
not bypass proof-route review or certify that an original proof is invalid.

The migration exposed and fixed missing repair/closure distinctions, native version
inheritance, node-level merges, document byte-change detection, exact conditional
targets, local-context circularity guards, missing-material readiness, pre-delivery
report review, in-progress reading and portable local dependency handling.

The three previously missing functional groups are now native components. The
original checkout is read-only and its 141-file snapshot remains hash-bound.

The following remain operating/review conditions, not hidden positive outcomes:

- Exact PDF/primary-source availability; unresolved material or external conditions
  remain open. Input freezing fails before launch on a missing required local file.
- Compatible installed runtime/toolchain, obtainable pinned dependencies and trusted
  component implementations. Computed/nonliteral Lake dependencies or modified local
  Mathlib require an adapter; they must not receive a reproduction success receipt.
- Semantic completeness, mathematical equivalence, original proof validity, essential
  method changes and literature coverage remain independent Agent judgments. Session
  separation and Lean environment isolation are mechanical; cognitive independence
  and global novelty are not established by a hash or test suite.
- Human review remains pending. No paid-model manuscript was launched during migration.
- Targeted tests cover actual concurrent branches, conflict rebase, selective inherited
  review, exact repairs/refutations/conditional targets, historical source isolation,
  ZIP relocation/rebuild and live/offline interaction. Full real-paper exercises for
  mixed compound constructions, nontrivial citation transitions and original open
  problem part coverage still need a separately authorized mathematical run.
- Proof dispatch currently waits for the integrated interface set. Cross-stage
  streaming is an optional optimization, not an acceptance requirement.

Run `./mpv spec-audit` to check that no normative ID or implementation reference is
missing. This is a coverage check, not a proof that a feature is correct.

The execution model also supports a user-written request launched directly with
Python. `StandaloneLaunchers` checks script/wrapper/module equivalence outside
the repository, CLI path normalization and a readable observer before foreground
intake completes. The full smoke run clears caller thread identifiers and launches
the Python script from another directory, then completes real Lean checks and
delivery through explicitly synthetic CLI workers.

## Requirement-by-requirement evidence

### 1.1 任务范围

- Evidence: 冻结的目标、局部节点、必要前置及路线要求
- Program: 校验范围和必审目标，局部原证明须绑定实际 Lean 证据
- Agent: 确认是陈述、指定原证、整篇还是改稿复核。补齐实际上下文
- Reader: 任务范围、必审原证、可复用前置和缺项
- Implementation: [project.py](../src/mathpaperverifier/project.py), [source.py](../src/mathpaperverifier/components/source.py), [policy.py](../src/mathpaperverifier/core/policy.py).
- Exercised scope: `EngineTests.test_program_starts_and_dispatches_subprocess_agents_without_outer_agent_commands`.

### 1.2 材料与版本

- Evidence: TeX 主文件和相关输入、所用 PDF 或页图、清单与哈希
- Program: 检查交接和冻结文件，按页渲染指定 PDF
- Agent: 核对 TeX 与 PDF 的数学内容、宏、公式、图和附录
- Reader: 版本摘要、已核页数、页图、审查结果
- Implementation: [source.py](../src/mathpaperverifier/components/source.py), [policy.py](../src/mathpaperverifier/core/policy.py).
- Exercised scope: `EngineTests.test_intake_renders_each_real_pdf_page_and_binds_extracted_text`.

### 1.3 缺件及影响

- Evidence: 缺件或歧义的定位、用途、直接受影响目标
- Program: 按陈述和证明边计算阻塞与下游路径
- Agent: 判断材料的数学用途与直接前置关系
- Reader: 缺件、分维度路径和范围外的条目
- Implementation: [readiness.py](../src/mathpaperverifier/core/readiness.py), [workflow.py](../src/mathpaperverifier/workflow.py), [engine.py](../src/mathpaperverifier/runtime/engine.py).
- Exercised scope: `BundleContracts.test_missing_material_blocks_only_selected_dependency_paths`.

### 1.4 接手和交接

- Evidence: 原问题或终稿、交接文件、已有 Lean 和审查版本
- Program: 校验交接包、选入的文件及对应输入哈希。保存版本关联
- Agent: 核对候选是否适用于原问题，旧证据是否适用于新稿
- Reader: 交接来源、当前版本、反馈对象和可用历史证据
- Implementation: [handoff.py](../src/mathpaperverifier/core/handoff.py), [project.py](../src/mathpaperverifier/project.py), [revision.py](../src/mathpaperverifier/components/revision.py), [delivery.py](../src/mathpaperverifier/components/delivery.py).
- Exercised scope: `BundleContracts.test_handoff_validates_exact_bytes_and_unlisted_files`.

### 2.1 数学项漏登

- Evidence: 原文清单、正文定义、未编号数学项、用途和独立审查
- Program: 核对清单、节点和证据是否相互匹配，检查已登记覆盖
- Agent: 阅读全文，发现漏项，区分证明义务和背景
- Reader: 全文覆盖、正文定义及具体缺项。覆盖率列明范围
- Implementation: [manuscript.py](../src/mathpaperverifier/core/manuscript.py), [policy.py](../src/mathpaperverifier/core/policy.py), [source.py](../src/mathpaperverifier/components/source.py).
- Exercised scope: `EngineTests.test_review_rework_is_program_routed_and_preserves_independent_census`.

### 2.2 一个编号多个主张

- Evidence: 经独立清点的子项、原文位置、各自的 Lean 目标
- Program: 冻结子项清单，校验各目标证书并计算已证、反驳和待核的分母
- Agent: 列出双向陈述、存在、唯一、构造等实质成分
- Reader: 总数及逐子项的原文、Lean 和审查结果
- Implementation: [obligations.py](../src/mathpaperverifier/core/obligations.py), [policy.py](../src/mathpaperverifier/core/policy.py), [lean.py](../src/mathpaperverifier/components/lean.py).
- Exercised scope: `MigrationContracts.test_compound_claim_cannot_omit_second_local_goal`.

### 2.3 编号和身份

- Evidence: 稳定 ID、打印编号、TeX 标签、冻结摘录
- Program: 核对 ID、补充编号、摘录及历史编号占用
- Agent: 确认实际条目及跨版本对应
- Reader: 打印编号、TeX 标签和定位歧义
- Implementation: [policy.py](../src/mathpaperverifier/core/policy.py), [source.py](../src/mathpaperverifier/core/source.py), [revision.py](../src/mathpaperverifier/components/revision.py).
- Exercised scope: `MigrationContracts.test_ambiguous_quote_needs_offsets_and_hashes_actual_utf8_bytes`.

### 2.4 依赖角色

- Evidence: 节点及陈述、证明、背景关系，必要时附具体引用处
- Program: 校验依赖角色、目标、环路和已登记的使用处
- Agent: 确定隐式前提和真实数学作用
- Reader: 不同作用的依赖路径和证据
- Implementation: [source.py](../src/mathpaperverifier/core/source.py), [policy.py](../src/mathpaperverifier/core/policy.py), [lean.py](../src/mathpaperverifier/components/lean.py).
- Exercised scope: `EngineTests.test_inventory_rejects_cycles_and_mismatched_source`.

### 2.5 图冻结与补登记

- Evidence: 新旧图、原文片段、独立审查和触发项
- Program: 冻结图版本，从新旧图计算受影响节点
- Agent: 补登概念或边，独立复核变化范围
- Reader: 图版本、变化和待审路径
- Implementation: [store.py](../src/mathpaperverifier/core/store.py), [revision.py](../src/mathpaperverifier/core/revision.py), [nodes.py](../src/mathpaperverifier/components/nodes.py).
- Exercised scope: `MigrationContracts.test_removed_dependency_still_selects_the_old_dependant`.

### 3.1 假设和结论保真

- Evidence: 冻结条款、实际 Lean 类型或命题定义、对照与反译
- Program: 核对条款、已审 Lean 声明和实际摘录，验收结构化差异
- Agent: 判断对象、量词、假设、模型和结论的含义
- Reader: 逐条原文、Lean 和强弱或等价判断
- Implementation: [lean.py](../src/mathpaperverifier/components/lean.py), [bindings.py](../src/mathpaperverifier/core/bindings.py), [policy.py](../src/mathpaperverifier/core/policy.py).
- Exercised scope: `EngineTests.test_proof_binding_detects_changed_helpers_but_ignores_unused_additions`.

### 3.2 模型与定义保真

- Evidence: 定义体、所用结构和可验证的模型桥接
- Program: 校验实际定义、绑定类型、桥接证书与复核
- Agent: 判断桥接保留哪些结构、在何范围能转换
- Reader: 原文模型、Lean 表示、桥接及覆盖范围
- Implementation: [manuscript.py](../src/mathpaperverifier/core/manuscript.py), [policy.py](../src/mathpaperverifier/core/policy.py), [lean.py](../src/mathpaperverifier/components/lean.py).
- Exercised scope: `MigrationContracts.test_identified_nonvacuity_risk_requires_the_right_check`.

### 3.3 构造和见证

- Evidence: 指定构造、对象或算法及实质性质
- Program: 核对当前所映射的定义与类型及登记的构造证书
- Agent: 判断是否验证了指定见证、唯一性及规定的性质
- Reader: 构造证据及遗漏的子项
- Implementation: [manuscript.py](../src/mathpaperverifier/core/manuscript.py), [lean.py](../src/mathpaperverifier/components/lean.py), [policy.py](../src/mathpaperverifier/core/policy.py).
- Exercised scope: `ActualClosure.test_construction_requires_actual_witness_not_only_existential_statement`.

### 3.4 条件使主张变空或预设结论

- Evidence: 原文代表性实例或边界，实际 Lean 中的实例化证据
- Program: 对已登记的范围或边界风险强制检查实例证书
- Agent: 判断哪些原文允许的对象可能被排除、哪些条件预设待证性质
- Reader: 失配条件及见证，或待核范围
- Implementation: [obligations.py](../src/mathpaperverifier/core/obligations.py), [policy.py](../src/mathpaperverifier/core/policy.py), [lean.py](../src/mathpaperverifier/components/lean.py).
- Exercised scope: `MigrationContracts.test_identified_nonvacuity_risk_requires_the_right_check`.

### 3.5 独立反译与直接核对

- Evidence: Lean 专用反译材料、自然语言反译及独立复核
- Program: 核对不同会话、实际声明和两项复核结果
- Agent: 反译实际代码，独立对照原文与代码、原文与反译
- Reader: 原文、Lean、反译和分开的判断依据
- Implementation: [codex.py](../src/mathpaperverifier/components/codex.py), [policy.py](../src/mathpaperverifier/core/policy.py), [lean.py](../src/mathpaperverifier/components/lean.py).
- Exercised scope: `FullExecutionTests.test_seven_stages_use_real_lean_and_synthetic_reviews_never_accept`.

### 3.6 主干交接及冻结

- Evidence: 通过的接口、当前工程、审计环境和证明实际类型
- Program: 接手和完成分别核对主干，完成时用 Lean 检查目标
- Agent: 识别需要重审的定义、构造或范围改变
- Reader: 主干状态、证明状态与回到 Step 3 的原因
- Implementation: [lean.py](../src/mathpaperverifier/components/lean.py), [bindings.py](../src/mathpaperverifier/core/bindings.py), [nodes.py](../src/mathpaperverifier/components/nodes.py).
- Exercised scope: `NodeVersionExecution.test_parallel_merge_conflict_rebase_and_selective_version_inheritance`.

### 4.1 原文实质步骤

- Evidence: 冻结的原文步骤、前置结果、Lean 对应片段和实际证明
- Program: 核对步骤、范围、引用和片段的绑定及完整性
- Agent: 确认步骤所用前提、推理内容与遗漏情形
- Reader: 原文步骤及对应的 Lean 片段和独立意见
- Implementation: [manuscript.py](../src/mathpaperverifier/core/manuscript.py), [policy.py](../src/mathpaperverifier/core/policy.py), [lean.py](../src/mathpaperverifier/components/lean.py).
- Exercised scope: `FullExecutionTests.test_seven_stages_use_real_lean_and_synthetic_reviews_never_accept`.

### 4.2 定位依赖的实际作用

- Evidence: 步骤映射、实际证明体和可追踪的辅助声明。争议步可有单独的局部目标
- Program: 对照局部路径，区分类型引用，核对局部证明或反驳的类型和所声明的依赖
- Agent: 核对依赖在哪一步起何作用，局部前提是否当时已经建立
- Reader: 依赖路径、目标证据、条件和复核
- Implementation: [obligations.py](../src/mathpaperverifier/core/obligations.py), [lean.py](../src/mathpaperverifier/components/lean.py), [readiness.py](../src/mathpaperverifier/core/readiness.py).
- Exercised scope: `MigrationContracts.test_missing_source_premise_is_rejected_before_lean`.

### 4.3 原证判断与另证

- Evidence: 当前原证、Lean 证明、关键推理差异及两项独立结论
- Program: 分别校验原证和路线审查，按接稿路线要求生成状态
- Agent: 独立判定原证正确性和是否更换实质方法
- Reader: 同一陈述的 Lean 结果、原证判断和路线
- Implementation: [dispositions.py](../src/mathpaperverifier/core/dispositions.py), [policy.py](../src/mathpaperverifier/core/policy.py).
- Exercised scope: `MigrationContracts.test_alternate_proof_does_not_automatically_refute_original`.

### 4.4 精确反驳

- Evidence: 原命题或局部目标、满足相应前提的反例或准确否定、回执
- Program: 核对冻结目标与否定类型、实际检查和独立审查，追踪影响
- Agent: 确认见证符合原条件并判断反驳范围
- Reader: 反驳哪一步或哪条命题，证据和下游影响
- Implementation: [dispositions.py](../src/mathpaperverifier/core/dispositions.py), [lean.py](../src/mathpaperverifier/components/lean.py).
- Exercised scope: `ActualClosure.test_exact_original_repair_local_negation_and_wrong_goal`.

### 4.5 并行和合并

- Evidence: 分支基线、冻结主干、文件范围、实际回执和分支复核
- Program: 检查任务领取、基线、独立审查和合并前后范围
- Agent: 选择并行与复用策略，整合同一数学目标
- Reader: 分支进度、缺失前置、合并检查和相关意见
- Implementation: [workflow.py](../src/mathpaperverifier/workflow.py), [merge.py](../src/mathpaperverifier/core/merge.py), [nodes.py](../src/mathpaperverifier/components/nodes.py), [engine.py](../src/mathpaperverifier/runtime/engine.py).
- Exercised scope: `NodeVersionExecution.test_parallel_merge_conflict_rebase_and_selective_version_inheritance`.

### 4.6 小修、实质补证和命题修订

- Evidence: 原稿问题、修订文本及版本、目标、修订步骤和当前检查与复核
- Program: 核对新旧绑定、冻结主干、修订步及补充引理的实际检查和使用路径
- Agent: 判断原证问题、核心方法是否保存、增补的数学实质
- Reader: 原稿、修订句、对应 Lean、复验范围及状态
- Implementation: [manuscript.py](../src/mathpaperverifier/core/manuscript.py), [dispositions.py](../src/mathpaperverifier/core/dispositions.py), [interface_history.py](../src/mathpaperverifier/core/interface_history.py), [lean.py](../src/mathpaperverifier/components/lean.py).
- Exercised scope: `MigrationContracts.test_verified_local_repair_preserves_original_error_and_exact_scope`, `MigrationContracts.test_source_gap_needs_checked_local_completion_in_addition_to_new_whole_proof`, `MigrationContracts.test_unrelated_literature_finding_cannot_excuse_a_proof_route_or_certify_invalidity`.

### A.1 出处准确

- Evidence: 被引结果的版本、页或编号、原文陈述及勘误
- Program: 核对冻结出处和使用位置，记录可获得性
- Agent: 核对确切结论、归属、版本和二手引证
- Reader: 出处已定位、来源待补或归因问题
- Implementation: [manuscript.py](../src/mathpaperverifier/core/manuscript.py), [policy.py](../src/mathpaperverifier/core/policy.py), [lean.py](../src/mathpaperverifier/components/lean.py).
- Exercised scope: `BundleContracts.test_document_revision_compares_bytes_when_file_and_locator_stay_same`.

### A.2 每次实际适用

- Evidence: 每个使用处、方向、实例化、前提配对及结论衔接
- Program: 核对每个前提都有记录、使用处定位及独立意见
- Agent: 判断前提是否在本步成立及所用转换是否成立
- Reader: 每处的适用性、缺少的条件和理由
- Implementation: [obligations.py](../src/mathpaperverifier/core/obligations.py), [policy.py](../src/mathpaperverifier/core/policy.py), [lean.py](../src/mathpaperverifier/components/lean.py).
- Exercised scope: `BundleContracts.test_each_citation_occurrence_has_its_own_premises_and_consequence`.

### A.3 证明范围和条件传播

- Evidence: 外部 Lean 声明、实际使用的方向或特例，或显式条件参数
- Program: 核对有证声明及编译依赖、公开参数和下游覆盖
- Agent: 判断另证、特例及原引用各自的数学作用
- Reader: 外部证明状态、范围及条件性结果
- Implementation: [conditional.py](../src/mathpaperverifier/components/conditional.py), [lean.py](../src/mathpaperverifier/components/lean.py), [policy.py](../src/mathpaperverifier/core/policy.py).
- Exercised scope: `ActualClosure.test_conditional_goal_must_be_exact_implication`.

### A.4 关键引用的局部 Lean 义务

- Evidence: 本步上下文、实例化假设的目标、证明或反例及结论桥接
- Program: 从关键路径、缺前提或非平凡桥接算出必做目标
- Agent: 确认上下文、实例化及推理可用性
- Reader: 每次使用的前提证明、反例及衔接
- Implementation: [obligations.py](../src/mathpaperverifier/core/obligations.py), [lean.py](../src/mathpaperverifier/components/lean.py), [dispositions.py](../src/mathpaperverifier/core/dispositions.py).
- Exercised scope: `ActualClosure.test_exact_original_repair_local_negation_and_wrong_goal`.

### B.1 作者实际声称的贡献

- Evidence: 贡献原话、主结果及所登记公开问题和各子问题的原文
- Program: 核对贡献、主结果、子问题和审查结论之间的绑定
- Agent: 判断已证定理支持作者表述到哪里
- Reader: 作者说法、各子问题的覆盖、对应结论和超出部分
- Implementation: [manuscript.py](../src/mathpaperverifier/core/manuscript.py), [policy.py](../src/mathpaperverifier/core/policy.py), [briefs.py](../src/mathpaperverifier/components/briefs.py).
- Exercised scope: `BundleContracts.test_original_open_problem_cannot_omit_a_subproblem`.

### B.2 与最接近工作比较

- Evidence: 旧结果的确切陈述、证明情况与已确认的数学关系
- Program: 核对候选、原文、关系、依据和审查关联
- Agent: 比较模型、假设、见证、结论、构造和证明方向
- Reader: 先例、特例、推广、不同路线或待核
- Implementation: [manuscript.py](../src/mathpaperverifier/core/manuscript.py), [policy.py](../src/mathpaperverifier/core/policy.py), [history.py](../src/mathpaperverifier/components/history.py).
- Exercised scope: `ActualClosure.test_history_builds_source_only_baseline_and_rejects_lake_injection`.

### B.3 检索范围与公开时间

- Evidence: 出处、时间凭证、查询、已读材料、待查线索
- Program: 校验引用、日期格式、版本及范围记录
- Agent: 核查结果出现在哪一版，查找术语变体及原始来源
- Reader: 实际查证边界和可能影响结论的缺项
- Implementation: [manuscript.py](../src/mathpaperverifier/core/manuscript.py), [policy.py](../src/mathpaperverifier/core/policy.py), [history.py](../src/mathpaperverifier/components/history.py).
- Exercised scope: `ActualClosure.test_history_builds_source_only_baseline_and_rejects_lake_injection`.

### B.4 关键比较的 Lean 证据

- Evidence: 固定的历史陈述、证明、版本、背景与比较目标
- Program: 分开构建和重放，核对实际导入、历史声明与依赖路径
- Agent: 核查版本与原证明、背景及桥接或见证的含义
- Reader: 历史范围、实际比较证书、依赖和见证边界
- Implementation: [history.py](../src/mathpaperverifier/components/history.py), [lean.py](../src/mathpaperverifier/components/lean.py).
- Exercised scope: `ActualClosure.test_history_builds_source_only_baseline_and_rejects_lake_injection`.

### 5.1 核对实际覆盖

- Evidence: 最终项目、模块和声明清单、构建、隔离重建、类型审计和内核重放回执
- Program: 对照 Lake 配置的源码根目录、模块实测位置及重放载入
- Agent: 查明布局异常、缺目标和覆盖边界
- Reader: 各检查及其目标和实际覆盖
- Implementation: [lean.py](../src/mathpaperverifier/components/lean.py), [bindings.py](../src/mathpaperverifier/core/bindings.py).
- Exercised scope: `FullExecutionTests.test_seven_stages_use_real_lean_and_synthetic_reviews_never_accept`.

### 5.2 检查信任及跳过项

- Evidence: 源码、环境中的传递依赖、公理与重放覆盖
- Program: 扫描占位符及信任旁路，审计传递公理，核对实际重放及跳过项
- Agent: 解释外部数学依赖及影响
- Reader: 公理、占位符、跳过项及受影响结果
- Implementation: [lean.py](../src/mathpaperverifier/components/lean.py), [policy.py](../src/mathpaperverifier/core/policy.py).
- Exercised scope: `FullExecutionTests.test_seven_stages_use_real_lean_and_synthetic_reviews_never_accept`.

### 5.3 复用机器回执

- Evidence: 同一运行的既有回执、原机器输入与新计划
- Program: 逐项确认机器输入和实际覆盖，重新绑定回执
- Agent: 判断新稿的语义、原证或映射哪些需要重审
- Reader: 何项沿用，何项重新执行或复核
- Implementation: [audit_cache.py](../src/mathpaperverifier/components/audit_cache.py), [inheritance.py](../src/mathpaperverifier/core/inheritance.py).
- Exercised scope: `NodeVersionExecution.test_parallel_merge_conflict_rebase_and_selective_version_inheritance`.

### 5.4 审查独立性和范围

- Evidence: 当前稿件、项目、回执、审查对象、实际审查身份和意见
- Program: 检查精确覆盖、版本与适用的独立身份要求
- Agent: 核对原稿数学及实际 Lean，指出未决分歧
- Reader: 审查范围、明确结论、特殊备注和待人审状态
- Implementation: [codex.py](../src/mathpaperverifier/components/codex.py), [policy.py](../src/mathpaperverifier/core/policy.py), [store.py](../src/mathpaperverifier/core/store.py).
- Exercised scope: `EngineTests.test_reused_worker_session_cannot_claim_independent_evidence`.

### 6.1 核验完成及判定

- Evidence: 精确授权范围、得到的支持或反驳、待办及最终审查
- Program: 生成通过、确证问题后结案或阶段性回执
- Agent: 核查总体结论与各项证据一致
- Reader: 当前范围、通过项、确证问题、待核项
- Implementation: [dispositions.py](../src/mathpaperverifier/core/dispositions.py), [policy.py](../src/mathpaperverifier/core/policy.py), [acceptance.py](../src/mathpaperverifier/components/acceptance.py).
- Exercised scope: `MigrationContracts.test_a_gap_description_is_not_a_lean_refutation`.

### 6.2 问题位置和归因

- Evidence: 原文、实际 Lean、文献或工具证据，以及影响
- Program: 验证跨类型关联、同点复检及前后 Lean 声明，计算影响
- Agent: 区分原稿、引用、翻译、环境及证据缺失
- Reader: 问题、关联、影响、前后源码及独立意见
- Implementation: [dispositions.py](../src/mathpaperverifier/core/dispositions.py), [lean.py](../src/mathpaperverifier/components/lean.py), [interface_history.py](../src/mathpaperverifier/core/interface_history.py), [revision.py](../src/mathpaperverifier/components/revision.py).
- Exercised scope: `MigrationContracts.test_statement_preserving_class_cannot_smuggle_new_assumptions`, `InterfaceRevisions.test_definition_retranslation_retains_both_actual_types_and_final_independent_classification`.

### 6.3 改稿、改代码或换文献

- Evidence: 可比基线、两版原文、Lean、依赖及文献
- Program: 比较新旧状态，列陈述和证明路径及逐处引用、贡献复核项
- Agent: 核对变化的数学含义和文献证据还能否适用
- Reader: 触发项、路径、旧证据的复用范围
- Implementation: [revision.py](../src/mathpaperverifier/core/revision.py), [handoff.py](../src/mathpaperverifier/core/handoff.py), [revision.py](../src/mathpaperverifier/components/revision.py).
- Exercised scope: `NodeVersionExecution.test_parallel_merge_conflict_rebase_and_selective_version_inheritance`.

### 6.4 候选和实际需修改

- Evidence: 程序选出的节点、维度、路径及独立决定
- Program: 检查候选皆有当前处置，证据不足时按已知范围保守追加
- Agent: 判定无需修改、已复核、需修订或待定
- Reader: 陈述与证明的候选数及已判定需修改的条目数
- Implementation: [revision.py](../src/mathpaperverifier/core/revision.py), [policy.py](../src/mathpaperverifier/core/policy.py), [presentation.py](../src/mathpaperverifier/presentation.py).
- Exercised scope: `NodeVersionExecution.test_parallel_merge_conflict_rebase_and_selective_version_inheritance`.

### 6.5 返回正确步骤

- Evidence: 当前未通过的证据、影响与下一次复核所需材料
- Program: 从实际阻塞生成返回步骤和待办
- Agent: 决定重做范围、顺序和可同时推进的工作
- Reader: 可定位的待办和继续入口
- Implementation: [engine.py](../src/mathpaperverifier/runtime/engine.py), [store.py](../src/mathpaperverifier/core/store.py), [policy.py](../src/mathpaperverifier/core/policy.py).
- Exercised scope: `EngineTests.test_recovery_preserves_attempts_and_finishes_only_ready_work`.

### 7.1 同版交付

- Evidence: 选中版本的验收回执、PDF、Lean 源码、索引和清单
- Program: 核对交付版本及文件绑定，读取当前版本正式导出
- Agent: 检查实际展示的文件与验收一致
- Reader: 同版图、源码、文献、审查和离线下载
- Implementation: [delivery.py](../src/mathpaperverifier/components/delivery.py), [readmodel.py](../src/mathpaperverifier/readmodel.py), [cli.py](../src/mathpaperverifier/cli.py).
- Exercised scope: `FullExecutionTests.test_seven_stages_use_real_lean_and_synthetic_reviews_never_accept`.

### 7.2 双向定位

- Evidence: PDF 页和编号、Lean 声明与行号、冻结摘录
- Program: 校验定位和嵌入，使用相同映射双向导航
- Agent: 在实际离线文件验证定位和歧义回退
- Reader: 连续 PDF、完整 Lean 文件、高亮及待核定位
- Implementation: [readmodel.py](../src/mathpaperverifier/readmodel.py), [reader.js](../src/mathpaperverifier/assets/reader.js), [reader.css](../src/mathpaperverifier/assets/reader.css).
- Exercised scope: `browser/check.mjs`.

### 7.3 离线阅读与复现

- Evidence: 自包含 HTML、固定依赖、归档源码或 ZIP 和实际回执
- Program: 校验文件并从归档隔离重建，核对重放范围及所用脚本的 Step 5 计划哈希
- Agent: 打开离线报告核对双向定位，提供所需的固定依赖
- Reader: 包完整性、复现入口和实际重跑回执
- Implementation: [delivery.py](../src/mathpaperverifier/components/delivery.py), [portable.py](../src/mathpaperverifier/components/portable.py).
- Exercised scope: `ActualClosure.test_local_source_dependencies_relocate_after_archive_extraction`.

### 7.4 用时、token 与数学覆盖

- Evidence: 阶段计时、Agent 会话活动区间、可观测用量及覆盖分母
- Program: 按会话与阶段分别计算活动窗口，汇总证据覆盖
- Agent: 记录实际起止并解释空白区间及并行活动
- Reader: 阶段与各 Agent 用时、可观测 token 和覆盖
- Implementation: [presentation.py](../src/mathpaperverifier/presentation.py), [usage.py](../src/mathpaperverifier/runtime/usage.py), [process.py](../src/mathpaperverifier/runtime/process.py), [monitoring.py](../src/mathpaperverifier/monitoring.py).
- Exercised scope: `EngineTests.test_missing_token_counters_are_not_reported_as_zero`.

### 7.5 主要结果与阅读入口

- Evidence: 已登记主要结果、编号及同一版本的原文对应
- Program: 生成三种图、编号状态清单及主结果标记
- Agent: 核对真正承载贡献的结果及其状态
- Reader: 首屏问题、主要结果、待办和证据入口。技术细节按需展开
- Implementation: [readmodel.py](../src/mathpaperverifier/readmodel.py), [reader.js](../src/mathpaperverifier/assets/reader.js), [reader.css](../src/mathpaperverifier/assets/reader.css).
- Exercised scope: `browser/check.mjs`.

