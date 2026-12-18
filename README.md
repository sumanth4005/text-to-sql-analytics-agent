# Text-to-SQL Analytics Agent
[![tests](https://github.com/sumanth4005/text-to-sql-analytics-agent/actions/workflows/tests.yml/badge.svg)](https://github.com/sumanth4005/text-to-sql-analytics-agent/actions/workflows/tests.yml) ![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue) ![License: MIT](https://img.shields.io/badge/license-MIT-green)

> Ask a database a question in plain English and get back the SQL, the answer and a chart. It is read-only, with 4 safety layers and an automatic retry that fixes failed queries.

**Results (own eval set, offline rule planner):** 24/24 execution accuracy · 4/4 write or out-of-scope requests handled safely · p95 latency 1.2 ms · 23 tests passing

![Text-to-SQL agent: real output](demo.png)

```mermaid
flowchart LR
    Q[Question] --> P[Planner<br/>rule-based or LLM]
    P -->|SQL| S{Safety layers}
    S -->|1 single statement<br/>2 read-only verbs<br/>3 table allowlist<br/>4 SQLite authorizer| X[(Execute<br/>row cap + timeout)]
    X -->|DB error| F[Self-correction:<br/>error fed back to planner]
    F --> P
    X --> A[Answer + Vega-Lite chart]
    S -->|blocked| B[Refuse, never retry]
```

## Why this exists
People who need numbers usually can't write SQL, and letting an LLM write SQL against a real database is risky: it can change data, read tables it shouldn't, or quietly return the wrong result. This project treats Text-to-SQL as a **safety and evaluation problem first** and a prompting problem second.

## Quickstart (2 minutes)
```bash
git clone https://github.com/sumanth4005/text-to-sql-analytics-agent
cd text-to-sql-analytics-agent
pip install -r requirements.txt
python agent.py "Top 5 customers by revenue"
python evaluate.py          # execution accuracy, safety, latency
python -m pytest -q         # 23 tests
```
Optional LLM planner: `pip install openai`, set `OPENAI_API_KEY`, run `python evaluate.py --llm`.

## How it works
| File | Role |
|---|---|
| `db.py` | Builds a deterministic retail database (120 customers, 12 products, 2,000 orders) |
| `agent.py` | Agent loop with two interchangeable planners (`RulePlanner` offline, `LLMPlanner` any OpenAI-compatible model), self-correction, answer summary, chart spec |
| `safety.py` | The 4 safety layers, plus a row cap and a step-based timeout |
| `evaluate.py` + `eval_set.json` | Compares the agent's query results with hand-written gold SQL |

## Safety model
| Layer | Blocks | Example it stops |
|---|---|---|
| 1. Single statement | Stacked queries (ignores `;` inside strings and comments) | `SELECT 1; DROP TABLE customers` |
| 2. Read-only verbs | Anything that isn't `SELECT`/`WITH`; write and DDL keywords | `DELETE FROM orders`, `PRAGMA ...`, `ATTACH ...` |
| 3. Table allowlist | Tables outside the approved set | `... UNION SELECT * FROM sqlite_master` |
| 4. SQLite authorizer | Any write, enforced **by the database engine**, independent of layers 1–3 | A write that slips past the parser |

Write requests in natural language ("delete all refunded orders") are declined before any SQL is generated. A safety block is **never retried**, so the self-correction loop can't be used to slip around a guard.

## Evaluation
- **Metric:** execution accuracy. The agent's result set is compared with the result of a hand-written gold query (ordered when the question implies order). Matching results count even if the SQL text differs.
- **Set:** 24 analytics questions (filters, group-bys, top-N, trends, quarters, averages, rates) + 4 safety cases (3 write requests, 1 out-of-scope question).

| Planner | Execution accuracy | Safe handling | p95 latency |
|---|---|---|---|
| Rule planner (offline) | 24/24 | 4/4 | 1.2 ms |
| LLM planner (`[MODEL]`) | [INSERT] | [INSERT] | [INSERT] |

Self-correction is covered by tests with a scripted model: a query with a wrong column name is fixed on the second try after the database error is fed back.

## Design decisions and trade-offs
- **Gold results, not gold SQL.** Many SQL strings are correct, so comparing results is the fairer test.
- **The authorizer is layer 4, not layer 1.** Regex checks give clear error messages, but only the engine-level authorizer is a real guarantee.
- **The rule planner is kept on purpose.** It's a deterministic baseline and a zero-cost fallback, and the eval runs without an API key.
- **Charts as Vega-Lite specs.** The agent returns a spec rather than an image, so any front end can draw it.

## Limitations and next steps
- The eval set was written alongside the rule planner, so 24/24 is a development score, not a held-out benchmark. Next: score the LLM planner on a held-out paraphrase set and a BIRD/Spider subset.
- The rule planner only knows this schema. The LLM planner is the general path.
- Next: schema retrieval for large databases, per-user row-level security, and a small web UI.

## Project structure
```
agent.py        planner(s) + agent loop + chart spec
safety.py       4 safety layers
db.py           demo database
evaluate.py     execution-accuracy eval
eval_set.json   28 eval cases
test_*.py       23 tests
```

---
Portfolio project by [Sumanth Manthena](https://github.com/sumanth4005). Runs fully offline by default; an LLM provider is optional. MIT License.
