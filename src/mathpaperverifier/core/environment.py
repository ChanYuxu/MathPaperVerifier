"""One exact import map per check, with backward-compatible node fingerprints."""
from .contracts import digest, require


def environment_fingerprint(value):
    if isinstance(value, dict) and set(value) == {"sha256"}:
        return value["sha256"]
    return digest(value)


def binding_value(binding, field):
    return environment_fingerprint(binding[field]) if field == "environment" else binding[field]


def checked_environment(binding, check):
    value = binding["environment"]
    if "imports" in value:
        return value
    shared = check["signature"]["environment"]
    require(environment_fingerprint(value) == digest(shared), "A node's shared compiler environment does not match its check.")
    return shared


def compact_environments(value):
    """Compact only derived baseline records; frozen original bytes stay intact."""
    if not isinstance(value, dict):
        return
    if "node_bindings" in value:
        for binding in value["node_bindings"].values():
            binding["environment"] = {"sha256": environment_fingerprint(binding["environment"])}
    if isinstance(value.get("audit"), dict):
        compact_environments(value["audit"])


def review_inputs_match(previous, current, nid, role):
    """Exact local slices can survive an additive, byte-identical extension of imports."""
    old_node, new_node = (record["node_bindings"][nid] for record in (previous, current))
    same_environment = binding_value(old_node, "environment") == binding_value(new_node, "environment")
    old, new = (record.get("review_inputs") for record in (previous, current))
    if not old or not new:
        # Never treat a missing new-format dependency slice as matching one.
        return not old and not new and same_environment
    if old.get("schema") != "compiled-review-inputs/1" or old.get("schema") != new.get("schema"):
        return False
    if not old.get("build_config") or old["build_config"] != new.get("build_config"):
        return False
    left, right = old["nodes"].get(nid, {}), new["nodes"].get(nid, {})
    fields = ["interface"]
    if role != "backtranslation":
        fields.append("context")
    if role == "proof_review":
        fields.extend(("proof", "status"))
    if any(not left.get(key) or left[key] != right.get(key) for key in fields):
        return False
    if same_environment:
        return True
    earlier, latest = checked_environment(old_node, previous), checked_environment(new_node, current)
    if not earlier.get("toolchain") or not earlier.get("executables") or not earlier.get("imports"):
        return False
    return (earlier["toolchain"] == latest["toolchain"] and earlier["executables"] == latest["executables"]
            and all(latest["imports"].get(name) == value for name, value in earlier["imports"].items()))


def integrated_review_matches(previous, current, nid, role):
    """Do not publish a merged project that changes an already measured review input."""
    earlier = previous.get("review_inputs")
    if not earlier:
        return True  # Original integration checks still cover legacy receipts.
    latest = current.get("review_inputs") or {}
    if (earlier.get("schema") != "compiled-review-inputs/1" or latest.get("schema") != earlier["schema"]
            or not earlier.get("build_config") or latest.get("build_config") != earlier["build_config"]):
        return False
    old = earlier.get("nodes", {}).get(nid)
    new = latest.get("nodes", {}).get(nid)
    fields = ("interface",)
    if role != "backtranslation":
        fields += ("context",)
    if role == "proof_review":
        fields += ("proof", "repairs", "status")
    if not old or not new or any(old.get(field) != new.get(field) for field in fields):
        return False
    missing = any(old.get(field) is None for field in fields)
    if role == "proof_review":
        missing |= any(not value for value in (old.get("repairs") or {}).values())
    if missing:
        return bool(old.get("exact_fallback")) and old["exact_fallback"] == new.get("exact_fallback")
    return review_inputs_match(previous, current, nid, role)
