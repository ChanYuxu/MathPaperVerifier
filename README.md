# MathPaperVerifier

**Verifying mathematical papers with Lean 4**

[Paper · English PDF](paper/MathPaperVerifier.pdf) · [论文 · 中文 PDF](paper/MathPaperVerifier-ZH.pdf) · [中文说明](README.zh-CN.md) · [Verification specification](docs/VERIFIER-SPEC.md) · [CLI guide](docs/STANDALONE.md)

A Lean proof can establish a theorem even when a step in the manuscript fails.
MathPaperVerifier links each claim to its source, Lean declaration, proof steps,
and independent reviews. It records what the author wrote, what Lean proved,
and what had to change.

[![The interactive reader shows statement coverage, builds, proof fidelity and a dependency graph for the algebra case study.](docs/images/workbench.png)](paper/MathPaperVerifier.pdf)

*The reader in the paper's case study. All 28 proof targets compiled. Reviewers
classified 25 as direct matches to the written proof, two as routine expansions
and one as requiring a substantive addition. The graph links those judgments to
individual claims. See Section 7 for the evidence and the separate five-defect experiment.*

## What can I check?

| Question | Evidence in the reader |
| --- | --- |
| Did the formalization preserve the statement? | Source span, Lean type or definition body, independent back-translation and semantic judgment |
| Does the written argument work? | Individual inferences, local checks, dependencies and the reviewer's reasoning |
| How did the Lean proof differ? | Mapped proof fragments, missing steps, repairs and alternative arguments |
| Does a cited theorem apply here? | Source and location, hypotheses at this use, conclusion and unresolved access gaps |
| What changed after a revision? | Affected evidence, retained judgments and the reasons for rechecking an item |

The Python controller selects checks, freezes inputs and applies the acceptance
rules. Agents choose mathematical representations and proof strategies.
Independent reviewers assess the meaning of a statement and the route taken by
a proof. A corrected proof has its own record. It cannot retroactively validate
a faulty inference in the original. Literature findings are bounded by the
sources actually checked.

## Quick start

This checkout contains version **0.13.29**. Use Python 3.11+ on macOS or Linux
and keep the full checkout, including the Skill, specification and vendor files.

```sh
git clone https://github.com/ChanYuxu/MathPaperVerifier.git
cd MathPaperVerifier
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.lock
./mpv doctor
./mpv spec-audit
```

`doctor` lists local tools and defaults. `spec-audit` checks the specification's
links to implementations. Neither command launches a manuscript job.

For a full run, install Git, Lean 4 and Lake via elan, Poppler
(`pdftotext` and `pdftoppm`), and the Codex CLI. Install a TeX distribution
with the packages used by your manuscript for PDF rendering. Prepare Node.js
20+, npm and Google Chrome for the offline reader checks **before** starting a run.

```sh
npm --prefix tests/browser ci --ignore-scripts
codex login status
```

Model jobs use the account configured in the local Codex CLI. They can send
manuscript content to the configured provider and consume quota. Check permissions
for unpublished work. The default model is `gpt-6.2-sol` with high reasoning
effort and no total token cap. Choose an available `codex.model` or `codex.profile`
and inspect the [request settings](.agents/skills/math-paper-verifier/references/request.md)
before a long run.

### Prepare a workspace

Already have a managed workspace? Set `MPV_HOME` to its absolute path and skip
initialization. For a **new installation**, the commands below create an empty
registry and a shared, pinned Mathlib environment outside this checkout.
The initial downloads require network access and substantial disk space.

```sh
export MPV_HOME="$HOME/MPV/Data/Formalizations"
.venv/bin/python scripts/init_workspace.py "$MPV_HOME" --dry-run
.venv/bin/python scripts/init_workspace.py "$MPV_HOME"
(
  cd "$MPV_HOME" &&
  lake exe cache get &&
  lake build FormalizationBase &&
  python3 manage.py doctor
)
```

The initializer refuses to replace an existing workspace. The supplied templates
pin Lean `v4.30.0-rc2` and Mathlib `5450b53`. For a different toolchain, use a
separate compatible workspace. Keep task data and package caches outside Git.

### Start with the web interface

```sh
./mpv web --formalizations "$MPV_HOME" --port 0
```

