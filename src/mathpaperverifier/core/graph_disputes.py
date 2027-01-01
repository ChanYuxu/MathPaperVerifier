"""Resolve checklist subjects to frozen locations, without deciding their merits."""
from collections import defaultdict

from .contracts import require
from .obligations import PASSAGE_REVIEW, passage_review_rows
from .policy import data, payload_path
from .source import passage_identity


class GraphSubjects:
    def __init__(self, inputs, review):
        self.root = payload_path(inputs, "intake", data(inputs, "intake")["view"])
        census = data(inputs, "independent_inventory")
        checked = data(inputs, "inventory_checks")
        self.nodes = {n["id"]: n for n in data(inputs, "inventory")["nodes"]}
        self.sections = {s["id"]: s["source"] for s in census["sections"]}
        self.passages = passage_review_rows(checked)
        self.registered = {r["node"] + "/" + r["candidate"]["id"]: r for r in checked["cross_references"]}
        self.targets = defaultdict(set)
        for row in self.registered.values():
            c = row["candidate"]
            self.targets[c["source"]["file"], c["start_offset"], c["end_offset"]].add(c["target"])
        self.references = {f"census-reference:{i}": r for i, r in enumerate(census.get("references", []), 1)}
        self.locations = {}
        self.observed, self.parents = {}, {}
        self.children = defaultdict(list)
        for node in census["nodes"]:
            root = node["id"]
            self.observed[root] = node["source"]
            for kind, field in (("clause", "clauses"), ("risk", "risks"), ("step", "proof_steps")):
                for entry in node[field]:
                    key = root + "/" + kind + ":" + entry["id"]
                    self.parents[key] = root
                    self.children[root].append(key)
                    self.observed[key] = entry["source"]
        self.owners = {row["observed"]: row["node"] for row in review["matches"]}
        require(len(self.owners) == len(review["matches"]) and self.owners.keys() == self.observed.keys(),
                "Adjudication requires one current match for every census observation.")

    def location(self, span):
        offsets = span.get("offsets") or {}
        key = (span["file"], span["start_line"], span["end_line"], span["excerpt"],
               offsets.get("start"), offsets.get("end"))
        if key not in self.locations:
            self.locations[key] = passage_identity(span, self.root)
        return self.locations[key]

    def overlaps(self, left, right):
        a, start, end = self.location(left)
        b, first, last = self.location(right)
        return a == b and start < last and first < end

    def describe(self, item, aspect):
        info = {"item": item, "aspect": aspect}
        if item in self.registered:
            row = self.registered[item]
            info["owner"] = row["node"]
            ref = row["candidate"]
        elif item in self.references:
            ref = self.references[item]
        else:
            key = item.removeprefix("census:")
            info["owner"] = self.owners.get(key) or self.owners.get(self.parents.get(key))
            ref = {"source": self.observed.get(key) or self.sections.get(item.removeprefix("census-section:"))}
        if ref.get("target"):
            info["target"] = ref["target"]
        if span := ref.get("source"):
            info.update(file=span["file"], lines=[span["start_line"], span["end_line"]])
        return info

    def same_reference(self, row, finding):
        c = row["candidate"]
        grouped = len(self.targets[c["source"]["file"], c["start_offset"], c["end_offset"]]) > 1
        return (row["node"] == finding["node"]
                and (not grouped or bool(finding.get("use")))
                and (not finding.get("use") or finding["use"] == row["resolution"].get("use"))
                and self.overlaps(row["candidate"]["source"], finding["source"]))

    def covers(self, item, aspect, finding):
        node, span = finding["node"], finding.get("source")
        if node not in self.nodes or not span:
            return False
        self.location(span)
        if aspect in ("inventory", "dependencies"):
            return node == item
        if aspect == PASSAGE_REVIEW:
            row = self.passages.get(item)
            return bool(row and self.overlaps(row["source"], span) and any(
                node == use["node"] and (not finding.get("step") or use["step"] == finding["step"])
                for use in row["uses"]))
        if aspect == "dependency_role":
            if item in self.registered:
                row = self.registered[item]
                return self.same_reference(row, finding)
            observed = self.references.get(item)
            if not observed:
                return False
            file, first, last = self.location(observed["source"])
            linked = [r for r in self.registered.values() if r["candidate"]["target"] == observed["target"]
                      and r["candidate"]["source"]["file"] == file
                      and first <= r["candidate"]["start_offset"] < r["candidate"]["end_offset"] <= last]
            return len({r["candidate"]["id"] for r in linked}) == 1 and any(
                self.same_reference(r, finding) for r in linked)
        if aspect != "coverage":
            return False
        if item == "task_scope":
            return finding.get("kind") == "inventory" and finding.get("scope") == "source"
        if item.startswith("census-section:"):
            section = self.sections.get(item.removeprefix("census-section:"))
            return bool(section and self.overlaps(section, span))
        key = item.removeprefix("census:")
        if key not in self.observed:
            return False
        # A missing check can have no direct match. Only its own parent at
        # the exact disputed occurrence may then own the defect.
        owner = self.owners[key] or self.owners.get(self.parents.get(key))
        if node == owner and self.overlaps(self.observed[key], span):
            return True
        # An overview can name a roadmap while individual clauses are in
        # the actual theorem. Do not transfer a defect between siblings.
        return any(self.owners[child] == node and self.overlaps(self.observed[child], span)
                   for child in self.children.get(key, ()))
