"""Short author view of open source obligations. This file runs only in the writer's copy."""
import json
from pathlib import Path
import subprocess


GUIDE = """Use the prepared list of actual missing bindings. From this directory run
python3 mpv_finish.py for counts, python3 mpv_finish.py G3 N2 S1 for selected claims, or in a script:
from mpv_finish import Finish
b=Finish() # only where reopened_choices is provided use Finish(2,4) for explicitly reviewed choices
print(b.remaining()) # missing names only, no inference of mathematical adequacy
print(b.open_premises('N2')) # unresolved uses grouped by premise, optionally filtered by node, goal or premise
print(b.show(*b.remaining()["goal_names"])) # exact open goals, source positions, permitted inputs
b.node(2,"Qualified.statement", proof="Qualified.proof") # N2, omit proof for a definition
b.goal(3,"Qualified.local") # G3, or proof=None for a target, proof="Separate.name" for a proof
b.premise(4,"Qualified.fact", goals=[3]) # P4 for G3, only with a valid proof in that context
b.step(1,"Qualified.proof","unique fragment","exact mathematical correspondence") # S1
b.save() # formal work writes candidate.json and runs preflight. Provisional work writes working-statements.json
Use new symbols in fully qualified form. Revisions to existing proof locations and unresolved findings
still require explicit work. An empty list here is NOT approval. Use the full candidate for repairs,
refutations or conditional results. Preserve the required module checks and compiled dependency audit."""


def premise_groups(plan, uses, selected=()):
    """List only actual open occurrences. Selection cannot turn hints into bindings."""
    goals = {g["key"]:g for g in plan["goals"]}
    premises = {p["key"]:p for p in plan["premises"]}
    chosen = set(selected)
    known = goals.keys() | premises.keys() | {n["key"] for n in plan["nodes"]}
    if chosen - known:
        raise ValueError("Use assigned N, G or P keys for a premise lookup.")
    groups = {}
    for alias, goal in uses:
        g, p = goals[goal], premises[alias]
        if alias not in g["premises"] or goal not in p["uses"]:
            raise ValueError("The local premise use is not in both assignment indexes.")
        if chosen and not chosen.intersection((alias, goal, g["owner"])):
            continue
        row = groups.setdefault(alias,{"premise":alias,"id":p["id"],"kind":p["kind"],"at":p["at"],
                                       "claim":p["claim"],"depends":p["dependencies"],"uses":[]})
        row["uses"].append({"goal":goal,"owner":g["owner"],"permitted":g["allowed_dependencies"],
                            "other_inputs":[a for a in g["premises"] if a != alias]})
    return list(groups.values())


