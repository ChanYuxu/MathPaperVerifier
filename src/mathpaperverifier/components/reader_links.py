"""Verify the reader's concrete links before a whole-report reviewer is dispatched."""
from ..core.contracts import digest, require, write_json
from ..core.files import inside


def check_links(root, mappings, steps, target, expected):
    expected = set(expected)
    require(len(mappings) == len(expected) and {row["node"] for row in mappings} == expected,
            "The reader needs exactly one current mapping per source item.")
    files, links = {}, []
    def locate(row, role, prefix=""):
        name = row[prefix + "file"]
        require(name.endswith(".lean"), "Reader target must be a Lean file.")
        if name not in files:
            files[name] = inside(root, name).read_text().splitlines()
        first, last = row[prefix + "start_line"], row[prefix + "end_line"]
        require(row["node"] in expected and 1 <= first <= last <= len(files[name]),
                "Invalid Lean reader location for " + row["node"] + " in " + name)
        lines = files[name][first-1:last]
        require(any(line.strip() for line in lines), "Empty Lean excerpt for " + row["node"])
        links.append({"node": row["node"], "role": role, "step": row.get("step"),
                      "file": name, "lines": [first, last], "excerpt_sha256": digest(lines)})
    for row in mappings:
        locate(row, "statement")
        if row.get("proof_file"):
            locate(row, "proof", "proof_")
    for row in steps:
        locate(row, "inference")
    receipt = {"nodes": len(mappings), "links": len(links), "files": len(files), "sha256": digest(links)}
    write_json(target, {**receipt, "locations": links})
    return receipt
