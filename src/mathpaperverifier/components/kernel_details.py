"""Supplement the vendored Lean extractor with kernel-generated reduction-rule data."""
from hashlib import sha256
from pathlib import Path


def indexed_origins(text):
    """Avoid rebuilding all imported module names on each constant lookup.

    Keep the full environment traversal, including private and generated
    declarations. Check the compiler's module-index convention once and
    reject unfamiliar environments instead of guessing a module origin.
    """
    origin = "  env.allImportedModuleNames[idx.toNat]?"
    guard = "    let env := (← getEnv).setExporting false"
    if text.count(origin) != 1 or text.count(guard) != 1:
        raise ValueError("Cannot identify the pinned module-origin lookup.")
    text = text.replace(origin, "  return (← env.header.modules[idx.toNat]?).module")
    return text.replace(guard, guard + """
    if env.header.modules.map (·.module) != env.allImportedModuleNames then
      throwError "Lean module index does not match the imported module list"
""".rstrip())


def review_template(path, *, shared=False):
    text = indexed_origins(Path(path).read_text())
    if shared:
        anchor = "def row (env"
        pretty = "        return (← ppExpr expanded).pretty 120"
        if text.count(anchor) != 1 or text.count(pretty) != 1:
            raise ValueError("Cannot locate the pinned full type printer.")
        helpers = Path(__file__).with_name("shared_type_display.lean.in").read_text()
        text = text.replace(anchor, helpers + "\n" + anchor)
        # Preserve all structural expressions. Only change the string given
        # to readers in intermediate checks, and keep the full printer on
        # any unsupported expression. Final isolated checks use the default.
        text = text.replace(pretty, """        let display ← letDisplay expanded
        if !Expr.equal display expanded then
          try
            let shorter := (← ppExpr display).pretty 120
            if !shorter.contains '⋯' then return shorter
          catch _ =>
            pure ()
        return (← ppExpr expanded).pretty 120""")
    marker = "def declarationRangeJson"
    if text.count(marker) != 1:
        raise ValueError("Cannot locate the pinned extractor declaration row.")
    helper = """def kernelReviewInfo (info : ConstantInfo) : Json × Array Name :=
  match info with
  | .inductInfo i =>
    let family := (i.all ++ i.ctors).toArray
    (Json.arr #[toJson i.numParams, toJson i.numIndices, toJson (i.all.map Name.toString),
       toJson (i.ctors.map Name.toString), toJson i.numNested, toJson i.isRec, toJson i.isReflexive], family)
  | .ctorInfo c =>
    (Json.arr #[toJson c.induct.toString, toJson c.cidx, toJson c.numParams, toJson c.numFields], #[c.induct])
  | .recInfo r =>
    let rules := r.rules.map fun rule =>
      Json.arr #[toJson rule.ctor.toString, toJson rule.nfields, toJson (exprEvidence rule.rhs).1]
    let deps := r.rules.foldl (fun s rule => (s.insert rule.ctor) ++ allReferences rule.rhs) ({} : NameSet)
    (Json.arr #[toJson (r.all.map Name.toString), toJson r.numParams, toJson r.numIndices,
       toJson r.numMotives, toJson r.numMinors, toJson r.k, Json.arr rules.toArray], r.all.toArray ++ deps.toArray)
  | _ => (Json.null, #[])

"""
    text = text.replace(marker, helper + marker)
    field = '    ("kind", toJson (kind info)),'
    if text.count(field) != 1:
        raise ValueError("Cannot identify the full compiler record for a Lean declaration.")
    start = "  let dependencies := if dependenciesOnly then dependencyConstants info expanded else usedSet"
    if text.count(start) != 1:
        raise ValueError("Cannot identify the compiler evidence builder.")
    text = text.replace(start, start + "\n  let (kernelInfo, kernelRefs) := kernelReviewInfo info")
    return text.replace(field, field + '\n    ("kernel_review_info", kernelInfo),'
                        '\n    ("kernel_review_refs", namesJson kernelRefs),')


def review_template_hash(path, *, shared=False):
    return sha256(review_template(path,shared=shared).encode()).hexdigest()
