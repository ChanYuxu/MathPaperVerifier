# MathPaperVerifier

**用 Lean 4 核验数学论文**

[中文论文 PDF](paper/MathPaperVerifier-ZH.pdf) · [English paper](paper/MathPaperVerifier.pdf) · [English README](README.md) · [核验规范](docs/VERIFIER-SPEC.md) · [独立运行指南](docs/STANDALONE.md)

Lean 可以证明一个正确的结论，即使论文中写下的推理有误。MathPaperVerifier 把原文、Lean 声明、证明步骤和独立审查意见关联起来，分别回答三个问题。

1. Lean 中的定义和命题是否准确表达了原文？
2. 原文的论证能否成立？Lean 复现了哪些步骤，又在哪些地方补充了论证或采用了其他方法？
3. 如果需要修复，错误影响的是某一步、整个证明，还是结论本身？

[![案例论文的核验界面，包括陈述、编译和证明保真状态，以及数学项依赖图](docs/images/workbench.png)](paper/MathPaperVerifier-ZH.pdf)

截图来自论文第 7 节的代数案例。28 个证明目标均通过编译，其中 25 个直接对应原文，2 个需要常规展开，1 个需要实质性补证。论文还分析了在另一版本中人为引入的 5 处错误及其定位依据。

## 三阶段与七步循环

| 阶段 | 主要工作 | 可以查看的成果 |
| --- | --- | --- |
| 形式化 | 冻结稿件，清点数学项，生成依赖图，编写和编译 Lean | 原文编号、声明定位、候选工程、尚未覆盖的内容 |
| 独立核验 | 反译定义和陈述，逐步核对证明与引用，执行构建、占位符和公理检查及内核重放 | 每项判断、对应证据、修复影响和未解决事项 |
| 交付 | 核对报告版本与覆盖范围，检查离线交互和源码包复现 | `report.html`、`lean-project.zip`、对应索引与核查记录 |

三个阶段共用[七步核验循环](.agents/skills/math-paper-verifier/references/stages.md)。第一阶段也可以由其他工具完成，再将受信任的 Lean 工程交给第二阶段核验。程序管理调度、证据版本和验收条件。Agent 负责数学建模、证明以及独立的语义和路线判断。原文与修复后的结果分开记录，文献判断限于实际取得并核查的材料。

## 安装与启动

适用于 macOS 或 Linux，使用 Python 3.11 及以上版本。请保留完整仓库。

```sh
git clone https://github.com/ChanYuxu/MathPaperVerifier.git
cd MathPaperVerifier
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.lock
./mpv doctor
./mpv spec-audit
```

以上命令检查工具环境及规范映射，不会启动模型任务。完整运行还需要 Git、elan 管理的 Lean 4 和 Lake、Poppler、已登录的 Codex CLI，以及用于编译论文的 TeX 环境。离线报告的浏览器检查需要 Node.js 20+、npm 和 Google Chrome。

```sh
npm --prefix tests/browser ci --ignore-scripts
codex login status
```

**已有工作区**时直接使用本机的管理目录。原有的本地工作区布局下，从本仓库根目录运行以下命令。

```sh
export MPV_HOME="$(cd ../../Data/Formalizations && pwd)"
./mpv web --formalizations "$MPV_HOME" --port 0
```

**新电脑**请先按[工作区初始化说明](README.md#prepare-a-workspace)创建空目录并下载锁定版本的依赖，然后使用同一条 `./mpv web` 命令。程序不会覆盖已有工作区。浏览器打开终端输出的本机地址，即可提交稿件、查看计划并启动任务。

模型任务使用本机 Codex CLI 配置的账号与额度，可能向提供方传送稿件内容。默认模型为 `gpt-6.2-sol`，推理强度为 `high`，默认不设 Token 总上限。请先核对所选模型的可用性、稿件授权和预算。

## 其他启动方式

- **Codex 对话**　打开本仓库，使用 [`$math-paper-verifier`](.agents/skills/math-paper-verifier/SKILL.md) 并说明稿件路径和核验范围。
- **命令行**　根据[从零形式化](examples/fresh-paper.request.json)、[导入外部 Lean](examples/external.request.json) 或[指定版本](examples/whole-paper.request.json)填写请求。外部工程的 Lake 脚本可以执行代码，审阅并确认可信后才启用 `trust_project_build`。

```sh
./mpv plan --request /absolute/request.json
./mpv start --request /absolute/request.json --run /absolute/new-run --detach --port 0
./mpv status /absolute/new-run
./mpv timings /absolute/new-run
```

只跑第一阶段可在启动时附加 `--until formalization`。停在核验阶段使用 `--until verification`。完成后可用 `./mpv verify RUN` 核对记录，用 `./mpv export RUN --output NEW_DIRECTORY` 导出。导出结果可能标为阶段性成果，分发前请核对验收结论、未决项及版本。

## 仓库内容

- [程序与前端](src/mathpaperverifier/) · [项目架构](docs/ARCHITECTURE.md) · [组件接口](docs/COMPONENTS.md)
- [实现与测试对照表](docs/BUILD-CHECKLIST.md) · [回归测试](tests/) · [诊断与恢复](docs/OPERATION-0131.md)
- [论文清稿](paper/)由四川大学数学学院 Yuxu Chen 撰写。

仓库不含私人稿件库、运行日志、账号凭据、历史审查记录或 Mathlib 缓存。合成测试使用本机 Lean，不调用大模型，其结果仅用于验证程序流程。
