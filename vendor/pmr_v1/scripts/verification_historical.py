"""Run Lean comparisons against a separately built, source-only historical baseline."""
from datetime import date
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

import research as records
from lean_environment_audit import execute, pinned_tools, positive_seconds, source_snapshot
from verification_evidence import FrozenSources, check_proved, dictionary, need, text, trace
from verification_impact import names

KIND = "history-check"
RELATIONS = {"reduction": {"bridge"}, "strict_extension": {"bridge", "separation"}}
CONFIG = 'name = "pmr_history"\n[[lean_lib]]\nname = "History"\n'


def enabled(state):
    return "verification_historical.py" in state.get("rules", {}).get("files", {})


def files_for(sources, identifier):
    entry = sources.state["artifacts"].get(identifier, {})
    need(entry.get("kind") == "checkpoint", "Freeze the historical source kit as a checkpoint.")
    paths = set(entry["files"])
    need("lean-toolchain" in paths, "A historical kit needs a lean-toolchain pin.")
    paths.remove("lean-toolchain")
    need(paths and all(re.fullmatch(r"History(?:/[A-Za-z_][A-Za-z0-9_']*)*\.lean", path) for path in paths),
         "Supply only lean-toolchain and History Lean source modules; Lake config, packages and compiled outputs are forbidden.")
    return {path.removesuffix(".lean").replace("/", "."): path for path in sorted(paths)}


def comparison_spec(raw, sources, modules):
    spec = dictionary(raw, "Historical comparison specification")
    relation = spec.get("relation")
    need(relation in RELATIONS, "Specify reduction or strict_extension.")
    prior = names(spec.get("prior_modules"), "Historical result modules")
    background = names(spec.get("background_modules", []), "Historical background modules")
    need(prior and prior | background < modules.keys() and not prior & background,
         "Provide disjoint historical result and background modules, with separate comparison modules.")
    documents = {key: sources.span(spec.get(key))
                 for key in ("prior_source", "proof_source", "target_source", "date_source")}
    need(documents["target_source"]["artifact"] is None and documents["prior_source"]["artifact"] is not None
         and documents["proof_source"]["artifact"] is not None
         and documents["date_source"]["artifact"] is not None, "Freeze the historical result, proof and publication sources separately.")
    edition = text(spec.get("version"), "Historical edition")
    published = text(spec.get("date"), "Historical publication date")
    need(date.fromisoformat(published).isoformat() == published, "Use the date format YYYY-MM-DD.")
    targets = dictionary(spec.get("comparisons"), "Historical comparison targets")
    need(targets.keys() == RELATIONS[relation], "Missing or extra comparison roles for this historical relation.")
    pairs = {}
    for role, row in targets.items():
        item = dictionary(row, "Historical Lean target")
        pairs[role] = {key: text(item.get(key), f"{role} {key}") for key in ("goal", "proof")}
    need(len({item["goal"] for item in pairs.values()}) == len(pairs)
         and len({item["proof"] for item in pairs.values()}) == len(pairs),
         "Give distinct Lean goals and certificates to distinct comparison roles.")
    return {"relation": relation, "prior_modules": sorted(prior), "background_modules": sorted(background),
            "allowed_baseline_proofs": sorted(names(spec.get("allowed_baseline_proofs", []),
                                                    "Other allowed historical proof declarations")),
            "prior": text(spec.get("prior"), "Historical Lean result"), "version": edition, "date": published,
            "comparisons": pairs, **documents}


def stage(root, modules, sources, aid):
    for name in ["lean-toolchain", *modules]:
        data, _, _ = sources.file(name, aid)
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    (root / "lakefile.toml").write_text(CONFIG, encoding="utf-8")
    records.save(root / "lake-manifest.json", {"version": "1.1.0", "packagesDir": ".lake/packages",
                                             "packages": [], "name": "pmr_history", "lakeDir": ".lake"})


