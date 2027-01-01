#!/usr/bin/env python3
"""Explicitly synthetic subprocess fixture. No model, network or real review."""
import json
from pathlib import Path
import sys
import uuid


def emit(value):
    print(json.dumps(value), flush=True)


def candidate(role, request):
    from fixture_support import inventory, review, project
    if role in {"inventory", "independent_inventory"}:
        from fixture_support import parallel_inventory
        value = parallel_inventory() if request.get('worker_options', {}).get('parallel_nodes') else inventory()
        if request.get('worker_options', {}).get('definition_local_goal'):
            definition = next(node for node in value['nodes'] if node['id'] == 'D')
            definition['required_checks'].append({'id': 'local:def-instance', 'kind': 'representative_instance',
                                                 'claim': 'The definition applies to zero.', 'source': definition['source'],
                                                 'step': None, 'allowed_dependencies': []})
        if request.get('worker_options', {}).get('section_files'):
            from copy import deepcopy
            section = deepcopy(value['sections'][0]); section.update(id='2',ordinal=2,title='Second synthetic section')
            value['sections'].append(section)
            for node in value['nodes']:
                if node['id'] != 'D':node.update(section='2',proof_section='2')
            if request.get('worker_options', {}).get('preproved_statements'):
                third = deepcopy(section);third.update(id='3',ordinal=3,title='Preexisting checked proof')
                value['sections'].append(third)
                for node in value['nodes']:
                    if node['id']=='U':node.update(section='3',proof_section='3')
        if 'source_only' in request['inputs']:
            view = Path(request['inputs']['source_only']['view'])
        else:
            intake = request['inputs']['intake']
            record = json.loads(Path(intake['result_file']).read_text())
            view = Path(intake['artifact']) / record['data']['view']
        actual = (view / 'paper.tex').read_text().splitlines()
        def refresh(value):
            if isinstance(value, dict):
                if set(('file', 'start_line', 'end_line', 'excerpt')) <= value.keys():
                    value['excerpt'] = '\n'.join(actual[value['start_line']-1:value['end_line']])
                else:
                    for item in value.values(): refresh(item)
            elif isinstance(value, list):
                for item in value: refresh(item)
        refresh(value)
        if request.get('worker_options', {}).get('rework_census_after_proofs') and request.get('previous_attempts'):
            value['nodes'][1]['proof_steps'][0]['claim'] += ' Check the recorded applicability again.'
        value['scope_resolution'] = [{'request': target, 'nodes': [target], 'reason': 'Synthetic scope resolution.'} for target in request['targets']]
        if request['scope'] == 'scoped':
            for node in value['nodes']:
                node['scope_role'] = 'target' if node['id'] in request['targets'] else 'prerequisite'
        return value
    if role in {"graph_review", "statement_review", "proof_review", "final_review"}:
        value = json.loads(Path('review-template.json').read_text())
        value.update(verdict="passed", reason="Synthetic fixture, not a mathematical review.")
        for check in value['checks']:
            check.update(decision='consistent', reason='Synthetic only.')
        if role == 'graph_review':
            for match in value['matches']:
                match.update(node=match['observed'].split('/')[0], checks=[], reason='Synthetic census correspondence only.')
            options = request.get("worker_options", {})
            if (options.get("graph_edits_once") or options.get("graph_edits_with_pending")) and not request.get("previous_attempts"):
                from fixture_support import span

                value["findings"] = [{
                    "id": "synthetic-context-edge", "node": "T", "kind": "inventory", "claim": "Register reviewed reading context.",
                    "certificate": None, "scope": "source", "source": span(3), "step": None, "component": None, "use": None,
                    "contribution": None, "registry_edits": [
                        {"operation": "add_dependency", "target": "D", "role": "context"},
                        {"operation": "register_check", "id": "local:explicit-scope", "kind": "representative_instance",
                         "claim": "The named statement admits the zero instance.", "step": None, "allowed_dependencies": ["D"]},
                    ],
                }]
                if options.get("graph_edits_with_pending"):
                    value["findings"].append({
                        "id": "synthetic-label", "node": "D", "kind": "inventory", "claim": "Clarify the displayed label.",
                        "certificate": None, "scope": "source", "source": span(2), "step": None, "component": None,
                        "use": None, "contribution": None,
                    })
                value["verdict"] = "needs_revision"
        if role == 'final_review':
            for decision in value['interface_revision_decisions']:
                decision.update(classification='translation_repair', reason='Synthetic classification only.')
            for group in value.get('confirmed_dependency_groups', []):
                group['reason'] = 'Synthetic confirmation only.'
        if role == 'statement_review' and request.get('worker_options', {}).get('wrong_definition_once') and request['task']['options'].get('node')=='D':
            before=json.loads(Path(request['inputs']['interface_checks']['result_file']).read_text())['data']['lean_packet']['nodes']['D']['body']
            if 'False' in before:
                value['verdict']='needs_revision'
                for check in value['checks']:
                    if check['aspect']=='direct':check.update(decision='different',reason='Synthetic wrong-definition test.')
        if role == 'statement_review':
            round_index = len(request.get('previous_attempts', []))
            if round_index < request.get('worker_options', {}).get('partial_statement_review_rounds', 0):
                aspect = ('direct', 'quantifiers')[round_index % 2]
                for check in value['checks']:
                    if (check['item'], check['aspect']) == ('T', aspect):
                        check.update(decision='different', reason='Synthetic localized revision of ' + aspect + '.')
                        value.update(verdict='needs_revision', reason=check['reason'])
        if role == 'proof_review':
            nodes = request['task']['options'].get('target_nodes', ['T'])
            value['proof_assessments'] = [{'node': nid, 'original_proof': 'valid', 'route': 'faithful', 'reason': 'Synthetic only.'} for nid in nodes if nid in {'T', 'U'}]
        return value
    if role == "written_proof_review":
        value = json.loads(Path("review-template.json").read_text())
        value["reason"] = "Synthetic written-proof reading."
        for row in value["checks"]:
            row.update(decision="valid", reason="Synthetic source-only decision.")
        return value
    if role == "backtranslation":
        packet = json.loads(Path('lean-only-packet.json').read_text())
        return {"translations": [{"node": nid, "statement": row['statement'], "natural_language": "Synthetic back-translation."} for nid, row in packet['nodes'].items()],
                "local_translations": [{"id": iid, "goal": row['goal'], "natural_language": "Synthetic local-goal translation."} for iid, row in packet['local_goals'].items()]}
    if role in {"statements", "proofs", "citations"}:
        if role == 'citations' and request.get('worker_options', {}).get('section_files'):
            before=json.loads(Path(request['inputs']['proofs']['result_file']).read_text())['data']
            keys=('project','modules','mappings','local_checks','local_goals','local_contexts','proof_steps','repairs')
            value={**{key:before[key] for key in keys},'uses':[]}
            mapping_keys=('node','statement','proof','construction','status','conditional_goal','conditional_proof','conditional_parameters','file','start_line','end_line')
            value['mappings']=[{key:row[key] for key in mapping_keys} for row in value['mappings']]
            return value
        if role == 'proofs' and request.get('worker_options', {}).get('delay_proof'):
            import time
            time.sleep(request['worker_options']['delay_proof'])
        if role == 'citations' and request.get('worker_options', {}).get('parallel_nodes'):
            request['task']['options']['target_nodes'] = ['D', 'T', 'U']
        preproved = request.get('worker_options', {}).get('preproved_statements', [])
        selected = request['task']['options'].get('target_nodes', [])
        value = project('proofs' if role=='statements' and selected and set(selected)<=set(preproved) else role, request)
        if role == 'proofs' and request.get('worker_options', {}).get('wrong_proof_file_once') and not request.get('previous_attempts'):
            root = Path(value['project']); step = value['proof_steps'][0]
            source = root / step['file']; lines = source.read_text().splitlines(keepends=True)
            code = ''.join(lines[step['start_line']-1:step['end_line']])
            source.write_text(''.join(lines[:step['start_line']-1] + lines[step['end_line']:]))
            support = root / 'Support/WrongProof.lean'; support.parent.mkdir(parents=True,exist_ok=True)
            support.write_text('import ' + step['file'].removesuffix('.lean').replace('/','.') + '\n\n' + code)
            step.update(file='Support/WrongProof.lean',start_line=3,end_line=4)
            with (root/'Main.lean').open('a') as stream:stream.write('import Support.WrongProof\n')
            with (root/'lakefile.toml').open('a') as stream:stream.write('[[lean_lib]]\nname = "Support"\n')
            value['modules'].append('Support.WrongProof')
        return value
    if role in {'edition_review', 'revision_review'}:
        value = json.loads(Path('review-template.json').read_text())
        for row in value.get('pages', []):
            row.update(decision='consistent', reason='Synthetic edition review only.')
        for row in value.get('decisions', []):
            row.update(decision='reviewed', reason='Synthetic revision review only.')
        value['reason'] = 'Synthetic only.'
        return value
    if role == "reader_assistant":
        if request.get("worker_options", {}).get("delay_assistant"):
            import time
            time.sleep(request["worker_options"]["delay_assistant"])
        ref=request["inputs"]["reader_context"]
        packet=json.loads((Path(ref["artifact"])/"context.json").read_text())
        return {"answer":"Synthetic evidence explanation only.","note":"Synthetic review note.","sources":[{"node":packet["node"],"label":"Supplied evidence"}]}
    if role == "literature":
        return {"searches": [{"date": "2026-12-04", "source": "synthetic fixture", "query": "not a real search", "url": "fixture://literature"}],
                "claims": [{"id": "C", "decision": "not_found", "reason": "Synthetic protocol data only.", "limits": "No actual novelty claim.", "comparison": None, "priors": [], "adequacy": "supported"}],
                "comparisons": [], "problem_reviews": []}
    raise ValueError(role)


