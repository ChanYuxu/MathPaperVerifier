# Verifier

Use `$pmr-verifier` for source-bound paper/candidate verification. The default
persistent workspace is `workspace/` here. Never edit the supplied manuscript or
an active historical run as a side effect of inspection. Put proposed repairs
in new artifacts with explicit status and their own evidence.

Keep the full source inventory, exact statement/model correspondence, original
proof quality, Lean proof/axioms, external assumptions and human review separate.
Inspect all actual declarations and their transitive dependencies. A new valid
proof does not repair the original written proof automatically. Report concrete
problems first while retaining the complete evidence table.

New Lean tasks belong in the shared Data/Formalizations workspace, using its
manage.py command and source-specific instructions. Do not vendor dependencies.

For complete-paper work, apply the fixed whole-paper workflow and the preserved
author prompt in the skill's references. Persist across checkpoints, build
needed reusable theory, coordinate native workers and independent mathematical
and formal/source reviews, and finish all requested targets. Strict acceptance
cannot use published/pending axioms in place of actual proofs. Deliver the Lean
project, complete source/declaration index and rendered HTML report. Keep source
errors and separately proved corrections visible; do not relabel them as a
proof of the original paper.
