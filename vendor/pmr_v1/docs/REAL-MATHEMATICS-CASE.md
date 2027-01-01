# Continuous t-norms from local residual sections

This is an actual research case for Collector → Prover → Verifier → Writer.
The scope was selected after the researcher requested a general proof problem
and rejected quantitative estimates and narrow finite examples.

Let T and S be arbitrary continuous t-norms on the real unit interval. Write
R_T(x,z) = max {y in [0,1] : T(x,y) ≤ z}. The proved assertion is:

> If every x in (0,1) has some ε_x > 0 such that R_T(x,z) = R_S(x,z)
> for every z in [0,1] with x − ε_x < z < x, then T = S.

The widths are fully nonuniform. The theorem permits arbitrary idempotents
and assumes no differentiability, absolute continuity or Archimedean property.
The argument recovers idempotents, propagates equality of positive sections,
handles zero outputs separately and proves affine normalization between the
actual bounding idempotents. It does not assume an ordinal-sum theorem.

## Actual evidence

The research workspace is
`Data/Research/PMR-Codex-TNorm-E2E-20261020/new-research/residuum-germs/`
under the owning three-partition workspace. Its `stage-record.json` identifies
the exact four runs, frozen subjects, actual independent reviews and exports.
The source-only Lean task was created with `Data/Formalizations/manage.py new`
at `Theorems/tnorm-residuum-germ-rigidity/e2e-20261021`.

- Collector saves a bounded primary-source search and an agent-derived target.
  It does not misattribute that precise assertion to a published open question.
- Prover supplies a complete written proof and an actual independent challenge.
- Verifier covers 37 mathematical items and 3 context-only items, including
  all 11 numbered results, operative prose and the detached final main proof.
  The actual Lean environment catalogue contains 238 local declarations,
  including 3 private declarations. Fresh independent source/model/proof/Lean
  reviews and recorded full build, clean source build, complete type/axiom
  audit, dependency scan, placeholder scan and fresh kernel replay pass.
- Writer supplies the five-page article, editable clean/marked TeX, actual
  PDFs and diff, complete page inspection and a separate review report.
  Both article sources rebuild from independent source-only copies with
  extracted text identical to the delivered PDFs. W01–W40 distinguishes
  passed items, justified nonapplicability and unresolved priority/approval.

Lean is pinned to 4.30.0-rc2 and Mathlib to
`5450b53e5ddc75d46418fabb605edbf36bd0beb6`. Compatible dependency outputs are
shared; the recorded clean build starts without local project outputs.
The proof uses only the standard logical axioms Classical.choice, Quot.sound
and propext. The catalogue also reports a compiler-generated partial execution
worker, verified absent from every mapped proof dependency closure.

## Limits that remain explicit

Priority is unresolved. Jenei's 2011 dissertation, Theorem 2.3, already proves
derivative-free reconstruction of continuous Archimedean t-norms from certain
regions of t-norm values. The present assertion has different residual data
and a broader operation class, but those differences do not establish priority.
The search report identifies unread or inaccessible related primary texts.
Relevant primary texts include [Jenei's dissertation](https://real-d.mtak.hu/433/),
[Navara's 2019 article](https://cmp.felk.cvut.cz/~navara/papers/gen_impl_FSS19.pdf)
and the [2026 reconstruction preprint](https://arxiv.org/abs/2610.20874v1).

Human review remains pending and submission readiness is false. Mathematical
acceptance by native agents and the Lean kernel is separate from author approval.
No first-discovery claim or resolution of the parked general convex-mixture
problem is made. Earlier branches and failed reviews remain preserved.

The offline HTML's file integrity, unique IDs and anchor targets were checked.
Live HTML interaction QA could not be executed because host safety policy denied
computer-use access to the native app. No screenshot/filter/graph-interaction
acceptance is claimed. All final PDF pages were inspected as rendered images.

## Repairs transferred back to the skills

The real run exposed missing bindings for a detached proof, incomplete final
audit inputs limited to theorem wrappers, and an added URL left unmarked by
the first latexdiff invocation. These were repaired before final acceptance.
The Verifier instructions now require separate statement/proof spans and
audits generated from every final mapped declaration, including prose owners.
Writer guidance records actual URL marking and complete page inspection.

The actual-environment auditor was also exercised against an isolated unused
private False axiom in an unimported module; it detected the forbidden axiom.
That negative control is separate from the mathematical project. The workbench
has 63 passing software tests. Those tests establish software behavior within
their scope and do not prove this mathematical theorem.
