"""Lossless, single-assignment reading for the independent history reviewer."""
from ..core.contracts import canonical, digest, require
from .review_transport import checklist

FILE = "assigned-history.json"


def restore(book):
    """Recover every row, claim, exact file descriptor and prior document pointer."""
    shared, units = {}, {}
    def lookup(key,n):
        require(type(n) is int and 1<=n<=len(book[key]),"Invalid historical evidence index.")
        return book[key][n-1]
    def reference(number):
        row = lookup("records",number)
        key = row["kind"] + "/" + row["value"]["id"] + "/" + digest(row["value"])
        shared[key] = row["value"]
        return {"shared_evidence": key}

    rows = []
    for unit in book["uses"]:
        evidence = dict(unit["assessment"])
        for key in ("prior", "author_claim"):
            if key in evidence:
                evidence[key] = reference(evidence[key])
        evidence["files"] = {name:lookup("documents",n) for name,n in unit["locations"].items()}
        pairs = [[unit["item"],aspect] for aspect, _ in unit["checks"]]
        rows.extend(dict(id=i,item=unit["item"],aspect=a) for a,i in unit["checks"])
        require(unit["item"] not in units, "Duplicate historical use.")
        units[unit["item"]] = dict(rows=pairs, nodes=unit["nodes"], evidence=evidence)
    require(digest(sorted(rows, key=lambda r:r["id"])) == book["checklist_sha256"],
            "Historical checklist changed in the reading copy.")
    return {**book["assignment"], "units": units, "shared_evidence": shared}


def reading(packet):
    """Number document descriptors once per shard. Never combine mathematical uses."""
    if packet.get("part")!="literature" or not packet["units"]:
        return None
    units, shared = packet["units"], packet["shared_evidence"]
    index = checklist({tuple(p) for v in units.values() for p in v["rows"]})
    ids = {(r["item"],r["aspect"]):r["id"] for r in index["rows"]}
    docs, records, uses = {}, {}, []
    for item, unit in sorted(units.items()):
        e = dict(unit["evidence"])
        if "files" not in e or not all(i==item for i,_ in unit["rows"]):
            return None
        paths = {}
        for role, document in e.pop("files").items():
            paths[role] = docs.setdefault(canonical(document), (len(docs)+1,document))[0]
        for field in ("prior","author_claim"):
            if field in e:
                key = e[field].get("shared_evidence") if isinstance(e[field],dict) else None
                if key not in shared:
                    return None
                e[field] = records.setdefault(key, (len(records)+1,dict(kind=field,value=shared[key])))[0]
        uses.append(dict(item=item, nodes=unit["nodes"], assessment=e, locations=paths,
                         checks=[[a, ids[i,a]] for i,a in unit["rows"]]))
    book = dict(assignment={k:v for k,v in packet.items() if k not in ("units","shared_evidence")},
                checklist_sha256=index["sha256"], uses=uses, documents=[v for _,v in docs.values()],
                records=[v for _,v in records.values()],
                guide="locations use 1-based documents. prior and author_claim use 1-based records. "
                      "checks are [aspect, ID]. Inspect each printed passage and decide each use separately.")
    if digest(restore(book)) != digest(packet) or len(canonical(book)) >= len(canonical(packet)):
        return None
    return book
