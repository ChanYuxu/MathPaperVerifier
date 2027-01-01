"""Build a single native tool call. Never run an additional shell outside the author sandbox."""
import json
import shlex


def wait_cell(command, seconds, *, in_project=False):
    """Drain partial tool sessions here, without handing live session IDs back to the model."""
    # Keep the wait within the controller deadline plus time to collect the final result.
    # The CLI retains cancellation, source-change checks, receipts and all permissions.
    limit = int(seconds + 45) * 1000
    prefix = ("cd project && " if in_project else "") + shlex.join(command) + " "
    return ('// @exec: {"yield_time_ms": '+str(limit+10000)+'}\n'
            'const file="PaperOrder/File.lean";\n'
            'if(!/^(?:[A-Za-z_0-9]+\\/)*[A-Za-z_0-9]+\\.lean$/.test(file))throw Error("Use the CLI for other paths");\n'
            'const end=Date.now()+'+str(limit)+';\n'
            'let r=await tools.exec_command({cmd:'+json.dumps(prefix)+'+file,yield_time_ms:30000});\n'
            'let out=r.output;\n'
            'while(r.session_id!=null && Date.now()<end){\n'
            ' r=await tools.write_stdin({session_id:r.session_id,chars:"",yield_time_ms:Math.max(1,Math.min(30000,end-Date.now()))});\n'
            ' out+=r.output;\n'
            '}\n'
            'text(r.session_id==null?{exit:r.exit_code,output:out}:{pending:r.session_id,output:out});')


def attach(request, role, timeout):
    if role=="core_proof":
        command = ["lake","env","lean"]
        cell = wait_cell(command,timeout,in_project=True)
    elif request.get("incremental_lean_check"):
        command = request["incremental_lean_check"]["command"]
        cell = wait_cell([*command,"--brief"],timeout)
    else:
        return
    request["build_wait"] = {
        "functions.exec":cell,
        "usage":"Use the cell with your relative module path when functions.exec is available. "
                "Submit once per edit and let the loop wait. Otherwise use the CLI with a long foreground wait. "
                "Read details for omitted diagnostics. Omit --brief for a forced retry of unchanged errors. "
                "If pending, drain the same session. Do not start a second build."}
