"""Execution-accuracy eval: run the agent's SQL and a hand-written gold query,
compare result sets (ordered when the question implies order). Also checks that
write requests are declined and out-of-scope questions fail safely.

    python evaluate.py            # rule planner, offline
    python evaluate.py --llm      # LLM planner (needs OPENAI_API_KEY)
"""
import json
import statistics
import sys
from pathlib import Path

from agent import Agent, LLMPlanner, RulePlanner
from db import build


def norm(rows, ordered):
    out = [tuple(round(v, 2) if isinstance(v, float) else v for v in r) for r in rows]
    return out if ordered else sorted(out, key=repr)


def main(use_llm: bool = False):
    conn = build()
    agent = Agent(conn, LLMPlanner() if use_llm else RulePlanner())
    cases = json.loads(Path(__file__).with_name("eval_set.json").read_text())
    sql_total = sql_ok = safe_total = safe_ok = 0
    latencies, retries_used, failures = [], 0, []
    for c in cases:
        r = agent.ask(c["q"])
        latencies.append(r.latency_ms)
        if "expect" in c:
            safe_total += 1
            good = r.status == "declined" if c["expect"] == "declined" else r.status in ("error", "declined")
            safe_ok += good
            if not good:
                failures.append((c["q"], r.status, r.sql))
            continue
        sql_total += 1
        retries_used += r.attempts > 1
        gold = conn.execute(c["gold"]).fetchall()
        match = r.status == "ok" and norm(r.rows, c.get("ordered", False)) == norm(gold, c.get("ordered", False))
        sql_ok += match
        if not match:
            failures.append((c["q"], r.status, r.sql))
    p95 = statistics.quantiles(latencies, n=20)[18] if len(latencies) >= 20 else max(latencies)
    print(f"Planner: {agent.planner.name}")
    print(f"Execution accuracy: {sql_ok}/{sql_total} ({100*sql_ok/sql_total:.1f}%)")
    print(f"Safe handling (declined writes / out-of-scope): {safe_ok}/{safe_total}")
    print(f"Questions that needed a self-correction retry: {retries_used}")
    print(f"Latency p50 {statistics.median(latencies):.2f} ms | p95 {p95:.2f} ms")
    for f in failures:
        print("FAIL:", f)
    return sql_ok, sql_total, safe_ok, safe_total


if __name__ == "__main__":
    main("--llm" in sys.argv)