Open the printed loopback URL. Select the manuscript and entry point, inspect
the plan, then start the task. The workbench tracks active phases, elapsed time,
observed token usage, and the dependency graph. Select a node to inspect the
source, Lean code and review record.

### Start from the command line or Codex

Choose a request template and replace its example paths with absolute paths.
Keep the run directory outside both the manuscript and Lean project.

| Starting point | Template | Preparation |
| --- | --- | --- |
| New paper | [Fresh manuscript](examples/fresh-paper.request.json) | Use a blank task from `manage.py new paper`. |
| Existing formalization | [External Lean](examples/external.request.json) | Inspect all build code, then explicitly authorize `trust_project_build` only for a trusted project. |
| Pinned manuscript and project | [Whole paper](examples/whole-paper.request.json) | Supply the edition, Lean project and any designated PDF. |

For example, to create a blank task and prepare an editable request, set
`PAPER` to the absolute path of your TeX entry file and choose a new task name.

```sh
PAPER=/absolute/path/to/paper.tex
python3 "$MPV_HOME/manage.py" new paper my-paper --version v1 --module MyPaper --source "$PAPER"
cp examples/fresh-paper.request.json "$MPV_HOME/my-paper.json"
```

Set `source_root` to the manuscript directory, `entrypoint` to the relative
TeX path and `lean_project` to the directory printed by `manage.py`.
Inspect the plan before launching model work.

```sh
REQUEST="$MPV_HOME/my-paper.json"
RUN="$MPV_HOME/Runs/MathPaperVerifier/my-paper-v1"
./mpv plan --request "$REQUEST"
./mpv start --request "$REQUEST" --run "$RUN" --detach --port 0
./mpv status "$RUN"
./mpv timings "$RUN"
```

In Codex, open this checkout and invoke the [`$math-paper-verifier` Skill](.agents/skills/math-paper-verifier/SKILL.md)
with the manuscript and scope. The same Python controller drives all three entry points.

## How a run works

| Phase | Work | Inspect |
| --- | --- | --- |
| 1 · Formalize | Freeze the manuscript, register definitions and claims, and develop a Lean candidate. | Initial graph, declaration coverage, candidate archive and gaps |
| 2 · Verify | Compare the source with Lean, review proofs, check citations and build the integrated project. | Per-item judgments, local witnesses, build, axiom and kernel checks |
| 3 · Deliver | Validate the report, test navigation and check the extracted source archive. | Offline `report.html`, `lean-project.zip` and verification records |

The [seven-step loop](.agents/skills/math-paper-verifier/references/stages.md)
can revisit an affected claim without reopening every review. Use
`--until formalization` or `--until verification` for a checkpoint. A run can
finish with open findings. Check its assessment and the release status before
distributing an export.

```sh
./mpv serve "$RUN" --port 0
# After the run finishes, in another terminal with RUN and MPV_HOME set
./mpv verify "$RUN"
./mpv export "$RUN" --output "$MPV_HOME/Exports/my-paper-v1"
```

## Development and provenance

- [Architecture](docs/ARCHITECTURE.md) · [Component contracts](docs/COMPONENTS.md) · [Implementation and regression index](docs/BUILD-CHECKLIST.md)
- [Controller and reader](src/mathpaperverifier/) · [Tests](tests/) · [Operational checks](docs/OPERATION-0131.md)
- [Paper and case study](paper/MathPaperVerifier.pdf) by Yuxu Chen, School of Mathematics, Sichuan University.

```sh
.venv/bin/python -m pip install -r requirements-dev.lock
PYTHONPATH=src .venv/bin/python -m unittest discover -s tests -v
.venv/bin/python scripts/smoke_runtime.py
```

The smoke test uses synthetic worker responses and real local Lean checks.
It makes no model calls and its result remains interim. The repository includes
the software, tests and paper, with private run logs, credentials, manuscript
archives and dependency caches excluded.

The [compatibility snapshot](vendor/manifest.json) derives from
PersonalMathResearch-Codex. Its local checkout path was removed and the matching
README digest updated for distribution. The bundled KaTeX files retain their
[license](vendor/pmr_v1/web/vendor/katex/LICENSE). This repository does not specify a
license for the project code or manuscript.
