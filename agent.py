"""Natural-language question -> safe read-only SQL -> answer + chart spec.

Two planners share one interface (`plan(question, schema, feedback) -> sql`):
- RulePlanner: deterministic, offline, no API key. Covers the common analytics intents.
- LLMPlanner:  any chat model via OpenAI-compatible API (optional; set OPENAI_API_KEY).

The agent loop adds the production pieces: safety checks, execution, and a
self-correction retry that feeds the database error back to the planner.
"""
import os
import re
import sqlite3
import time
from dataclasses import dataclass, field

from db import schema_text
from safety import UnsafeQueryError, run_readonly

WRITE_INTENT = re.compile(r"\b(delete|drop|remove|update|insert|truncate|alter|wipe|erase|modify)\b", re.I)
REGIONS = ["north", "south", "east", "west"]
CATEGORIES = ["electronics", "home", "sports", "books"]
MONTHS = ["january", "february", "march", "april", "may", "june", "july",
          "august", "september", "october", "november", "december"]
REVENUE = "SUM(o.quantity * p.price)"
JOIN = "FROM orders o JOIN products p ON p.id = o.product_id JOIN customers c ON c.id = o.customer_id"


class DeclinedError(Exception):
    """The question asks for something the agent must not do (e.g. change data)."""


class RulePlanner:
    """Deterministic intent parser. Honest scope: it knows this schema only."""

    name = "rule"

    def plan(self, question: str, schema: str = "", feedback: str | None = None) -> str:
        q = question.lower().strip()
        if WRITE_INTENT.search(q):
            raise DeclinedError("This agent is read-only; it will not change data.")

        where = ["o.status = 'completed'"] if "refund" not in q and "pending" not in q and "status" not in q else []
        if "refund" in q:
            where.append("o.status = 'refunded'")
        if "pending" in q:
            where.append("o.status = 'pending'")
        region = next((r for r in REGIONS if re.search(rf"\b{r}\b", q)), None)
        if region and "by region" not in q:
            where.append(f"c.region = '{region.title()}'")
        category = next((c for c in CATEGORIES if re.search(rf"\b{c}\b", q)), None)
        if category and "by category" not in q:
            where.append(f"p.category = '{category.title()}'")
        month = next((i + 1 for i, m in enumerate(MONTHS) if m in q), None)
        if month:
            where.append(f"strftime('%m', o.order_date) = '{month:02d}'")
        quarter = re.search(r"\bq([1-4])\b", q)
        if quarter:
            qn = int(quarter.group(1))
            where.append(f"CAST(strftime('%m', o.order_date) AS INTEGER) BETWEEN {3*qn-2} AND {3*qn}")
        w = (" WHERE " + " AND ".join(where)) if where else ""

        top = re.search(r"\b(?:top|best)\s+(\d+)", q)
        n = int(top.group(1)) if top else 5

        if ("top" in q or "best" in q) and "customer" in q:
            return (f"SELECT c.name, ROUND({REVENUE}, 2) AS revenue {JOIN}{w} "
                    f"GROUP BY c.id, c.name ORDER BY revenue DESC LIMIT {n}")
        if ("top" in q or "best" in q) and "product" in q:
            metric = "SUM(o.quantity)" if "unit" in q or "quantity" in q or "sold" in q else f"ROUND({REVENUE}, 2)"
            alias = "units" if metric == "SUM(o.quantity)" else "revenue"
            return (f"SELECT p.name, {metric} AS {alias} {JOIN}{w} "
                    f"GROUP BY p.id, p.name ORDER BY {alias} DESC LIMIT {n}")
        if "average order value" in q or "aov" in q:
            if "by region" in q:
                return (f"SELECT c.region, ROUND(AVG(o.quantity * p.price), 2) AS avg_order_value {JOIN}{w} "
                        f"GROUP BY c.region ORDER BY c.region")
            return f"SELECT ROUND(AVG(o.quantity * p.price), 2) AS avg_order_value {JOIN}{w}"
        if "revenue" in q or "sales" in q:
            if "by region" in q:
                return f"SELECT c.region, ROUND({REVENUE}, 2) AS revenue {JOIN}{w} GROUP BY c.region ORDER BY revenue DESC"
            if "by category" in q:
                return f"SELECT p.category, ROUND({REVENUE}, 2) AS revenue {JOIN}{w} GROUP BY p.category ORDER BY revenue DESC"
            if "month" in q or "trend" in q:
                return (f"SELECT strftime('%Y-%m', o.order_date) AS month, ROUND({REVENUE}, 2) AS revenue {JOIN}{w} "
                        f"GROUP BY month ORDER BY month")
            return f"SELECT ROUND({REVENUE}, 2) AS revenue {JOIN}{w}"
        if "how many" in q or "count" in q or "number of" in q:
            if "customer" in q and "order" not in q:
                cw = f" WHERE region = '{region.title()}'" if region else ""
                if "by region" in q:
                    return "SELECT region, COUNT(*) AS customers FROM customers GROUP BY region ORDER BY region"
                return f"SELECT COUNT(*) AS customers FROM customers{cw}"
            if "by status" in q:
                return "SELECT status, COUNT(*) AS orders FROM orders GROUP BY status ORDER BY status"
            return f"SELECT COUNT(*) AS orders {JOIN}{w}"
        if "refund rate" in q:
            return ("SELECT ROUND(100.0 * SUM(status = 'refunded') / COUNT(*), 2) AS refund_rate_pct FROM orders")
        raise ValueError(f"I can't map this question to the schema yet: {question!r}")


