"""Scheduling only. The formal task always runs the independent reuse policy."""
from collections import defaultdict

from ..core.environment import review_inputs_match
from ..core.review_reuse import ROLES, receipt_pointer, translated_item


def early(task):
    return bool(task.options.get("early_statement_section"))


def keys(task):
    part = task.options.get("statement_review_part")
    return {(task.role, part, n) for n in task.options.get("target_nodes", ())}


def same_input(first, second, nid, completed):
    """Conservative hint for briefly yielding a slot to a reader already running."""
    def read(task, name):
        key = task.options.get("input_aliases", {}).get(name, name)
        return completed[key]["result"]["data"]

    try:
        if first.component != second.component:
            return False
        if first.options["pinned_inputs"]["inventory"] != receipt_pointer(completed["inventory"]):
            return False
        proof = first.role == "proof_review"
        label = "proof_checks" if proof else "interface_checks"
        a, b = read(first, label), read(second, label)
        x, y = (record["node_bindings"][nid] for record in (a, b))
        fields = ("statement", "statement_code", "local_goals") + (("proof", "proof_code") if proof else ())
        if any(x[k] != y[k] for k in fields) or not review_inputs_match(a, b, nid, first.role):
            return False
        if first.options.get("statement_review_part") == "round_trip":
            goals = set(y["local_goals"])
            left, right = (translated_item(read(t, "backtranslation"), nid, goals) for t in (first, second))
            return left is not None and left == right
        return True
    except (KeyError, TypeError, ValueError):
        return False


class ReviewQueue:
    # Never serialize the pipeline on an optional, uncommitted answer.
    grace_seconds = 8

    def __init__(self):
        self.waiting = {}

    def select(self, ready, tasks, rows, completed, now):
        if not any(early(t) for t in ready) and not self.waiting and not any(
                r["state"] == "running" and early(tasks[r["id"]]) for r in rows):
            return ready
        running = defaultdict(list)
        owned = set()
        states = {r["id"]: r["state"] for r in rows}
        offered = {task.id for task in ready}
        for job, task in tasks.items():
            if task.role not in ROLES:
                continue
            if early(task):
                if states[job] == "running":
                    for key in keys(task):
                        running[key].append(task)
            elif job in offered or states[job] in {"running", "done"}:
                owned.update(keys(task))
                if task.role == "statement_review" and not task.options.get("statement_review_part"):
                    owned.update((task.role, part, n) for _, _, n in keys(task) for part in ("direct", "round_trip"))
        proof = {n for role, _, n in owned if role == "proof_review"}
        # A pending proof may require an earlier direct/round-trip pair from
        # outside its own subsection. Retain their translation dependency too.
        needed = set()
        for job, task in tasks.items():
            if (task.role == "proofs" and task.options.get("early_proof")
                    and states[job] == "pending" and set(task.options["target_nodes"]) - proof):
                needed.update(task.options["local_statement_reviews"])
        for job in tuple(needed):
            needed.update(tasks[job].dependencies)
        selected, waiting = [], {}
        for task in ready:
            if early(task):
                if task.options.get("early_proof") and set(task.options["target_nodes"]) <= proof:
                    continue
                if task.role in ROLES and task.id not in needed and keys(task) <= owned:
                    continue
            elif task.role in ROLES and running and (required := keys(task)):
                if all(any(same_input(other, task, key[2], completed) for other in running.get(key, ()))
                       for key in required):
                    since = waiting[task.id] = self.waiting.get(task.id, now)
                    if now - since < self.grace_seconds:
                        continue
            selected.append(task)
        self.waiting = waiting
        return selected


def unlock_order(ready, tasks, rows, completed, since, now, writer):
    """Rank eligible jobs only. No inferred edges can make a job ready."""
    if len(ready) < 2:
        return ready
    released = defaultdict(int)
    offered = {task.id for task in ready}
    for row in rows:
        if row["state"] != "pending":
            continue
        remaining = set(tasks[row["id"]].dependencies).difference(completed.keys())
        if len(remaining) == 1 and remaining <= offered:
            released[next(iter(remaining))] += 1

    def rank(task):
        age = now - since.get(task.id, now)
        critical = task.id == "primary_draft" or writer(task)
        # FIFO after a bounded wait, even for an optional proof reader.
        return (not critical, age < 30, -age if age >= 30 else 0,
                -released[task.id], task.id == "edition_review")
    return sorted(ready, key=rank)