if __name__ == "__main__":
    request = json.loads(Path("request.json").read_text())
    role = request["task"]["role"]
    delay = request.get("worker_options", {}).get("delay_roles", {}).get(role, 0)
    if delay:
        import time
        time.sleep(delay)
    payload = candidate(role, request)
    census_rework = request.get('worker_options', {}).get('rework_census_after_proofs') and role == 'citations' and not request.get('previous_attempts')
    revise = (request.get("worker_options", {}).get("rework_once") == role and not request.get("previous_attempts")) or census_rework
    if revise and not census_rework:
        payload["verdict"] = "needs_revision"
    malformed = request.get("worker_options", {}).get("malformed_once") == role and not request.get("previous_attempts")
    if malformed:
        payload["unexpected_field"] = "Program must reject and retry the candidate."
    Path("candidate.json").write_text(json.dumps(payload))
    args = sys.argv[1:]
    output = Path(args[args.index("--output-last-message") + 1])
    output.write_text(json.dumps({"outcome": "needs_revision" if revise else "complete", "payload_path": "candidate.json",
                                  "rework_category": "inventory" if revise else None, "reason": "Explicitly synthetic protocol fixture."}))
    resumed = args[args.index('resume') + 1] if 'resume' in args else None
    emit({"type": "thread.started", "thread_id": request.get("worker_options", {}).get("reuse_session") or resumed or "synthetic-" + uuid.uuid4().hex})
    prior=request.get('author_continuation',{}).get('reported_totals_before',{}) if resumed else {}
    emit({"type": "turn.completed", "usage": {key:prior.get(key,0)+number for key,number in
                                               {'input_tokens':100,'cached_input_tokens':60,'output_tokens':20}.items()}})