def comparison_requests(spec):
    targets = spec["comparisons"]
    pairs = [(row["goal"], row["proof"]) for row in targets.values()]
    if "separation" in targets:
        pairs.extend([(targets["bridge"]["goal"], targets["separation"]["proof"]),
                      (targets["separation"]["goal"], targets["bridge"]["proof"])])
    return pairs


def historical_results(spec, rows, audit):
    marked = {(row["interface"], row["proof"]) for row in audit["statement_comparisons"] if row["equal"] is True}
    need(marked == {(row["goal"], row["proof"]) for row in spec["comparisons"].values()},
         "The historical comparison goals failed verification or use definitionally equal propositions for distinct roles.")
    old = rows[spec["prior"]]
    baseline = set(spec["prior_modules"]) | set(spec["background_modules"])
    need(check_proved(old) and old["module"] in spec["prior_modules"], "The historical result needs a proved declaration in the historical sources.")
    baseline_proofs = {name for name, row in rows.items() if row["module"] in baseline and check_proved(row)}
    allowed = {spec["prior"], *spec["allowed_baseline_proofs"]}
    need(allowed <= baseline_proofs, "The approved background includes a missing or non-historical proof declaration.")
    result = {}
    for role, pair in sorted(spec["comparisons"].items()):
        goal, proof = (rows[pair[key]] for key in ("goal", "proof"))
        need(goal["module"] not in baseline and proof["module"] not in baseline
             and goal["kind"] in {"definition", "abbreviation"} and goal["returns_prop"]
             and check_proved(proof), f"{role}: use a proposition and kernel-checked proof from the comparison modules.")
        paths, _ = trace([pair["proof"]], rows, baseline_proofs)
        used = paths.keys() & baseline_proofs
        need(used <= allowed, f"{role}: unapproved historical proof declarations: {sorted(used - allowed)}.")
        if role == "bridge" and spec["relation"] == "reduction":
            need(spec["prior"] in paths, "The comparison bridge does not actually use the registered historical proof.")
        result[role] = pair | {"type": proof["type"], "type_sha256": proof["expanded_type_fingerprint"],
                               "historical_path": paths.get(spec["prior"], []), "used_baseline_proofs": sorted(used),
                               "comparison_helpers": sorted(name for name in paths if name in rows
                                                            and rows[name]["module"] not in baseline
                                                            and check_proved(rows[name]))}
    return result


