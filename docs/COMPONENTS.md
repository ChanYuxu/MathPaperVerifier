# Component contract and replacement

Implementations provide:

```python
class Implementation:
    info = ComponentInfo("tool.name", "1", ("capability.name",))

    def execute(self, task: Task, context: Context) -> Result:
        # Read only the frozen input references; write candidates under context.work.
        return Result(data={...})
```

`Task` binds identity, stage, dependencies, role and program-owned options.
`Context` provides a private attempt directory, explicit input references,
cancellation and observed-event callbacks. `Result` carries candidate data,
completion/revision/blockage, actual session identity and observed usage.
It does not carry authority to accept the manuscript.

The controller validates the candidate, rechecks immutable inputs, freezes the
output and commits it transactionally against the task generation. Role schemas
are exported by `./mpv schema --role ROLE`. Unknown fields, missing review
aspects, repeated identities and mismatched source excerpts are rejected.

To install a trusted local implementation, expose a factory:

```python
def create_component(options):
    return Implementation(options)
```

Then select it without editing consumers:

```json
{
  "plugins": [{"factory": "my_tools:new_source_reader", "options": {}}],
  "component_bindings": {"source.frozen": "my.source-reader"}
}
```

The replacement must declare `source.frozen` as a capability. The original
logical task IDs, dependencies and acceptance obligations remain unchanged.
Agent backends similarly declare the `agent` capability and are selected with
`agent_component`. A `role_bindings` entry overrides only one mathematical role,
for example `{"proof_review": "my.independent-reviewer"}`. Other roles retain
their current implementation. Preserve the same fixed output schema for the role.
The acceptance kernel cannot be replaced through component bindings.

Frozen bindings include the request, policy, controller code, vendored check
tools, component identity/version, implementation hash and relevant dependency
version. An implementation change cannot resume an old run under its old pin.
Create a new run with an explicit migration/review decision instead.

Tests must exercise consumers through at least two compatible implementations,
not only assert that a registry contains a name. Also verify cancellation,
failure receipts, malformed candidates and source/target/coverage mismatches.
The included alternative source-reader fixture tests this configuration switch.

## Native migration components

| Capability | Responsibility |
| --- | --- |
| `revision.source` | Source-only two-graph impact; stable supplemental identity |
| `nodes.plan` | Frozen topological order, subsection modules and material blocking paths |
| `nodes.merge` | Three-way merge, pre/postflight binding guard and selective rebase request |
| `nodes.aggregate` | Program aggregation of reviewed branches; fixed controller coverage guards |
| `lean.support-draft` | Optional same-intake source exploration, with separate support and main-argument roles |
| `lean.audit` | Real environment/source/target/axiom/rebuild/replay checks; selected checker also runs merge postflight |
| `history.isolated` | Source-only historical configuration, actual bridge/separation and allowed background |
| `revision.implementation` | Current Lean/environment and documentary-byte revision candidates |
| `report.draft` | Inspectable current report for independent final review |
| `policy.accept` | Fixed acceptance kernel; replacement forbidden |
| `report.offline` | Exact version reader/source bundle, extraction and reproduction receipt |

Use role bindings to replace inventory, statements, Lean-only back-translation,
independent statement/proof/edition/revision/final review, proofs, citations or
literature independently. A model/tool change is configuration, not an excuse to
weaken or omit required fields. Component output cannot authorize dynamic plugins,
fabricate inheritance, alter reviewed node bindings or drop review checklist rows.

The optional `reader_assistant` Agent role uses the same component interface but
runs outside the formal-verification DAG, under a controller-owned sidecar service.
Its answer, suggested note, evidence IDs, observed session and usage are recorded;
it cannot produce an acceptance or independent-review receipt. Local HTTP writes
require the observer origin and a current evidence binding. Cancellation and
observer shutdown stop the question subprocess. Offline notes remain separate
from the immutable delivered report.

Delivery invariants are controller guards in `core/bindings.py`, outside the
renderer implementation: required artifacts, source/ZIP equality, current mappings
and acceptance, input-bound manifest, reproduction receipt and single-file reader
data. Renderer layout and HTML attribute order are free; the evidence contract stays
fixed. Nonliteral Lake paths fail closed before portable packaging.
