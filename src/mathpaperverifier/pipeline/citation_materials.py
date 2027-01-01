"""A reading aid for the supplied evidence. Neither a fidelity nor an applicability verdict."""
from pathlib import Path
from ..core.policy import data
from ..core.source_access import TEXT_MATERIALS, source_material


def citation_materials(saved, uses):
    official="citations" in saved
    key="citations" if official else "citation_sources"
    if key not in saved or "inventory" not in saved:
        return {}
    if not official:
        early=data(saved,key)
        if not early.get("ready") or early.get("inventory_sha256")!=saved["inventory"]["manifest"]["sha256"]:
            return {}
        uses=early["uses"]+early.get("operative_documents",[])
    rows=[]
    cache = {}
    docs = set()
    missing=0
    bound=saved[key]["manifest"]["files"]
    known={v["id"]:v for v in data(saved,"inventory")["citation_uses"]}
    for use in uses:
        uid=use["id"]
        if uid not in known or known[uid]["external"]!=use.get("external"):
            continue
        name=use.get("source_file")
        if not name or name not in bound:
            continue
        sha=bound[name].get("sha256")
        if not sha:
            continue
        kind = source_material(use, Path(saved[key]["artifact"]), cache)
        if kind == "missing":
            continue
        if kind == "access_log":
            missing += 1
        else:
            docs.add(sha)
        rows.append({"id":uid,"external":use["external"],"locator":use.get("source_locator"),
                     "material":kind,"text_available":kind in TEXT_MATERIALS,"sha256":sha})
    return {"stage":"recorded" if official else "collected","rows":rows,"documents":len(docs), **({"skipped":missing} if missing else {}),
            "assessment":False,"abstract_count":sum(row["material"]=="abstract" for row in rows)}
