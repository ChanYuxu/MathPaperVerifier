"""Worker-side shorthand for explicit choices on one immutable assignment.

The controller separately validates the JSON and reads the Lean declarations.
"""
import json
from pathlib import Path
import subprocess


USAGE = """Use the short aliases in evidence-plan.json. They are local to this scope.
Write a Python script in this directory and import the supplied helper:
from mpv_bind import Bind
b=Bind()
print(b.warnings()) # background Lean findings for the lead markers if ready. Never wait for this
print(b.paths("Qualified.helper")) # lead proof dependencies before choosing a lemma or a step fragment
print(b.conflicts()) # check the actual route to selected steps, witnesses and forbidden conclusions
b.build() # check the editable module while the index is incomplete. Successful modules can be reused
b.use("N3","G2","S3") # explicitly reselect ONLY the precise lead_selection rows you verified, one per key
b.node(1,"Qualified.statement",proof=None,witness=None) # N1, definition or separate proposition
b.theorem(2,"Qualified.thm") # N2, same theorem for target and proof
b.goal(3,"Qualified.lemma") # G3, actual proved lemma. Use proof=None for only the target, or a separate name
b.premise(4,"Qualified.premiseLemma",goals=[3]) # P4, named established fact. goals="all" means all mapped uses
b.step(5,"Qualified.owner","exact unique Lean fragment","specific explanation",through=None,used=()) # S5
b.lines(6,"Qualified.owner",40,45,"Explain this exact span") # S6, inclusive absolute lines of a lead declaration
For repeated code choose b.lines or pass at_line=the absolute first line to b.step, including for new lemmas.
print(b.conflicts()) # instant feedback on proposed certificate paths and construction witnesses
b.save("What is covered and any unbound, misplaced or doubtful obligations.") # preflight incl. Lean by default
If a section must return needs_revision, list unaffected node aliases only after checking their entire
statement and all local targets. Example b.save("Explain remaining issues.", ready=["N2","N3"],
reason="Why these two statements are independent of the issue."). This permits early compiler and
reader checks only. Omit ready when the issue may affect all assigned nodes.
See lead-symbols.json for unique names, files, kinds and inclusive ranges. A name with no dots may abbreviate an
unambiguous lead declaration. Give new lemmas fully qualified names. Use compiled=False for a quick structural pass,
then use the default to check declarations and local types. Inspect every reported error. Never clear a mathematical
obligation by pointing to an unrelated fact. The final graph, independent checks and full build are separate.
Choose numbers from the plan. Do not copy example numbers. No alias assigns a mathematical truth value.
Treat the lead paths as provisional. For local goals, never use the mapped conclusion itself, its aliases, or
a helper proved from it. A certificate with a restricted context also cannot depend on an unavailable
mapped result. Prove the local fact from its own inputs or use an appropriate earlier independent lemma.
For representative cases, check each claim in the indicated structure. A predicate about a base object
may not hold for its image. Prove the required transport or check it directly in the target.
For a construction, b.node needs both a proposition specifying it and witness=the actual object. Use step
fragments only in the conclusion proof or helpers it really calls. An unused companion proof cannot show its route.
Provide each explicit selection once. Check every assigned node, goal, step and non-hypothesis premise. Prefer
precise existing lemmas and tactic fragments. The proof of a local target must have its exact type. The step
owner is the qualified declaration containing that fragment. The step fragment can also refer to a helper
actually used by the proof. Include only real code. The planned statement and proof files may differ.
Append a self-contained namespace with explicit opens and options. Prefer b.save() once ready or b.build() while
writing the index. Both check the full file and can seed later checks. Skip a separate build just before save.
Optional b.try_append() is only for a small experiment against a costly original module. It imports the immutable
original, sees no private names or local notation, stops after 45s, and its products cannot be reused. For multiple
files specify b.build("PaperOrder/SectionNN.lean"). While checking, work on the index or inspect the
manuscript. Avoid rewriting a file being checked. Always finish with b.save() for compiled evidence checks.
Your copy is isolated. Do not edit the parent or other branches.
Report a complete work packet with any valid partial bindings and precisely stated gaps. Only the controller
can certify coverage. Inspect shared_targets_outside_proof separately: check each printed clause against
the selected target's exact type. A combined result may conceal a separate intermediate calculation.
Inspect the listed helpers used by the root before deciding. Leave open judgments to independent review."""


