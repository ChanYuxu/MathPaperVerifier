# PersonalMathResearch · Codex Skills

四个可独立使用的数学研究项目，由 Codex 直接执行任务。每个项目有对应的 agent skill，
共用轻量记录工具，保存冻结输入、研究轮次、独立审查和交付文件。

| 子项目 | Skill | 主要能力 |
| --- | --- | --- |
| Collector | `$pmr-collector` | 检索覆盖矩阵、原文问题清单、证据补检、解决范围比较、独立审查入库 |
| Prover | `$pmr-prover` | 多路线研究、瓶颈和引理依赖图、反例挑战、持续续跑、严格候选交接 |
| Verifier | `$pmr-verifier` | 整篇 Lean 4 形式化、原文保真、并行与独立审查、内核重放、对应索引和 HTML |
| Writer | `$pmr-writer` | 贡献/证明/来源清单、分角色审查、作者风格、分阶段验收、clean/marked 交付 |

## 用 Codex 启动

要求 macOS/Linux、已安装并登录 Codex CLI，以及 Python 3.11+。沿用用户当前的模型和账户设置。
普通研究与记录工具不需要额外模型 API key、Node 服务或 Python 第三方依赖。

```bash
cd /path/to/PersonalMathResearch-Codex

./start collector
./start prover
./start verifier
./start writer
```

也可以在 Codex 桌面端把本目录添加为项目，直接输入 `$pmr-collector` 等 skill 名和任务。
从四个 `projects/<role>` 目录中的任一个启动 Codex，也会发现仓库根目录的四个 skills。
只调用一个项目即可；需要串联时明确指定下一步和准确的交付包。

```bash
./start collector --prompt '收集连续 t-norm 相关的明确公开问题，保留来源与最新状态证据。'
./start prover --prompt '研究 /absolute/path/problem.json，最多两轮；到限保存进展。'
./start verifier --prompt '核查 /absolute/path/paper.tex，包括源文保真、原证明与 Lean。'
./start verifier --prompt '完整形式化 /absolute/path/paper-project，持续推进整篇论文，交付 Lean 工程、逐条对应索引和 HTML 报告。'
./start writer --prompt '只润色 /absolute/path/paper/main.tex 的引言，保留公式和结构。'

# 预览启动命令，不调用模型
./start prover --dry-run

# 可选：非交互运行；明确提供任务
./start writer --exec --prompt '只审阅 /absolute/path/paper/main.tex，保存问题报告。'
```

目录中也提供 `projects/collector/start` 等独立入口。默认运行资料分别保存在
`projects/<role>/workspace/`，已被 Git 忽略。可以用 `--workspace /absolute/path` 指定新位置。
PDF 生成需要本机 TeX/Poppler 等工具；Lean 验证使用已有共享环境。缺少工具时保存源码和缺口，
不会把“记录已保存”当成数学通过。

## 四个实时 HTML 工作台

在项目根目录运行：

    ./dashboard

打开 http://127.0.0.1:8790/ ，或直接进入 /collector/、/prover/、/verifier/、/writer/。
四个项目目录也各有 dashboard 入口。网页包含各自的研究内容、实际进度与命令输出、
审查历史、成果预览和下载，自动同步新记录。

接入已有四阶段数学案例并记住工作区：

    ./dashboard --case /absolute/path/stage-record.json --save-config

工作区只读接入，研究仍由当前 Codex skill 执行。网页区分历史任务、阶段报告和
有新鲜心跳的实际进程；已导出、数学验收、新颖性、作者批准分别显示。
后续直接运行 ./dashboard 即可复用本地接入配置。原始研究记录不会被网页改写。

Verifier 默认展示可缩放的节点依赖图、全部节点状态和逐项核验详情，支持路径高亮、
缩略图导航、搜索定位与 SVG 导出。节点执行进度绑定具体检查点；阶段结束不会授予数学验收。
Collector 提供分类／文献状态／评级筛选和来源证据对照，Prover 提供完整证明目录与依赖图，
Writer 支持 PDF 缩放、同页号联动、真实修改差异和未完成写作要求直达。

页面优先呈现实际研究题目、当前结论、证据缺口和下一步；完整查询、写作检查、
旧命令、校验信息按需展开。Verifier 提供依赖待办，Writer 将同版本稿件的数学
结论与核验依据关联。已有记录和审查结论不会因界面更新而改写。

需要反复查阅原文或跨路线寻找旧引理时，可使用无需模型服务的
[本地文献与事实检索](docs/LOCAL-RESEARCH-LIBRARY.md)。索引可重建，返回原文位置
和完整数学语境；文件变化会使旧命中失效，检索本身不授予数学验收。

