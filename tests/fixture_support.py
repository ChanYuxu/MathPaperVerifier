from pathlib import Path

PAPER = """\\documentclass{article}
\\begin{definition} An admissible number equals itself. \\end{definition}
\\begin{theorem} Every natural number is admissible. \\end{theorem}
\\begin{proof} Apply reflexivity. \\end{proof}
"""


def span(line):
    return {"file": "paper.tex", "start_line": line, "end_line": line, "excerpt": PAPER.splitlines()[line-1]}


def inventory():
    value = {"nodes": [
        {"id": "D", "kind": "definition", "label": "Definition 1", "main_result": False, "source": span(2),
         "statement_dependencies": [], "proof_dependencies": [], "proof_steps": [], "required_checks": []},
        {"id": "T", "kind": "theorem", "label": "Theorem 2", "main_result": True, "source": span(3),
         "statement_dependencies": ["D"], "proof_dependencies": ["D"],
         "proof_steps": [{"id": "s1", "source": span(4), "claim": "Use reflexivity.", "premises": []}],
         "required_checks": [{"id": "local:reflexivity", "kind": "proof_step", "claim": "Reflexivity is available.", "source": span(4)}]}],
        "citation_uses": [], "contributions": [{"id": "C", "nodes": ["T"], "claim": "Synthetic theorem only.", "source": span(3)}], "excluded": []}
    value.update(external_results=[], materials=[], premises=[], references=[], problems=[], scope_resolution=[],
                 sections=[{"id": "1", "ordinal": 1, "title": "Unsectioned synthetic source", "level": "document", "source": span(1)}])
    for index, node in enumerate(value["nodes"], 1):
        node.update(origin="numbered", printed_number=str(index), tex_label=None, supplement_number=None,
                    ordinal=index, section="1", proof_section=None, scope_role="target", parent_item=None, sources=[], proof_source=span(4) if node["id"] == "T" else None,
                    pdf_location=None, proof_pdf_location=None, context_dependencies=[],
                    clauses=[{"id": node["id"] + ":claim", "claim": node["label"], "source": node["source"], "check": None}], risks=[])
        for check in node["required_checks"]:
            check.update(step="s1", allowed_dependencies=["D"])
    for contribution in value["contributions"]:
        contribution.update(kind="result", problems=[])
    return value


def review(role):
    if role == "graph_review":
        pairs = [(nid, aspect) for nid in ("D", "T") for aspect in ("inventory", "dependencies")]
        pairs += [("census:" + nid, "coverage") for nid in ("D", "T")]
        pairs.append(("task_scope", "coverage"))
    elif role == "statement_review":
        pairs = [(nid, aspect) for nid in ("D", "T") for aspect in ("direct", "round_trip")]
    elif role == "proof_review":
        pairs = [("T", "original_proof"), ("T", "proof_route"), ("T/s1", "original_step")]
    else:
        pairs = [("D", "final"), ("T", "final"), ("C", "contribution")]
    return {"verdict": "passed", "checks": [{"item": nid, "aspect": aspect, "decision": "consistent", "reason": "Synthetic fixture, not mathematical review."} for nid, aspect in pairs],
            "matches": [{"observed": nid, "node": nid, "checks": [], "reason": "Synthetic mapping."} for nid in ("D", "T")] if role == "graph_review" else [],
            "findings": [], "proof_assessments": [{"node": "T", "original_proof": "valid", "route": "faithful", "reason": "Synthetic only."}] if role == "proof_review" else [],
            "repair_decisions": [], "reason": "No real independent review was performed."}


