"""Kernel comparison of an explicitly conditional result with its original goal."""
import json

from ..core.contracts import require
from ..runtime.process import execute


def check_conditionals(context, project, candidate):
    mappings = [row for row in candidate["mappings"] if row["status"] == "conditional"]
    if not mappings:
        return []
    triples = []
    for row in mappings:
        conditions = sorted(set(row["conditional_parameters"]))
        require(conditions, "A conditional result has no explicit external premises.")
        if "uses" in candidate:
            require(set(conditions) <= {name for use in candidate["uses"] for name in use["conditional_parameters"]},
                    "A conditional theorem premise has no registered external citation condition.")
        triples.append((row["statement"], row["conditional_goal"], conditions))
    # Closed wrappers make the entire quantifier scope explicit. The Agent may
    # use polymorphic mathematics internally; it must expose a closed goal here.
    source = "\n".join("import " + module for module in candidate["modules"]) + '\nimport Lean\nopen Lean Meta Elab Command\n'
    source += r'''
def mpvProposition (name : String) : MetaM Expr := do
  let some info := (← getEnv).find? name.toName | throwError "unknown declaration {name}"
  unless info.levelParams.isEmpty do
    throwError "conditional evidence requires a closed wrapper: {name}"
  if ← isProp info.type then return info.type
  forallTelescopeReducing info.type fun args _ => do
    let value := mkAppN (mkConst name.toName) args
    unless ← isProp value do throwError "not a proposition: {name}"
    mkForallFVars args value
run_cmd do
  liftTermElabM do
'''
    for original, conditional, conditions in triples:
        source += f'    let mut expected ← mpvProposition {json.dumps(original)}\n'
        for condition in reversed(conditions):
            source += f'    let premise ← mpvProposition {json.dumps(condition)}\n'
            source += '    expected := mkForall `external .default premise (expected.liftLooseBVars 0 1)\n'
        source += f'    let actual ← mpvProposition {json.dumps(conditional)}\n'
        source += '    unless ← withTransparency .all (isDefEq expected actual) do\n      throwError "conditional goal differs from explicit premises implying the original goal"\n'
    target = context.work / "conditional-targets.lean"
    target.write_text(source)
    execute(["lake", "env", "lean", str(target)], project, context.work / "conditional-targets-check",
            timeout=context.config["command_timeout_seconds"], cancelled=context.cancelled)
    return [{"original": original, "conditional": goal, "premises": premises, "equal": True} for original, goal, premises in triples]