def finish_class():
    # Import the copied stdlib-only writer tool, never the controller.
    from mpv_bind import Bind

    class Finish(Bind):
        def __init__(self, *choices):
            super().__init__()
            self.base = self.plan["completion"]
            self.provisional = self.base["provisional"]
            if self.provisional:
                if choices:
                    from mpv_resume import working
                    packet = working(*choices)
                else:
                    packet = self._read("continued-index.json")
                if packet["inventory_sha256"] != self.base["inventory"]:
                    raise ValueError("The working registry changed.")
                self.index = packet["candidate"]
            elif choices:
                from mpv_resume import pick
                self.index = pick(*choices)
            else:
                self.index = self._read("lean-index-template.json")
            if not self.provisional and self.index.get("base_sha256") != self.base["template"]:
                raise ValueError("Use the exact template in this assignment.")

        def _read(self, filename):
            return json.loads((self.root / filename).read_text(encoding="utf-8"))

        def show(self, *keys):
            rows = {q["key"]:q for group in ("nodes","goals","steps","premises") for q in self.plan[group]}
            return [rows[k] for k in keys]

        def _existing(self):
            if not hasattr(self, "_evidence"):
                self._evidence = self._read("existing-evidence.json")
            packet = self._evidence
            if packet["basis"] != self.plan["basis_sha256"] or packet["acceptance_inherited"] is not False:
                raise ValueError("The existing declaration index belongs to a different assignment.")
            return packet

        def existing(self, *keys):
            if not keys or any(k not in self.ids for k in keys):
                raise ValueError("Select assigned node, goal or step keys.")
            packet = self._existing()
            return {k:{name:packet["declarations"][name] for name in packet["suggestions"].get(k,())}
                    for k in keys}

        def use_markers(self, *keys):
            markers = self._existing()["markers"]
            pending = set(self.remaining()["statements"])
            if not keys or len(set(keys)) != len(keys) or not set(keys) <= pending.intersection(markers):
                raise ValueError("Choose distinct, open node keys with exact existing markers.")
            for key in keys:
                self._set("nodes", self.ids[key], markers[key])

        def reuse_goals(self, selections):
            """An explicit one-to-one choice per open obligation. No generated verdicts."""
            rows = self._existing()["declarations"]
            remaining = self.remaining()
            fixed = set(self.plan.get("proof_targets", {}))
            pending = set(remaining["goal_names"]) | (fixed & set(remaining["goal_proofs"]))
            picked = {}
            for key, name in selections:
                key = self._key("G",key)
                if key not in pending or name not in rows or rows[name]["proof"] is not True:
                    raise ValueError(f"Use an open goal and a compiled proof, got {key} / {name}.")
                pending.remove(key)
                picked[key] = name
            if not picked:
                raise ValueError("Choose at least one open goal.")
            for key, name in picked.items():
                if key in fixed:
                    self._set("goals", self.ids[key], {"statement":self.plan["proof_targets"][key],"proof":name})
                else:
                    self._set("goals", self.ids[key], {"proved":name})

        def remaining(self):
            def proof(value):
                return isinstance(value,dict) and (value.get("proved") or value.get("proof"))
            nodes, goals = self.index["nodes"], self.index["goals"]
            steps = {(row["node"],row["step"]) for row in self.index["steps"]}
            pairs = {(row["premise"],goal) for row in self.index["premises"]
                     for goal in ([None] if row["goals"]=="all_assigned_uses" else row["goals"])}
            def unset(keys, selected, *, need_proof=False):
                return [k for k in self.base[keys] if self.ids[k] not in selected
                        or need_proof and not proof(selected[self.ids[k]])]
            return {"statements":unset("statements",nodes),
                    "node_proofs":unset("node_proofs",nodes,need_proof=True),
                    "construction_objects":[k for k in self.base["construction_objects"]
                        if not isinstance(nodes.get(self.ids[k]),dict) or not nodes[self.ids[k]].get("construction")],
                    "goal_names":unset("goal_names",goals),
                    "goal_proofs":unset("goal_proofs",goals,need_proof=True),
                    "steps":[k for k in self.base["steps"] if (self.owners[k],self.ids[k]) not in steps],
                    "premise_uses":[[p,g] for p,g in self.base["premise_uses"]
                        if (self.ids[p],self.ids[g]) not in pairs and (self.ids[p],None) not in pairs]}

        def prove_goal(self, i, proof):
            key = self._key("G", i)
            target = self.plan.get("proof_targets", {}).get(key)
            if not target or not isinstance(proof,str) or not proof.strip():
                raise ValueError("Use a pending checked goal and a nonempty proof name.")
            self._set("goals", self.ids[key], {"statement":target, "proof":self._name(proof)})

        def open_premises(self, *keys):
            return premise_groups(self.plan, self.remaining()["premise_uses"], keys)

        def _set(self, field, key, value):
            if field == "goals" and self.plan.get("proof_targets"):
                supplied = value if isinstance(value,str) else value.get("proved",value.get("statement"))
                for alias, expected in self.plan["proof_targets"].items():
                    if self.ids[alias] == key and supplied != expected:
                        raise ValueError(f"Frozen {alias} requires {expected}. Use b.prove_goal('{alias}', 'Your.proof').")
            if self.provisional and key in self.index[field]:
                previous = self.index[field][key]
                # Allow adding a missing proof to a pending proposition. No
                # change to an earlier proof or a conditional result is implicit.
                old = previous if isinstance(previous,str) else previous.get("statement")
                new = value if isinstance(value,str) else value.get("proved",value.get("statement"))
                if (old and new == old and isinstance(value,dict) and
                        (isinstance(previous,str) or (not previous.get("proof") and
                         previous.get("construction")==value.get("construction")))):
                    self.index[field][key] = value
                    return
            super()._set(field,key,value)

        def returned(self, node=None):
            focus = self._read("repair-focus.json")
            if self.provisional or focus["basis_sha256"] != self.plan["basis_sha256"]:
                raise ValueError("Return packet belongs to a different assignment.")
            if node is None:
                return focus
            assignments = focus["nodes"][node]
            chosen = self.show(node, *assignments["goals"], *assignments["steps"], *assignments["premises"])
            owner = chosen[0]["id"]
            goals = {g["id"] for g in self.plan["goals"] if g["owner"] == node}
            data = self._read("candidate-template.json")
            fields = {key:[r for r in data.get(key, []) if r.get("node")==owner or r.get("id") in goals]
                      for key in ("mappings","proof_steps","local_goals","local_checks","local_contexts")}
            return {"aliases": chosen, "previous": fields,
                    "questions":[q for q in focus["questions"] if q["key"] in assignments["questions"]]}

        def save(self, *, preflight=True, compiled=False, proof_answers=None):
            if self.provisional:
                packet = {"inventory_sha256":self.base["inventory"], "candidate":self.index}
                name = "working-statements.json"
            else:
                packet = dict(self.index)
                name = "candidate.json"
            if proof_answers is not None:
                focus = self.returned()
                if (not isinstance(proof_answers,dict) or not proof_answers
                        or set(proof_answers) != {q["key"] for q in focus["questions"]}
                        or any(not isinstance(v,str) or not v.strip() for v in proof_answers.values())):
                    raise ValueError("Answer each return key once or omit proof_answers for a separate proof turn.")
                packet["return_response"] = {"history_sha256":focus["history_sha256"], "answers":proof_answers}
            (self.root/name).write_text(json.dumps(packet,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
            if compiled or (preflight and not self.provisional):
                field = "lean_dependency_preflight" if compiled else "lean_candidate_preflight"
                cmd = self._read("request.json")[field]["command"]
                subprocess.run([*cmd,name], cwd=self.root, check=True)
            return name

        def build(self, file=None):
            raise ValueError("Use the registered incremental_lean_check. This is not a branch workspace.")

        try_append = build

    return Finish


if __name__ in {"mpv_finish", "__main__"}:
    Finish = finish_class()
if __name__ == "__main__":
    import sys
    b = Finish()
    report = (b.open_premises(*sys.argv[2:]) if sys.argv[1:2] == ['--open-premises']
              else b.show(*sys.argv[1:]) if sys.argv[1:]
              else {key:len(value) for key,value in b.remaining().items()})
    print(json.dumps(report, ensure_ascii=False))
