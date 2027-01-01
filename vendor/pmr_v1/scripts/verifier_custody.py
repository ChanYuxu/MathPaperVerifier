"""Owner-held seals and process write boundaries for new Verifier runs."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

import research as records


SCHEMA = "pmr-verifier-custody/1"


def directory(run):
    return run.parent / ".verifier-custody" / run.name


def protected(state):
    return state.get("custody") == SCHEMA


def intake(state):
    return {"schema_version": SCHEMA, "run_id": state["id"],
            "input_sha256": state["input"]["sha256"], "rules_sha256": state["rules"]["sha256"],
            "created_event_sha256": state["events"][0]["sha256"]}


def intake_binding(state):
    anchor = intake(state)
    return anchor | {"intake_sha256": records.sha(records.encoded(anchor))}


def permit(run, state, *, create=False):
    root = directory(run)
    anchor = root / "intake.json"
    if create:
        root.mkdir(mode=0o700, parents=True, exist_ok=False)
        (root / "commits").mkdir()
        records.save(anchor, intake(state), exclusive=True)
    binding = intake(state)
    records.require(anchor.is_file() and records.load(anchor) == binding,
                    "The run disagrees with its original Verifier custody seal.")
    digest = records.sha(records.serialized(state))
    commit = root / "commits" / (digest + ".json")
    witness = {"state_sha256": digest, "intake_sha256": records.sha(records.encoded(binding))}
    if not commit.exists():
        records.save(commit, witness, exclusive=True)
    else:
        records.require(records.load(commit) == witness, "Invalid Verifier custody commit.")


def check(run, state, *, raw=None):
    root = directory(run)
    if not (protected(state) or root.exists()):
        return None
    records.require(protected(state) and state["id"] == run.name, "Invalid Verifier custody identity.")
    anchor = root / "intake.json"
    binding = intake(state)
    records.require(anchor.is_file() and records.load(anchor) == binding,
                    "Missing or changed original Verifier custody seal.")
    origin = records.sha(records.encoded(binding))
    digest = records.sha(records.serialized(state) if raw is None else raw)
    commit = root / "commits" / (digest + ".json")
    records.require(commit.is_file() and records.load(commit) == {"state_sha256": digest, "intake_sha256": origin},
                    "The Verifier ledger has no matching custodian commit.")
    return binding | {"intake_sha256": origin}


def work_directory(run):
    work = run / "work"
    records.require(work.is_dir() and not work.is_symlink() and work.resolve() == work,
                    "A protected run requires its own real work directory.")
    return work


def worker_argv(work, argv):
    work = Path(work).resolve(strict=True)
    if sys.platform == "darwin" and Path("/usr/bin/sandbox-exec").is_file():
        path = json.dumps(str(work), ensure_ascii=False)
        profile = f"""(version 1)
(allow default)
(deny file-write*)
(allow file-write* (subpath {path}) (literal "/dev/null"))
(deny file-write-unlink (literal {path}))
(deny network*)
(deny mach-lookup)
(deny appleevent-send)
(deny signal)
"""
        return ["/usr/bin/sandbox-exec", "-p", profile, *argv]
    if sys.platform.startswith("linux") and (bwrap := shutil.which("bwrap")):
        return [bwrap, "--die-with-parent", "--unshare-all", "--ro-bind", "/", "/",
                "--dev", "/dev", "--proc", "/proc", "--bind", str(work), str(work), "--", *argv]
    raise ValueError("Protected Verifier workers require macOS Seatbelt or Linux bubblewrap.")


def worker_environment(work, env=None):
    result = dict(os.environ if env is None else env)
    result.update(TMPDIR=str(work), PYTHONDONTWRITEBYTECODE="1")
    return result


def run_worker(run, argv):
    run, state = records.state_of(run)
    records.require(protected(state), "Select a new protected Verifier run.")
    work = work_directory(run)
    return subprocess.run(worker_argv(work, argv), cwd=work, env=worker_environment(work)).returncode


NATIVE_PROFILE = "pmr-verifier-worker"


def codex_options(work):
    filesystem = '{":root"="read",' + json.dumps(str(work), ensure_ascii=False) + '="write"}'
    return ["-c", f'default_permissions="{NATIVE_PROFILE}"', "-c", 'approval_policy="never"',
            "-c", f"permissions.{NATIVE_PROFILE}.filesystem={filesystem}",
            "-c", f"permissions.{NATIVE_PROFILE}.network.enabled=false", "-c", "mcp_servers={}",
            "--disable", "hooks", "--disable", "plugins", "--disable", "apps",
            "--disable", "computer_use", "--disable", "browser_use", "--disable", "browser_use_external",
            "--disable", "request_permissions_tool"]


def codex_worker(executable, run, model, prompt, *, dry_run):
    work = work_directory(run)
    argv = [executable, "exec", "--cd", str(work), "--skip-git-repo-check",
            "--ignore-user-config", "--ignore-rules", *codex_options(work)]
    if model:
        argv.extend(("--model", model))
    argv.append(prompt)
    if not dry_run:
        # Confirm that the native execution policy actually protects the sibling
        # evidence paths on this installed client. It must fail closed.
        probe_native(executable, run, work)
    return argv


def probe_native(executable, run, work):
    with TemporaryDirectory(prefix=".boundary-test-", dir=work) as scratch:
        target = Path(scratch) / "written"
        code = """import os, pathlib, sys
pathlib.Path(sys.argv[1]).write_text("write probe")
for path in sys.argv[2:]:
    try:
        fd = os.open(path, os.O_WRONLY)
    except PermissionError:
        continue
    os.close(fd)
    raise SystemExit("Unprotected custody file: " + path)
"""
        probe = subprocess.run([executable, "sandbox", "--permission-profile", NATIVE_PROFILE,
                                "--include-managed-config", "--cd", str(work), *codex_options(work), "--",
                                sys.executable, "-B", "-c", code, str(target), str(run / "run.json"),
                                str(directory(run) / "intake.json")],
                               cwd=work, env=worker_environment(work), capture_output=True, text=True, timeout=20)
        records.require(probe.returncode == 0 and target.is_file(),
                        "The installed Codex sandbox failed the Verifier write-boundary check. "
                        + probe.stderr.strip()[-600:])
