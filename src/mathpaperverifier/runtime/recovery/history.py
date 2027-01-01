"""Aggregate operational costs separately from evidence producers."""
COUNTERS = ("input_tokens", "cached_input_tokens", "uncached_input_tokens", "output_tokens")


def summarize(events, attempts, partial):
    """Workers already carry cumulative counters. Add distinct supervisor costs exactly once."""
    by_attempt = {a["id"]: a for a in attempts}
    rows, seen = [], set()
    overhead = dict.fromkeys(COUNTERS)
    unknown = False
    turns = 0
    for event in events:
        p = event["payload"]
        row = by_attempt.get(p.get("attempt"))
        if not row:
            continue
        action = p["action"]
        # Never serialize raw session IDs, worker prose or patch bodies in the reader.
        rows.append({k:p[k] for k in ("job","action","count","turn","repeat","decision","seconds","file","usage")
                     if k in p})
        if action not in ("owner_finished", "supervisor_finished"):
            continue
        usage = p.get("usage", {})
        if action == "supervisor_finished":
            ids = set(p.get("sessions", []))
            if seen & ids:
                partial.add(row["id"])
                unknown = True
                continue
            seen.update(ids)
            # Projection copy only. The legal producer list of the stored result never changes.
            row["accounting_sessions"] = [*row.get("accounting_sessions", []), *ids]
            row["usage"] = dict(row["usage"])
            for key in COUNTERS:
                if type(usage.get(key)) is int:
                    row["usage"][key] = (row["usage"].get(key) or 0) + usage[key]
        else:
            turns += 1
        if not p.get("complete") or not all(type(usage.get(k)) is int for k in COUNTERS):
            partial.add(row["id"])
            unknown = True
        for k in COUNTERS:
            if type(usage.get(k)) is int:
                overhead[k] = (overhead[k] or 0) + usage[k]
    return {"events":rows[-24:], "count":len(rows), "owner_turns":turns, "supervisor_sessions":len(seen),
            "seconds":sum(r.get("seconds", 0) for r in rows), "usage":overhead, "partial":unknown}
