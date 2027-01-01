"""Keep the optional offline reader check available to detached controllers."""
import shutil

from ..core.contracts import load_json, require
from ..core.files import file_binding, freeze_tree, inside, verify_tree

PACKAGES = ("playwright", "playwright-core")
RUNTIME = "rules/runtime/browser/node_modules"


def freeze_browser_runtime(checkout, staging):
    packages = checkout / "tests/browser/node_modules"
    node = shutil.which("node")
    if not node or not all((packages / name / "package.json").is_file() for name in PACKAGES):
        return None
    root = staging / RUNTIME
    return {"node": file_binding(node),
            "packages": {name: freeze_tree((packages / name).resolve(), root / name) for name in PACKAGES}}


def browser_command(run):
    browser = load_json(run / "bindings.json").get("browser_runtime")
    if not browser:
        return None
    node = browser["node"]
    require(file_binding(node["path"]) == node, "The pinned Node executable for reader checks changed.")
    require(set(browser["packages"]) == set(PACKAGES), "The offline reader runtime has an invalid package set.")
    root = inside(run, RUNTIME)
    for name, manifest in browser["packages"].items():
        verify_tree(inside(root, name), manifest)
    return node["path"], root / "playwright"


def copy_browser_runtime(source, destination):
    """Recover the checked driver intentionally excluded by generic tree copies."""
    if browser_command(source) is None:
        return
    binding = load_json(source / "bindings.json")["browser_runtime"]
    root = inside(source, RUNTIME)
    for name, manifest in binding["packages"].items():
        copied = freeze_tree(inside(root, name), destination / RUNTIME / name)
        require(copied == manifest, "The offline reader package changed during report recovery.")