开发验收使用 `python3 -m unittest discover -s tests -v`；其中浏览器视图模型检查需 Node.js 18+，
本地网页服务和研究记录工具无需 Node 服务。

详见[实时工作台与进度协议](docs/LIVE-WORKBENCHES.md)和[前端参考项目](docs/FRONTEND-RESEARCH.md)。

## 记录与继续工作

在对话中指定文件后，skill 会冻结输入，并在隔离副本上工作；也可直接用记录工具：

```bash
python3 scripts/research.py new prover --input /absolute/path/problem.json --max-rounds 2
python3 scripts/research.py list prover
python3 scripts/research.py status /absolute/path/to/run

# 明确增加两轮，再交给 Codex 继续同一研究
python3 scripts/research.py continue /absolute/path/to/run --extra-rounds 2
./start prover --run /absolute/path/to/run --prompt '继续现有路线，保留失败记录和未解决义务。'

python3 scripts/research.py doctor
# 可选：请本机 Codex 实际检查四个项目的 skill 发现，不调用模型
python3 scripts/check_discovery.py
```

研究代码、skills 和说明可随这个完整 Git 库搬移。`start` 用自身位置定位仓库，
不依赖旧 PersonalMathResearch 的绝对路径。项目内 skills 按 Codex 的
[官方技能发现约定](https://developers.openai.com/codex/skills)放在 `.agents/skills/`；
无需全局安装。各 skill 使用仓库内共用记录工具，分发时复制整个新仓库。

## 功能与验收边界

这是四个研究任务的原生 skill 版本。研究由 Codex 的对话、工具、规划和原生子 Agent 执行；
新增本地实时 HTML 工作台观察它们的实际记录。运行资料使用明确标识的 pmr-codex/1 协议。
支持原 Collector 单问题 JSON、普通问题 JSON、文本、论文源目录作为输入；旧运行目录保留在原项目，
不自动改写历史或继承旧验收。跨项目交接通过完整清单和文件哈希核对。

独立审查必须来自实际新会话/子 Agent，保存其真实 ID 和原始结论。记录工具检查哈希、绑定、
预算及结构条件；它本身不能证明审查确实独立，也不代替源文比较、数学证明或 Lean 内核。
缺少原生子 Agent 时保存待审材料，可在另一个 Codex 聊天中完成独立审查。

源文保真、原证明质量、Lean 结果、外部假设、执行状态、交付质量和作者批准分别保存。
Prover 候选不是正式核验；Writer 导出不授予投稿批准。人类审查默认 `pending`。

整篇任务默认没有隐含的五轮终止上限；检查点用于续跑。用户明确给出的轮数、时间或 token
上限仍然有效。提示词中的 Goal 模式说明只在实际任务中由用户启用，本仓库维护不启动研究 Goal。

Verifier 已固定保存作者的[完整原始提示词](.agents/skills/pmr-verifier/references/full-paper-prompt.zh-CN.md)，
并落实为[整篇流程](.agents/skills/pmr-verifier/references/whole-paper-workflow.md)。整篇形式化覆盖所有
定义、编号结论和实质性正文论证，禁用 `sorry`、`admit` 与未证明的数学公理。原文错误、
形式化反驳与单独修正分别保留；另一条 Lean 证明不能自动修复原文证明的缺口。
导出会生成完整证据包、逐条 `correspondence.json` 和单文件离线阅读器 `report.html`，并复制已保存的
`lean-project/`。双击报告可查看依赖图、Lean 源码和核查记录，也可在有定位的条目间双向对照 PDF 与 Lean。
待核查的报告保留相应证据和实际验收状态。

Verifier 从接稿到交付的目标、验收标准与代码实现对照见 [Verifier 项目规范](docs/VERIFIER-SPEC.md)。

命令和格式见 [记录工具](docs/RECORDS.md)，迁移对照见 [能力映射](docs/MIGRATION.md)，
参考项目与采用方法见 [调研和优化记录](docs/SKILL-RESEARCH.md)，验证结果见 [验证记录](docs/VALIDATION.md)。

实际数学研究案例见 [连续三角模的剩余蕴涵重构](docs/REAL-MATHEMATICS-CASE.md)：
研究对象是全部连续三角模，已完成完整证明、逐条 Lean 形式化及独立审查，
交付论文、标注稿、审查报告、对应索引和离线 HTML；新颖性优先权与人工批准单独保留。