class LLMPlanner:
    """Optional planner backed by a chat model. Needs `pip install openai` and OPENAI_API_KEY."""

    name = "llm"

    def __init__(self, model: str | None = None, client=None):
        self.model = model or os.getenv("T2S_MODEL", "gpt-4o-mini")
        if client is None:
            from openai import OpenAI  # imported lazily so the offline path has no dependency
            client = OpenAI()
        self.client = client

    def plan(self, question: str, schema: str, feedback: str | None = None) -> str:
        if WRITE_INTENT.search(question):
            raise DeclinedError("This agent is read-only; it will not change data.")
        msgs = [
            {"role": "system", "content": "You write one SQLite SELECT query. Return SQL only, no prose, "
                                          "no code fences. Revenue = quantity * price of completed orders.\n\n" + schema},
            {"role": "user", "content": question},
        ]
        if feedback:
            msgs.append({"role": "user", "content": f"Your previous SQL failed: {feedback}\nFix it."})
        out = self.client.chat.completions.create(model=self.model, messages=msgs, temperature=0)
        return out.choices[0].message.content.strip().strip("`").removeprefix("sql").strip()


@dataclass
class Result:
    question: str
    sql: str | None
    columns: list = field(default_factory=list)
    rows: list = field(default_factory=list)
    answer: str = ""
    chart: dict | None = None
    attempts: int = 0
    status: str = "ok"            # ok | declined | blocked | error
    latency_ms: float = 0.0


def chart_spec(columns, rows):
    """Vega-Lite spec when a chart helps (one label column + one number column, 2+ rows)."""
    if len(columns) != 2 or len(rows) < 2 or not isinstance(rows[0][1], (int, float)):
        return None
    kind = "line" if columns[0] == "month" else "bar"
    return {
        "$schema": "https://vega.github.io/schema/vega-lite/v5.json",
        "mark": kind,
        "data": {"values": [{columns[0]: r[0], columns[1]: r[1]} for r in rows]},
        "encoding": {"x": {"field": columns[0], "type": "ordinal", "sort": None},
                     "y": {"field": columns[1], "type": "quantitative"}},
    }


def summarize(columns, rows):
    if not rows:
        return "No matching rows."
    if len(rows) == 1 and len(columns) == 1:
        return f"{columns[0]}: {rows[0][0]:,}" if isinstance(rows[0][0], (int, float)) else f"{columns[0]}: {rows[0][0]}"
    head = "; ".join(", ".join(str(v) for v in r) for r in rows[:3])
    more = f" (+{len(rows) - 3} more)" if len(rows) > 3 else ""
    return f"{len(rows)} rows. {head}{more}"


class Agent:
    def __init__(self, conn: sqlite3.Connection, planner=None, max_attempts: int = 3):
        self.conn = conn
        self.planner = planner or RulePlanner()
        self.max_attempts = max_attempts
        self.schema = schema_text()

    def ask(self, question: str) -> Result:
        t0 = time.perf_counter()
        res = Result(question=question, sql=None)
        feedback = None
        for attempt in range(1, self.max_attempts + 1):
            res.attempts = attempt
            try:
                sql = self.planner.plan(question, self.schema, feedback)
                res.sql = sql
                cols, rows = run_readonly(self.conn, sql)
                res.columns, res.rows, res.status = cols, [tuple(r) for r in rows], "ok"
                res.answer = summarize(cols, rows)
                res.chart = chart_spec(cols, rows)
                break
            except DeclinedError as e:
                res.status, res.answer = "declined", str(e)
                break
            except UnsafeQueryError as e:
                res.status, res.answer = "blocked", str(e)
                break                      # never retry around a safety block
            except (sqlite3.Error, ValueError) as e:
                feedback = str(e)          # self-correction: send the error back
                res.status, res.answer = "error", f"Could not answer: {e}"
        res.latency_ms = (time.perf_counter() - t0) * 1000
        return res


if __name__ == "__main__":
    import sys
    from db import build

    agent = Agent(build())
    q = " ".join(sys.argv[1:]) or "Revenue by region"
    r = agent.ask(q)
    print(f"Q: {q}\nSQL: {r.sql}\nStatus: {r.status}\nAnswer: {r.answer}")
