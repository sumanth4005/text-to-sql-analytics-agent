"""Builds a small, deterministic retail database (SQLite) for the demo and the eval."""
import random
import sqlite3
from datetime import date, timedelta

SCHEMA = """
CREATE TABLE customers (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    region TEXT NOT NULL,          -- North, South, East, West
    signup_date TEXT NOT NULL      -- YYYY-MM-DD
);
CREATE TABLE products (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    category TEXT NOT NULL,        -- Electronics, Home, Sports, Books
    price REAL NOT NULL
);
CREATE TABLE orders (
    id INTEGER PRIMARY KEY,
    customer_id INTEGER NOT NULL REFERENCES customers(id),
    product_id INTEGER NOT NULL REFERENCES products(id),
    quantity INTEGER NOT NULL,
    order_date TEXT NOT NULL,      -- YYYY-MM-DD
    status TEXT NOT NULL           -- completed, refunded, pending
);
"""

REGIONS = ["North", "South", "East", "West"]
PRODUCTS = [
    ("Laptop", "Electronics", 1200.0), ("Headphones", "Electronics", 150.0),
    ("Monitor", "Electronics", 300.0), ("Desk Lamp", "Home", 45.0),
    ("Coffee Maker", "Home", 90.0), ("Blender", "Home", 70.0),
    ("Yoga Mat", "Sports", 30.0), ("Dumbbells", "Sports", 60.0),
    ("Running Shoes", "Sports", 110.0), ("Novel", "Books", 18.0),
    ("Cookbook", "Books", 25.0), ("Textbook", "Books", 95.0),
]
FIRST = ["Ava", "Liam", "Mia", "Noah", "Zoe", "Ethan", "Ivy", "Owen", "Leah", "Ravi",
         "Anya", "Kai", "Nora", "Arjun", "Ella", "Omar", "Sara", "Theo", "Lina", "Max"]
LAST = ["Patel", "Smith", "Garcia", "Kim", "Nguyen", "Brown", "Lopez", "Reddy", "Chen", "Davis"]


def build(path: str = ":memory:", seed: int = 42) -> sqlite3.Connection:
    rng = random.Random(seed)
    conn = sqlite3.connect(path)
    conn.executescript(
        "DROP TABLE IF EXISTS orders; DROP TABLE IF EXISTS products; DROP TABLE IF EXISTS customers;"
    )
    conn.executescript(SCHEMA)
    for i in range(1, 121):
        name = f"{rng.choice(FIRST)} {rng.choice(LAST)}"
        signup = date(2024, 1, 1) + timedelta(days=rng.randrange(0, 600))
        conn.execute("INSERT INTO customers VALUES (?,?,?,?)",
                     (i, name, rng.choice(REGIONS), signup.isoformat()))
    conn.executemany("INSERT INTO products VALUES (?,?,?,?)",
                     [(i + 1, *p) for i, p in enumerate(PRODUCTS)])
    statuses = ["completed"] * 8 + ["refunded", "pending"]
    for i in range(1, 2001):
        d = date(2025, 1, 1) + timedelta(days=rng.randrange(0, 365))
        conn.execute("INSERT INTO orders VALUES (?,?,?,?,?,?)",
                     (i, rng.randint(1, 120), rng.randint(1, len(PRODUCTS)),
                      rng.randint(1, 4), d.isoformat(), rng.choice(statuses)))
    conn.commit()
    return conn


def schema_text() -> str:
    return SCHEMA.strip()


if __name__ == "__main__":
    build("retail.db")
    print("Wrote retail.db")
