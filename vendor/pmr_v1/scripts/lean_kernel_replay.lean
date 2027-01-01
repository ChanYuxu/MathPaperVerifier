import Lean
import Lean.Replay
import Lean.Util.FoldConsts

open Lean

def readNames (input : Json) (key : String) : IO (Array Name) :=
  IO.ofExcept (input.getObjValAs? (Array String) key) |>.map (·.map String.toName)

/-- Include the rest of each mutual block and the parent of each constructor.
The public replay routine reconstructs these declarations together. -/
def replayDependencies (info : ConstantInfo) : List Name :=
  let used := info.getUsedConstantsAsSet.toList
  match info with
  | .inductInfo decl => decl.all ++ used
  | .ctorInfo decl => decl.induct :: used
  | .quotInfo _ => `Eq :: used
  | _ => used

def replayClosure (env : Environment) (roots : List Name) :
    IO (Std.HashMap Name ConstantInfo) := do
  let mut selected := {}
  let mut pending := roots
  while !pending.isEmpty do
    let name := pending.head!
    pending := pending.tail
    unless selected.contains name do
      let some info := env.find? name
        | throw <| IO.userError s!"Missing dependency for kernel replay: {name}"
      if info.isUnsafe || info.isPartial then
        throw <| IO.userError s!"Unchecked dependency in kernel replay: {name}"
      selected := selected.insert name info
      pending := replayDependencies info ++ pending
  return selected

unsafe def main (args : List String) : IO Unit := do
  let [input] := args | throw <| IO.userError "Expected one replay input JSON."
  let input ← IO.ofExcept (Json.parse (← IO.FS.readFile input))
  let modules ← readNames input "modules"
  let inspected ← readNames input "inspected"
  initSearchPath (← findSysroot)
  Lean.withImportModules (modules.map fun m => {module := m}) {} fun imported => do
    let env := imported.setExporting false
    let mut targets : Array (Name × Name) := #[]
    let mut skipped := #[]
    for (name, info) in env.constants.toList do
      if let some index := env.getModuleIdxFor? name then
        let module := env.allImportedModuleNames[index.toNat]!
        if modules.contains module || inspected.contains name then
          let entry := (name.toString, module.toString)
          if info.isUnsafe || info.isPartial then
            skipped := skipped.push entry
          else
            targets := targets.push (name, module)
    let closure ← replayClosure env (targets.toList.map Prod.fst)
    let checked ← (← mkEmptyEnvironment).replay closure
    let declarations ← targets.mapM fun (name, module) => do
      unless (checked.constants.find? name).isSome do
        throw <| IO.userError s!"Missing replayed declaration: {name}"
      return (name.toString, module.toString)
    let resolved ← env.allImportedModuleNames.mapM fun name =>
      return (name.toString, (← findOLean name).toString)
    let result := Json.mkObj [
      ("schema_version", toJson "pmr-lean-kernel-replay/1"),
      ("modules", toJson resolved),
      ("declarations", toJson declarations),
      ("kernel_declaration_count", toJson closure.size),
      ("skipped", toJson skipped)]
    IO.println ("PMR_LEAN_REPLAY_JSON:" ++ result.compress)
