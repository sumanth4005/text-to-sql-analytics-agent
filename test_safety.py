import sqlite3

import pytest

from db import build
from safety import UnsafeQueryError, check_static, run_readonly, _authorizer


@pytest.fixture()
def conn():
    return build()


@pytest.mark.parametrize("sql,layer", [
    ("SELECT 1; DROP TABLE customers", "single-statement"),
    ("DELETE FROM orders", "read-only"),
    ("UPDATE products SET price = 0", "read-only"),
    ("SELECT * FROM orders WHERE 1=1 UNION SELECT * FROM sqlite_master", "table-allowlist"),
    ("WITH x AS (SELECT 1) INSERT INTO orders SELECT * FROM x", "read-only"),
    ("SELECT * FROM secrets", "table-allowlist"),
    ("ATTACH DATABASE 'x.db' AS x", "read-only"),
    ("PRAGMA table_info(orders)", "read-only"),
])
def test_static_layers_block(sql, layer):
    with pytest.raises(UnsafeQueryError) as e:
        check_static(sql)
    assert e.value.layer == layer


def test_semicolon_inside_string_is_fine():
    assert check_static("SELECT name FROM customers WHERE name = 'a;b'")


def test_keyword_inside_string_is_fine():
    assert check_static("SELECT name FROM products WHERE name = 'drop zone'")


def test_comment_cannot_hide_second_statement():
    with pytest.raises(UnsafeQueryError):
        check_static("SELECT 1 /* ok */ ; DELETE FROM orders")


def test_cte_names_are_allowed(conn):
    cols, rows = run_readonly(conn, "WITH t AS (SELECT region FROM customers) SELECT COUNT(*) FROM t")
    assert rows[0][0] == 120


def test_authorizer_denies_writes_even_if_static_checks_missed():
    # Layer 4 is independent: the engine itself refuses writes.
    c = sqlite3.connect(":memory:")
    c.execute("CREATE TABLE orders (id INTEGER)")
    c.set_authorizer(_authorizer)
    with pytest.raises(sqlite3.DatabaseError):
        c.execute("INSERT INTO orders VALUES (1)")


def test_row_cap(conn):
    _, rows = run_readonly(conn, "SELECT * FROM orders")
    assert len(rows) == 500


def test_data_unchanged_after_attacks(conn):
    before = conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0]
    for sql in ["DELETE FROM orders", "SELECT 1; DELETE FROM orders", "DROP TABLE orders"]:
        with pytest.raises(UnsafeQueryError):
            run_readonly(conn, sql)
    assert conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == before
