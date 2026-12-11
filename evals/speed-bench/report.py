"""Tables for RESULTS.md from results/*.json, as PROTOCOL.md's reporting rules say."""
import json, statistics, glob, os, sys
rows = {}
for f in sorted(glob.glob(os.path.join(os.path.dirname(__file__), "results", "*.json"))):
    if f.endswith(".lost.json"):
        continue
    name = os.path.basename(f)[:-5]
    case, condition, rnd = name.rsplit("-", 2)
    j = json.load(open(f))
    rows.setdefault((case, condition), []).append(j)
print("| Case | Condition | Median s | Fastest | Slowest | Passed | Median cost |")
print("|---|---|---|---|---|---|---|")
for case in ("giftcards", "megastore", "coverage"):
    for cond in ("released", "candidate"):
        rs = rows.get((case, cond), [])
        ok = [r for r in rs if (r.get("hidden_check") or {}).get("passed")]
        secs = [r["seconds"] for r in ok if r.get("seconds") is not None]
        costs = [r.get("cost_usd") or r.get("usd") or 0 for r in rs]
        print(f"| {case} | {cond} | {statistics.median(secs):.0f} | {min(secs):.0f} | {max(secs):.0f} | {len(ok)} of {len(rs)} | ${statistics.median(costs):.2f} |")
