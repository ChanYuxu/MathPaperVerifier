"""Native writer's foreground Lean scratchpad. Never invoked by the controller."""
from hashlib import sha256
from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import re
import subprocess
import sys


def project_key(project):
    message = json.dumps(["direct-build", str(project)], ensure_ascii=False, separators=(",", ":"))
    return sha256(message.encode()).hexdigest()


@contextmanager
def experiment(work, project):
    """A scratch import may neither race a local .olean writer nor stack up behind it."""
    if project.resolve(strict=True) != work.resolve(strict=True) / "project":
        raise ValueError("Select the local project for this experiment.")
    folder = work/".runtime/author-requests"
    if folder.resolve() != work.resolve()/".runtime/author-requests":
        raise ValueError("Unexpected experiment directory.")
    folder.mkdir(exist_ok=True, parents=True)
    lock = folder/(project_key(project) + ".lock")
    fd = os.open(lock, os.O_RDONLY | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield fd
    finally:
        os.close(fd)


BUSY = ("A compiler check or scratch probe is already active for this project. "
        "Continue with other work and use its diagnostics before another probe.")


def quick(argv, env, seconds=30):
    """An optional bounded experiment. Never enqueue, import, or publish a product."""
    try:
        result = subprocess.run([*argv, "-j2", "--stdin"], env=env, timeout=seconds)
    except subprocess.TimeoutExpired:
        print(f"Scratch experiment exceeded {seconds}s. No verdict. Isolate the costly equality or projection. "
              "Retain the argument and run the complete file check when ready.", file=sys.stderr)
        return 124
    return result.returncode


def run():
    watch = len(sys.argv) == 3 and sys.argv[1] in {"--watch","--once"}
    if not watch and (sys.argv[1:] not in ([], ["--quick"], ["--full"], ["--trace"]) or sys.stdin.isatty()):
        raise SystemExit("Pipe Lean into python3 mpv_probe.py [--quick|--full|--trace] or use --once PATH or --watch PATH.")
    work = Path(__file__).resolve().parent
    project = (work / "project").resolve(strict=True)
    plan = json.loads((work / ".runtime/author-compiler.json").read_text(encoding="utf-8"))
    if (str(project) != plan["root"] or project.parent != work or not plan["advisory_only"]
            or str((project/".lake/packages").resolve()) != plan["packages"]):
        raise SystemExit("The scratchpad belongs to another project.")
    for name in ("lean-toolchain", "lakefile.toml", "lake-manifest.json"):
        if sha256((project/name).read_bytes()).hexdigest() != plan["controls"][name]:
            raise SystemExit("The toolchain or project configuration changed.")
    pin = (project/"lean-toolchain").read_text(encoding="utf-8").strip()
    if not re.fullmatch(r"[\w.-]+/[\w.-]+:[\w.-]+", pin):
        raise SystemExit("Unsupported Lean pin for local scratchpad.")
    home = Path(os.environ.get("ELAN_HOME", Path.home()/".elan")).expanduser()
    lean = (home/"toolchains"/pin.replace("/", "--").replace(":", "---")/"bin/lean").resolve(strict=True)
    if (str(lean) != plan["lean"] or not all(re.fullmatch(r"-D[\w.]+=(?:true|false|-?\d+)", a)
                                               for a in plan["args"])):
        raise SystemExit("Use the compiler for this assignment.")
    env = {k:v for k,v in os.environ.items() if k not in {"LEAN_PATH", "LEAN_SRC_PATH", "LEAN_SYSROOT"}}
    env["LEAN_PATH"] = os.pathsep.join(plan["paths"])
    os.chdir(project)
    try:
        if watch or sys.argv[1:] == ["--trace"]:
            import runpy
            path = work/".runtime/author_watch.py"
            if path.resolve() != path or sha256(path.read_bytes()).hexdigest() != plan.get("preview",{}).get("client"):
                raise SystemExit("Use the original diagnostic helper for this project.")
            try:
                run_preview = runpy.run_path(str(path))["run"]
                raise SystemExit(run_preview(work,project,plan,lean,env,experiment,sys.argv[2] if watch else None,
                                             once=sys.argv[1]=="--once"))
            except BlockingIOError:
                raise
            except (ValueError, KeyError, OSError, TypeError) as error:
                raise SystemExit("Draft diagnostics unavailable. Use the file compiler. " + str(error))
        with experiment(work, project) as fd:
            if sys.argv[1:] == ["--full"]:
                os.set_inheritable(fd, True)
                os.execve(lean, [str(lean), *plan["args"], "--stdin"], env)
            raise SystemExit(quick([str(lean), *plan["args"]], env, 30 if sys.argv[1:] else 90))
    except BlockingIOError:
        print(BUSY, file=sys.stderr)
        raise SystemExit(75)


if __name__ == "__main__":
    run()