class Bind:
    def __init__(self):
        self.root = Path(__file__).resolve().parent
        self.plan = json.loads((self.root / "evidence-plan.json").read_text())
        self.symbols = json.loads((self.root / "lead-symbols.json").read_text())
        self.suffixes = {}
        for full in self.symbols:
            self.suffixes.setdefault(full.split(".")[-1], []).append(full)
        self.ids = {row["key"]: row["id"] for k in ("nodes", "goals", "steps", "premises") for row in self.plan[k]}
        self.index = dict(schema="mpv-lean-index/1", nodes={}, goals={}, steps=[], premises=[])
        self.owners = {item["key"]: self.ids[item["owner"]] for item in self.plan["steps"]}

    def _key(self, kind, i):
        key = kind + str(i) if type(i) is int else i
        if not isinstance(key, str) or not key.startswith(kind) or key not in self.ids:
            raise ValueError(f"Expected an assigned {kind} number, got {i}.")
        return key

    def _set(self, field, key, value):
        if key in self.index[field]:
            raise ValueError(f"Repeated {field} binding for {key}.")
        self.index[field][key] = value

    def _name(self, name):
        if not name or "." in name:
            return name
        matches = self.suffixes.get(name, [])
        if len(matches) > 1:
            raise ValueError("Use the full name. Ambiguous declaration: " + name)
        return matches[0] if matches else name

    def warnings(self):
        """A lead-marker warning never describes a revised or accepted proof."""
        name = "hints-" + self.plan["basis_sha256"] + ".json"
        path = self.root.parent / ".runtime" / "initial" / name
        if not path.is_file():
            return "No prior compiler feedback available. Continue with your own checks."
        report = json.loads(path.read_text(encoding="utf-8"))
        if report.get("basis_sha256") != self.plan["basis_sha256"] or report.get("advisory_only") is not True:
            raise ValueError("Feedback belongs to a different proposal.")
        return report["warnings"]

    def _lead_paths(self):
        path = self.root.parent / ".runtime" / "initial" / "lead-paths.json"
        if not path.is_file():
            return {"declarations": {}, "selections": {}}
        report = json.loads(path.read_text(encoding="utf-8"))
        if (not report.get("lean_sha256") or report["lean_sha256"] != self.plan["basis"]["lean_sha256"]
                or report.get("advisory_only") is not True):
            raise ValueError("Dependency hints are for a different draft.")
        return report

    def paths(self, *names):
        """Show the actual upstream helpers in the initial lead build, before any append."""
        graph = self._lead_paths()["declarations"]
        result = {}
        for name in names:
            full = self._name(name)
            if full not in graph:
                result[full] = None
                continue
            queue, seen = [full], {full}
            for current in queue:
                for dep in graph.get(current, []):
                    if dep not in seen:
                        queue.append(dep)
                        seen.add(dep)
            result[full] = [n for n in queue[1:] if n in self.symbols]
        return result

    def conflicts(self):
        """Fast navigation only. Newly appended code needs the real compiled check."""
        hints = self._lead_paths()
        graph = hints["declarations"]
        selected = dict(hints["selections"])
        def proof(row):
            return (row.get("proved") or row.get("proof")) if isinstance(row, dict) else None
        warnings = []
        for node in self.plan["nodes"]:
            nid = node["id"]
            row = self.index["nodes"].get(nid)
            if row is None:
                continue
            selected[nid] = proof(row)
            if node["kind"] == "construction" and (not isinstance(row, dict) or
                    not row.get("construction") or row.get("statement") == row.get("construction")):
                warnings.append({"item": node["key"], "missing": "distinct specification and witness"})
            elif node["kind"] == "construction":
                roots = {row.get("statement") or row.get("proved"), proof(row)} - {None}
                witness = row["construction"]
                if (roots and roots <= graph.keys() and
                        not any(witness in self._reachable(graph, root) for root in roots)):
                    warnings.append({"item":node["key"], "unreached_witness":witness, "roots":sorted(roots)})
        step_keys = {(self.ids[row["owner"]],row["id"]):row["key"] for row in self.plan["steps"]}
        reachable = {}
        for step in self.index["steps"]:
            root = selected.get(step["node"])
            if root not in graph:
                continue
            if root not in reachable:
                reachable[root] = self._reachable(graph,root)
            used = set(step.get("declarations", ()))
            if step.get("owner"):
                used.add(step["owner"])
            if missed := used - reachable[root]:
                warnings.append({"item":step_keys.get((step["node"],step["step"]),step["step"]),
                                 "proof_root":root, "outside_lead_proof":sorted(missed)})
        for goal in self.plan["goals"]:
            name = proof(self.index["goals"].get(goal["id"]))
            allowed = set(goal["allowed_dependencies"])
            if not name or (not allowed and goal["kind"] != "proof_step"):
                continue
            own = self.ids[goal["owner"]]
            restricted = {n: d for n, d in selected.items() if d and (n == own or n not in allowed)}
            # Stop at permitted interfaces, but always check for a return to
            # the owner's proof. The compiler also checks type dependencies.
            boundaries = {d for n,d in selected.items() if n in allowed} - set(restricted.values())
            for forbidden, stops in ((set(restricted.values()), boundaries), ({selected.get(own)}, set())):
                queue, seen = [[name]], {name}
                for path in queue:
                    end = path[-1]
                    if end in forbidden:
                        warnings.append({"item": goal["key"], "lead_path": path, "compare": sorted(
                            n for n,d in restricted.items() if d == end)})
                        break
                    if end not in stops:
                        for dep in graph.get(end, []):
                            if dep not in seen:
                                queue.append([*path, dep])
                                seen.add(dep)
                else:
                    continue
                break
        return warnings

    @staticmethod
    def _reachable(graph, root):
        pending, seen = [root], {root}
        while pending:
            for dep in graph.get(pending.pop(), ()):
                if dep not in seen:
                    pending.append(dep)
                    seen.add(dep)
        return seen

    def use(self, *keys):
        rows = {r["key"]: (field, r) for field in ("nodes", "goals", "steps") for r in self.plan[field]}
        if not keys or len(set(keys)) != len(keys):
            raise ValueError("Reselect each checked lead binding by its exact alias, once.")
        for key in keys:
            if key not in rows or "lead_selection" not in rows[key][1]:
                raise ValueError("No unique lead binding offered for " + str(key))
            field, row = rows[key]
            offered = row["lead_selection"]
            if field == "steps":
                if self.symbols.get(offered["owner"], {}).get("file") != offered["file"]:
                    raise ValueError("Mismatched step declaration for " + key)
                self.lines(key, offered["owner"], offered["start"], offered["end"], offered["reason"])
            else:
                self._set(field, row["id"], offered)

    def reconsider(self, *keys):
        """Choose only explicitly reconsidered records. All still face the ordinary preflight."""
        note = json.loads((self.root / "prior-section.json").read_text(encoding="utf-8"))
        if (not keys or len(keys) != len(set(keys)) or note["current_assignment"] != self.plan["basis_sha256"]
                or note["advisory_only"] is not True or note["acceptance_inherited"] is not False
                or note["explicit_selection_required"] is not True):
            raise ValueError("Choose distinct current aliases from this assignment.")
        pending = []
        for key in keys:
            item = note["options"].get(key)
            if item and item.get("field") == "premises":
                first, sep, last = key.partition("/")
                value = item["value"]
                goal = note["options"].get(last, {})
                if (not sep or first not in self.ids or last not in self.ids or not first.startswith("P")
                        or not last.startswith("G") or goal.get("field") != "goals"
                        or goal.get("owner") != item.get("owner")
                        or goal["id"] != self.ids[last]
                        or item["id"] != [self.ids[first], self.ids[last]]
                        or value["premise"] != self.ids[first] or value["goals"] != [self.ids[last]]
                        or [first,last] not in self.plan["completion"]["premise_uses"]
                        or self.index["goals"].get(self.ids[last]) != goal["value"]
                        or any(r["premise"] == self.ids[first] and (
                            r["goals"] == "all_assigned_uses" or self.ids[last] in r["goals"])
                            for r in self.index["premises"])):
                    raise ValueError("Choose the matching goal first and each earlier premise use just once.")
                pending.append(item)
                continue
            if not item or key not in self.ids:
                raise ValueError("No corresponding earlier binding for " + str(key))
            field, value = item["field"], item["value"]
            if field == "steps":
                pair = [self.owners[key], self.ids[key]]
                if (not key.startswith("S") or item["id"] != pair or [value["node"],value["step"]] != pair
                        or any([r["node"],r["step"]] == pair for r in self.index["steps"])):
                    raise ValueError("Changed or duplicate step.")
            elif (field not in ("nodes","goals") or not key.startswith("N" if field=="nodes" else "G")
                  or item["id"] != self.ids[key] or item["id"] in self.index[field]):
                raise ValueError("Changed or duplicate binding.")
            pending.append(item)
        for item in pending:
            if item["field"] in ("steps","premises"):
                self.index[item["field"]].append(item["value"])
            else:
                self._set(item["field"], item["id"], item["value"])

    def node(self, i, statement, *, proof=None, witness=None):
        value = dict(statement=self._name(statement))
        if proof is not None:
            value["proof"] = self._name(proof)
        if witness is not None:
            value["construction"] = self._name(witness)
            if value["construction"] == value["statement"]:
                raise ValueError("Supply the actual construction and a separate proposition specifying it.")
        self._set("nodes", self.ids[self._key("N", i)], value)

    def theorem(self, i, name):
        self.node(i, name, proof=name)

    def goal(self, i, name, *, proof=...):
        name = self._name(name)
        if proof is not ...:
            proof = self._name(proof)
        selected = name if proof is None else {"proved": name} if proof is ... else {"statement": name, "proof": proof}
        self._set("goals", self.ids[self._key("G", i)], selected)

    def premise(self, i, name, *, goals, proof=...):
        if goals != "all" and not isinstance(goals, (list, tuple)):
            raise ValueError("Supply a list of goal numbers or the string all.")
        self.index["premises"].append(dict(premise=self.ids[self._key("P", i)], proposition=self._name(name),
              proof=self._name(name if proof is ... else proof),
              goals="all_assigned_uses" if goals == "all" else [self.ids[self._key("G", n)] for n in goals]))

    def step(self, i, owner, fragment, explanation, *, through=None, used=(), at_line=None):
        key = self._key("S", i)
        if any((r["node"], r["step"]) == (self.owners[key], self.ids[key]) for r in self.index["steps"]):
            raise ValueError("Repeated step binding for " + key)
        record = dict(node=self.owners[key], step=self.ids[key], owner=self._name(owner), fragment=fragment, explanation=explanation)
        if at_line is not None:
            if type(at_line) is not int or at_line <= 0:
                raise ValueError("Use a positive absolute line number.")
            record["at_line"] = at_line
        if through is not None:
            record["through"] = through
        if used:
            if isinstance(used, str):
                raise ValueError("Supply a list of qualified declaration names for used.")
            record["declarations"] = [self._name(n) for n in used]
        self.index["steps"].append(record)

    def lines(self, i, owner, start, end, explanation, *, used=()):
        full = self._name(owner)
        row = self.symbols[full]
        if not row["start_line"] <= start <= end <= row["end_line"]:
            raise ValueError("The selected lines must be inside " + full)
        path = self.root / "project" / row["file"]
        raw = "\n".join(path.read_text(encoding="utf-8").splitlines()[start-1:end])
        text = raw.strip()
        if not text:
            raise ValueError("Empty Lean selection.")
        self.step(i, full, text, explanation, used=used, at_line=start + raw[:len(raw)-len(raw.lstrip())].count("\n"))

    def build(self, file=None):
        return self._run(file, "--module-only")

    def try_append(self, file=None):
        return self._run(file, "--append-only")

    def _run(self, file, mode):
        files = self.plan["editable"]
        if file is None and len(files) == 1:
            file = files[0]
        if file not in files:
            raise ValueError("Choose one editable file from " + str(files))
        request = json.loads((self.root / "request.json").read_text())
        return subprocess.run([*request["evidence_preflight"], file, mode], cwd=self.root, check=True)

    def save(self, guide, *, preflight=True, compiled=True, ready=None, reason=None):
        payload = dict(basis_sha256=self.plan["basis_sha256"], guide=guide, index=self.index)
        if ready is not None:
            payload["ready_for_checks"] = {"nodes":ready,"reason":reason}
        (self.root / "candidate.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        if preflight:
            if conflicts := self.conflicts():
                print(json.dumps({"provisional_binding_conflicts": conflicts}, ensure_ascii=False), flush=True)
            request = json.loads((self.root / "request.json").read_text())
            flags = ["--compiled-dependencies"] if compiled else []
            subprocess.run([*request["evidence_preflight"], "candidate.json", *flags], cwd=self.root, check=True)
