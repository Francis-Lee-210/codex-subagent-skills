"""Recompute the published comparison from anonymized records. Standard library only."""
import json
from decimal import Decimal
from pathlib import Path
from statistics import median

data = json.loads(Path(__file__).with_name("results.json").read_text(encoding="utf-8"), parse_float=Decimal)
rows = data["attempts"]
expected = {(task, r, route) for task in data["tasks"] for r in range(1, 4) for route in "AB"}
by_key = {(x["task"], x["round"], x["route"]): x for x in rows}
if len(rows) != 18 or set(by_key) != expected or [x["id"] for x in rows] != list(range(1, 19)):
    raise SystemExit("Missing or duplicated attempts")

for row in rows:
    if ("relay" in row) != (row["route"] == "B"):
        raise SystemExit(f"Wrong route in attempt {row['id']}")
    for layer in ("main", "relay"):
        if layer in row:
            v = row[layer]
            if (v["input"] + v["output"] != v["total"] or v["cached_input"] > v["input"]
                    or v["reasoning_output"] > v["output"]):
                raise SystemExit(f"Bad Codex counters in attempt {row['id']}")
    if row["route"] == "B":
        external = row["external"]
        if external is None:
            if row.get("failure") != "host_review_before_launch" or row["passed"]:
                raise SystemExit("Missing external measurement")
        elif external["total"] != sum(external[k] for k in
                                      ("uncached_input", "cache_read", "cache_write", "visible_output", "reasoning")):
            raise SystemExit(f"Bad OpenCode counters in attempt {row['id']}")


def spread(values):
    return f"{median(values):,.3f} [{min(values):,.3f}, {max(values):,.3f}]"


for task in ("all", "inspect", "repair", "batch"):
    group = [x for x in rows if task == "all" or x["task"] == task]
    print(f"\n{task}")
    for route in "AB":
        samples = [x for x in group if x["route"] == route]
        passed = sum(x["passed"] for x in samples)
        print(f"  {route} {passed}/{len(samples)} passed, median seconds {median(x['seconds'] for x in samples):.3f}")
        for layer in ("main", "relay", "external"):
            measured = [x[layer] for x in samples if x.get(layer)]
            if not measured:
                continue
            totals = {key: sum(v[key] for v in measured) for key in measured[0]}
            per_pass = f"{totals['total'] / passed:,.1f}" if passed else "NA"
            print(f"    {layer} per pass {per_pass} | {len(measured)} measured | {totals}")
    direct = [x for x in group if x["route"] == "A"]
    pairs = [(x, by_key[x["task"], x["round"], "B"]) for x in direct]
    pairs = [(a, b) for a, b in pairs if a["passed"] and b["passed"]]
    print(f"  B minus A, {len(pairs)} passing pairs, median [min, max]")
    if pairs:
        print("    main total   ", spread([b["main"]["total"] - a["main"]["total"] for a, b in pairs]))
        print("    main uncached", spread([(b["main"]["input"] - b["main"]["cached_input"])
                                           - (a["main"]["input"] - a["main"]["cached_input"]) for a, b in pairs]))
        print("    seconds      ", spread([b["seconds"] - a["seconds"] for a, b in pairs]))