def run_check(args):
    from verification_checks import catalogue_policy, compiled_parts, replay_output, replay_rows
    from verifier_custody import protected, work_directory, worker_argv, worker_environment

    run, state = records.state_of(args.run)
    need(state["role"] == "verifier" and enabled(state), "Use a Verifier run with frozen historical comparison rules.")
    sources = FrozenSources(run, state)
    modules = files_for(sources, args.project)
    raw = records.artifact_json(run, state, args.spec, unique_keys=True)
    spec = comparison_spec(raw, sources, modules)
    deterministic_tools = ("lean_environment_audit.py", "lean_environment_audit.lean.in", "lean_kernel_replay.lean")
    rules = run / "rules"
    for name in deterministic_tools:
        need(records.sha((rules / name).read_bytes()) == state["rules"]["files"][name]["sha256"],
             f"Historical check rules changed: {name}.")
    env = {key: value for key, value in os.environ.items()
           if key not in {"LEAN_PATH", "LEAN_SRC_PATH", "LEAN_SYSROOT", "LAKE_HOME", "LAKE_CONFIG"}}
    env["GIT_ALLOW_PROTOCOL"] = ""
    baseline = sorted(set(spec["prior_modules"]) | set(spec["background_modules"]))
    worker_root = work_directory(run) if protected(state) else None
    with TemporaryDirectory(prefix="pmr-historical-", dir=worker_root) as directory:
        root = Path(directory).resolve()
        older, current, proofs = root / "historical-only", root / "isolated-comparison", root / "evidence"
        tools = root / "tools"
        for path in (older, current, proofs, tools):
            path.mkdir()
        for name in deterministic_tools:
            shutil.copyfile(rules / name, tools / name)
        stage(older, (modules[name] for name in baseline), sources, args.project)
        stage(current, modules.values(), sources, args.project)
        lean, lake, pin = pinned_tools(current, env)
        env["PATH"] = str(lean.parent) + os.pathsep + env.get("PATH", "")

        def run_command(argv, cwd, label, timeout):
            if worker_root is not None:
                return execute(worker_argv(root, argv), cwd, worker_environment(root, env), proofs, label, timeout)
            return execute(argv, cwd, env, proofs, label, timeout)

        try:
            run_command([str(lake), "build", "--no-cache", *("+" + name for name in baseline)],
                        older, "baseline", args.timeout)
            compared = [name for goal, proof in comparison_requests(spec) for name in ("--compare", goal, proof)]
            audit = run_command([sys.executable, str(tools / deterministic_tools[0]), str(current), *modules,
                                 "--receipt-dir", str(proofs / "audit-detail"), "--timeout", str(args.timeout), *compared],
                                current, "audit", 4 * args.timeout + 30)
            raw = json.loads(Path(audit["stdout_file"]).read_bytes(), object_pairs_hook=records.unique_json_object)
            rows = {item["lean_name"]: item for item in raw["declarations"]}
            files, checked_modules = source_snapshot(current, layout_timeout=args.timeout, worker_root=worker_root)
            plan = {"files": files, "modules": checked_modules, "lean_dir": ".lake/build/lib/lean",
                    "inspect": [spec["prior"], *(name for pair in spec["comparisons"].values() for name in pair.values())]}
            need(modules == checked_modules, "Comparison imported different local source modules.")
            catalogue_policy(plan, raw, rows)
            results = historical_results(spec, rows, raw)
            target = proofs / "replay-targets.json"
            records.save(target, {"modules": list(modules), "inspected": []})
            replay = run_command([str(lake), "env", str(lean), "--run", str(tools / deterministic_tools[2]), str(target)],
                                 current, "replay", args.timeout)
            stdout = Path(replay["stdout_file"]).read_text()
            paths, _, _ = replay_rows(stdout, plan, raw)
            core = lean.parent.parent / "lib" / "lean"
            need(all(Path(path).resolve().is_relative_to(core.resolve()) for name, path in paths.items()
                     if name not in modules), "Historical comparison imported modules outside the pinned Lean toolchain.")
            compiled, _ = compiled_parts(current, plan)
            coverage = replay_output(stdout, plan, current, raw, compiled)
            need(not coverage["skipped"] and source_snapshot(current) == (files, checked_modules),
                 "The historical comparison changed sources or skipped kernel replay.")
            need(source_snapshot(older)[1] == {name: modules[name] for name in baseline},
                 "The historical baseline must exclude all comparison modules.")
            value = {"ok": True, "input_sha256": state["input"]["sha256"], "toolchain": pin,
                     "kit": {"artifact": args.project, "sha256": state["artifacts"][args.project]["sha256"]},
                     "spec": {"artifact": args.spec, "sha256": state["artifacts"][args.spec]["sha256"]},
                     "binding": spec, "coverage": coverage, "results": results, "modules": sorted(modules)}
        except (ValueError, KeyError, OSError, subprocess.SubprocessError) as error:
            value = {"ok": False, "diagnostic": str(error), "process_detail": "",
                     "input_sha256": state["input"]["sha256"]}
            for phase in ("replay", "audit", "baseline"):
                process_file = proofs / f"{phase}.process.json"
                if not process_file.is_file():
                    continue
                process = records.load(process_file)
                if process["exit_code"] == 0:
                    break
                logs = {stream: proofs / f"{phase}.{stream}.txt" for stream in ("stdout", "stderr")}
                details = [file.read_text(errors="replace").strip()[-1500:]
                           for file in logs.values() if file.is_file()]
                if process.get("error") == "timeout":
                    details.insert(0, f"Timed out after {process['timeout_seconds']} seconds.")
                elif process.get("error"):
                    details.insert(0, process["error"])
                value.update(diagnostic=f"Historical {phase} process failed.",
                             process_detail="\n".join(detail for detail in details if detail),
                             failure_process={"phase": phase, "receipt": process_file.name,
                                              **{name: file.name for name, file in logs.items() if file.is_file()}})
                if phase == "audit":
                    for inner in sorted((proofs / "audit-detail").glob("*/*.process.json"), reverse=True):
                        nested = records.load(inner)
                        if nested["exit_code"] == 0:
                            continue
                        value["failure_process"]["inner_receipt"] = inner.relative_to(proofs).as_posix()
                        stderr = inner.with_name(inner.name.removesuffix(".process.json") + ".stderr.txt")
                        if nested.get("error") == "timeout":
                            value["process_detail"] = f"Historical extraction timed out after {nested['timeout_seconds']} seconds."
                        elif stderr.is_file() and (message := stderr.read_text(errors="replace").strip()):
                            value["process_detail"] = message[-1500:]
                        break
                break
        records.save(proofs / "history.json", value)
        with records.locked(run):
            _, current_state = records.state_of(run)
            need(current_state["input"]["sha256"] == value["input_sha256"], "Historical evidence refers to a stale input.")
            entry = records.add_artifact(run, current_state, proofs, records.session_id(args.session), KIND)
            records.persist(run, current_state, "history_check_saved", {"artifact": entry["id"], "ok": value["ok"]})
    return {"id": entry["id"], **value}