def project(role, request=None):
    request = request or {}
    options = request.get("task", {}).get("options", {})
    target = options.get("target_nodes")
    selected = target or ["D", "T"]
    if options.get("paper_batch") and request.get("worker_options", {}).get("section_files"):
        import json
        from copy import deepcopy
        source = request["inputs"]["inventory"]
        nodes = json.loads(Path(source["result_file"]).read_text())["data"]["nodes"]
        groups = {}
        for node in nodes:
            if node["id"] in selected:
                section = (node["proof_section"] or node["section"]) if role == "proofs" else node["section"]
                groups.setdefault(options["planned_files"][section], []).append(node["id"])
        parts = []
        for file, members in groups.items():
            child = deepcopy(request)
            child["task"]["options"].update(paper_batch=False, target_nodes=members, planned_file=file)
            parts.append(project(role, child))
        return {"project": "project", "modules": sorted({module for part in parts for module in part["modules"]}),
                **{key: [row for part in parts for row in part[key]] for key in
                   ("mappings", "local_checks", "local_goals", "local_contexts", "proof_steps", "repairs")}}
    root = Path("project"); root.mkdir(exist_ok=True)
    filename = options.get("planned_file", "PaperOrder/Section01.lean")
    path = root / filename; path.parent.mkdir(parents=True, exist_ok=True)
    code = path.read_text() if path.exists() else "-- merge-scratch: initial\n"
    if request.get('worker_options',{}).get('section_files') and filename != 'PaperOrder/Section01.lean' and 'import PaperOrder.Section01' not in code:
        code = 'import PaperOrder.Section01\n' + code
    if "D" in selected and "def admissible " not in code:
        wrong = request.get("worker_options", {}).get("wrong_definition_once") and role == "statements" and not request.get("previous_attempts")
        code += "def admissible (n : Nat) : Prop := " + ("False" if wrong else "n = n") + "\n"
    definition_goal = "D" in selected and request.get("worker_options", {}).get("definition_local_goal")
    if definition_goal and "def definitionGoal " not in code:
        code += "def definitionGoal : Prop := admissible 0\n"
    if definition_goal and role != "statements" and "theorem definitionCertificate " not in code:
        code += "theorem definitionCertificate : definitionGoal := by rfl\n"
    for nid in [item for item in selected if item in {"T", "U"}]:
        suffix = "U" if nid == "U" else ""
        if "def paperStatement" + suffix + " " not in code:
            code += f"def paperStatement{suffix} : Prop := ∀ n : Nat, admissible n\ndef stepGoal{suffix} : Prop := ∀ n : Nat, n = n\n"
        if role != "statements" and "theorem paperProof" + suffix + " " not in code:
            code += f"theorem paperProof{suffix} : paperStatement{suffix} := by\n  intro n; rfl\ntheorem stepCertificate{suffix} : stepGoal{suffix} := by intro n; rfl\n"
    if role == "proofs" and request.get("worker_options", {}).get("force_conflict_once") and target:
        code = code.replace("-- merge-scratch: initial", "-- merge-scratch: " + target[0])
    path.write_text(code)
    (root / "lean-toolchain").write_text("leanprover/lean4:v4.32.0\n")
    (root / "lakefile.toml").write_text('name = "fixture"\n[[lean_lib]]\nname = "Main"\n[[lean_lib]]\nname = "PaperOrder"\n')
    (root / "lake-manifest.json").write_text('{"version":"1.1.0","packagesDir":".lake/packages","packages":[],"name":"fixture","lakeDir":".lake"}\n')
    (root / "Main.lean").write_text("import PaperOrder\n")
    section_modules = ["PaperOrder." + file.stem for file in sorted((root / "PaperOrder").glob("Section*.lean"))]
    (root / "PaperOrder.lean").write_text("".join("import " + name + "\n" for name in section_modules))
    lines = code.splitlines()
    def line(prefix):
        return next(index for index, text in enumerate(lines, 1) if text.startswith(prefix))
    mappings = []
    if "D" in selected:
        mappings.append({"node": "D", "construction": None, "statement": "admissible", "proof": None, "status": "defined", "file": filename,
                         "start_line": line("def admissible "), "end_line": line("def admissible "), "conditional_goal": None, "conditional_proof": None, "conditional_parameters": []})
    for nid in [item for item in selected if item in {"T", "U"}]:
        suffix = "U" if nid == "U" else ""
        mappings.append({"node": nid, "construction": None, "statement": "paperStatement" + suffix, "proof": None if role == "statements" else "paperProof" + suffix,
                         "status": "pending" if role == "statements" else "proved", "file": filename,
                         "start_line": line("def paperStatement" + suffix + " "), "end_line": line("def paperStatement" + suffix + " "), "conditional_goal": None, "conditional_proof": None, "conditional_parameters": []})
    goals = [{"id": "local:reflexivity" + ("-U" if nid == "U" else ""), "goal": "stepGoal" + ("U" if nid == "U" else "")} for nid in selected if nid in {"T", "U"}]
    if definition_goal:
        goals.append({"id": "local:def-instance", "goal": "definitionGoal"})
    certificates = {"def-instance": "definitionCertificate", "reflexivity": "stepCertificate", "reflexivity-U": "stepCertificateU"}
    return {"project": "project", "modules": ["Main", "PaperOrder", *section_modules], "mappings": mappings,
            "local_checks": [] if role == "statements" else [{**row, "proof": certificates[row["id"].split(":", 1)[1]], "outcome": "proved"} for row in goals],
            "local_goals": goals, "repairs": [], "local_contexts": [{"id": row["id"], "premises": []} for row in goals],
            "proof_steps": [] if role == "statements" else [{"node": nid, "step": "s1", "file": filename,
                "start_line": line("theorem paperProof" + ("U" if nid == "U" else "") + " "),
                "end_line": line("theorem paperProof" + ("U" if nid == "U" else "") + " ") + 1,
                "declarations": ["paperProof" + ("U" if nid == "U" else "")], "explanation": "Reflexivity."} for nid in selected if nid in {"T", "U"}],
            **({"uses": []} if role == "citations" else {})}


PARALLEL_PAPER = PAPER + "\\begin{theorem} Another natural-number conclusion. \\end{theorem}\n\\begin{proof} Apply reflexivity. \\end{proof}\n"


def parallel_inventory():
    from copy import deepcopy
    value = inventory(); node = deepcopy(value["nodes"][1])
    def local_span(line):
        return {"file": "paper.tex", "start_line": line, "end_line": line, "excerpt": PARALLEL_PAPER.splitlines()[line-1]}
    node.update(id="U", label="Theorem 3", printed_number="3", ordinal=3, source=local_span(5), proof_source=local_span(6))
    node["clauses"] = [{"id": "U:claim", "claim": "Another source conclusion", "source": local_span(5), "check": None}]
    node["proof_steps"] = [{**node["proof_steps"][0], "source": local_span(6)}]
    node["required_checks"] = [{**node["required_checks"][0], "id": "local:reflexivity-U", "source": local_span(6)}]
    value["nodes"].append(node); value["contributions"][0]["nodes"].append("U")
    return value
