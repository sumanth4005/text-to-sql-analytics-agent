from types import SimpleNamespace

import pytest

from agent import Agent, LLMPlanner, RulePlanner
from db import build
from evaluate import main as run_eval


@pytest.fixture()
def conn():
    return build()


def test_revenue_by_region_returns_chart(conn):
    r = Agent(conn).ask("Revenue by region")
    assert r.status == "ok" and len(r.rows) == 4
    assert r.chart and r.chart["mark"] == "bar"


def test_monthly_trend_is_a_line_chart(conn):
    r = Agent(conn).ask("Monthly revenue trend")
    assert len(r.rows) == 12 and r.chart["mark"] == "line"


def test_write_request_is_declined(conn):
    r = Agent(conn).ask("Please delete every refunded order")
    assert r.status == "declined" and r.sql is None


def test_unknown_question_fails_safely(conn):
    r = Agent(conn).ask("What is the weather in Dallas?")
    assert r.status == "error"


class FakeLLM:
    """Returns scripted SQL, one per call, and records the feedback it was given."""

    def __init__(self, outputs):
        self.outputs, self.feedback = list(outputs), []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, model, messages, temperature):
        self.feedback.append(messages[-1]["content"] if len(messages) > 2 else None)
        msg = SimpleNamespace(content=self.outputs.pop(0))
        return SimpleNamespace(choices=[SimpleNamespace(message=msg)])


def test_self_correction_recovers_from_bad_sql(conn):
    fake = FakeLLM(["SELECT nme FROM customers LIMIT 1", "SELECT name FROM customers LIMIT 1"])
    r = Agent(conn, LLMPlanner(client=fake)).ask("Give me one customer name")
    assert r.status == "ok" and r.attempts == 2
    assert "no such column" in fake.feedback[1]


def test_safety_block_is_never_retried(conn):
    fake = FakeLLM(["DELETE FROM orders", "SELECT 1"])
    r = Agent(conn, LLMPlanner(client=fake)).ask("Show me order counts")
    assert r.status == "blocked" and r.attempts == 1


def test_llm_code_fences_are_stripped(conn):
    fake = FakeLLM(["```sql\nSELECT COUNT(*) FROM customers\n```"])
    r = Agent(conn, LLMPlanner(client=fake)).ask("How many customers?")
    assert r.rows == [(120,)]


def test_eval_meets_bar():
    ok, total, safe_ok, safe_total = run_eval()
    assert ok == total and safe_ok == safe_total