def bound_receipt(sources, aid, relation, result, claim, publication, proof_source):
    entry = sources.state["artifacts"].get(aid, {})
    need(entry.get("kind") == KIND, "Choose a program-generated historical comparison receipt.")
    raw, receipt_path, digest = sources.file("history.json", aid)
    record = json.loads(raw, object_pairs_hook=records.unique_json_object)
    need(record.get("ok") and record["input_sha256"] == sources.state["input"]["sha256"],
         "The isolated historical comparison is failed or stale.")
    binding = record["binding"]
    need(publication and binding["relation"] == relation and binding["prior_source"] == result["source"]
         and binding["version"] == result["version"] and binding["target_source"] == claim
         and binding["proof_source"] == proof_source
         and binding["date"] == publication["date"] and binding["date_source"] == publication["source"],
         "The isolated comparison covers a different source, edition, relation or claimed target.")
    for key in ("kit", "spec"):
        object_ = record[key]
        need(sources.state["artifacts"].get(object_["artifact"], {}).get("sha256") == object_["sha256"],
             f"The historical comparison {key} changed.")
    for name in ("baseline", "audit", "replay"):
        process, _, _ = sources.file(name + ".process.json", aid)
        process = json.loads(process)
        need(process["exit_code"] == 0, f"Historical {name} did not pass.")
        for stream in ("stdout", "stderr"):
            _, _, digest = sources.file(f"{name}.{stream}.txt", aid)
            need(digest == process[stream + "_sha256"], f"Historical {name} {stream} is stale.")
    return {"artifact": aid, "path": receipt_path, "file_sha256": digest,
            "toolchain": record["toolchain"], "modules": record["modules"],
            "prior": binding["prior"], "prior_modules": binding["prior_modules"],
            "background_modules": binding["background_modules"], "kit": record["kit"], "spec": record["spec"],
            "allowed_baseline_proofs": binding["allowed_baseline_proofs"],
            "results": record["results"], "coverage": record["coverage"]}


def add_cli(sub):
    parser = sub.add_parser(KIND, help="Check and replay a historical comparison in an isolated Lean package")
    parser.add_argument("run")
    parser.add_argument("--project", required=True, help="Historical source-only checkpoint")
    parser.add_argument("--spec", required=True, help="Frozen comparison specification checkpoint")
    parser.add_argument("--session")
    parser.add_argument("--timeout", type=positive_seconds, default=300)
