"""Shadow SQLite query replay, query-plan analyzer, and hypothetical index benchmarker."""

from __future__ import annotations

import re
import sqlite3
import statistics
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterable, Sequence

_WHERE_COL_RE = re.compile(
    r"\bWHERE\b(?P<clause>.+?)(?:\bGROUP\s+BY\b|\bORDER\s+BY\b|\bLIMIT\b|;|$)",
    re.IGNORECASE | re.DOTALL,
)
_ORDER_COL_RE = re.compile(
    r"\bORDER\s+BY\b(?P<clause>.+?)(?:\bLIMIT\b|;|$)",
    re.IGNORECASE | re.DOTALL,
)
_FROM_TABLE_RE = re.compile(
    r"\bFROM\s+([`\"\[]?[A-Za-z_][A-Za-z0-9_]*[`\"\]]?)",
    re.IGNORECASE,
)
_PREDICATE_COL_RE = re.compile(
    r"(?:[A-Za-z_][A-Za-z0-9_]*\.)?([A-Za-z_][A-Za-z0-9_]*)\s*(?:=|!=|<>|>=|<=|>|<|\bIN\b|\bBETWEEN\b|\bLIKE\b)",
    re.IGNORECASE,
)


@dataclass
class QueryDiff:
    """Before/after latency and EXPLAIN QUERY PLAN comparison for a single query."""

    query_id: int
    sql: str
    baseline_ms: float
    shadow_ms: float
    speedup_factor: float
    latency_delta_ms: float
    baseline_plan: list[str]
    shadow_plan: list[str]
    had_table_scan_before: bool
    had_table_scan_after: bool
    rows_returned: int

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class WorkloadReport:
    """Complete shadow benchmark report across a workload of SQL queries."""

    db_path: str
    iterations: int
    proposed_indexes: list[str]
    total_baseline_ms: float
    total_shadow_ms: float
    overall_speedup: float
    scans_eliminated: int
    queries: list[QueryDiff]

    def to_dict(self) -> dict:
        return {
            "db_path": self.db_path,
            "iterations": self.iterations,
            "proposed_indexes": self.proposed_indexes,
            "total_baseline_ms": self.total_baseline_ms,
            "total_shadow_ms": self.total_shadow_ms,
            "overall_speedup": self.overall_speedup,
            "scans_eliminated": self.scans_eliminated,
            "queries": [q.to_dict() for q in self.queries],
        }


def _strip_ident(name: str) -> str:
    return name.strip().strip('`"[]')


def _get_schema_columns(conn: sqlite3.Connection) -> dict[str, set[str]]:
    tables = [
        row[0]
        for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        ).fetchall()
    ]
    schema: dict[str, set[str]] = {}
    for tbl in tables:
        cols = {row[1].lower() for row in conn.execute(f'PRAGMA table_info("{tbl}")').fetchall()}
        schema[tbl.lower()] = cols
    return schema


def recommend_indexes(db_path: str | Path, queries: Sequence[str]) -> list[str]:
    """Heuristically propose CREATE INDEX DDL statements from WHERE/ORDER BY predicates."""
    conn = sqlite3.connect(str(db_path))
    try:
        schema = _get_schema_columns(conn)
        existing_sql = {
            row[0].lower()
            for row in conn.execute(
                "SELECT sql FROM sqlite_master WHERE type='index' AND sql IS NOT NULL"
            ).fetchall()
        }
    finally:
        conn.close()

    candidates: list[tuple[str, tuple[str, ...]]] = []
    seen_keys: set[tuple[str, tuple[str, ...]]] = set()

    for sql in queries:
        tbl_match = _FROM_TABLE_RE.search(sql)
        if not tbl_match:
            continue
        table = _strip_ident(tbl_match.group(1)).lower()
        if table not in schema:
            continue
        valid_cols = schema[table]

        cols: list[str] = []
        where_m = _WHERE_COL_RE.search(sql)
        if where_m:
            for col in _PREDICATE_COL_RE.findall(where_m.group("clause")):
                c = col.lower()
                if c in valid_cols and c not in cols:
                    cols.append(c)

        order_m = _ORDER_COL_RE.search(sql)
        if order_m:
            for part in order_m.group("clause").split(","):
                tok = part.strip().split()[0] if part.strip() else ""
                c = _strip_ident(tok.split(".")[-1]).lower()
                if c in valid_cols and c not in cols:
                    cols.append(c)

        if cols:
            key = (table, tuple(cols[:3]))
            if key not in seen_keys:
                seen_keys.add(key)
                candidates.append(key)

    ddls: list[str] = []
    for table, cols in candidates:
        idx_name = f"idx_whatif_{table}_{'_'.join(cols)}"
        ddl = f"CREATE INDEX IF NOT EXISTS {idx_name} ON {table} ({', '.join(cols)})"
        if not any(f"on {table} ({', '.join(cols)})" in ex for ex in existing_sql):
            ddls.append(ddl)
    return ddls


def _explain_plan(conn: sqlite3.Connection, sql: str) -> list[str]:
    rows = conn.execute(f"EXPLAIN QUERY PLAN {sql}").fetchall()
    return [str(r[3]) for r in rows]


def _measure_query(conn: sqlite3.Connection, sql: str, iterations: int) -> tuple[float, int]:
    timings: list[float] = []
    row_count = 0
    for _ in range(max(1, iterations)):
        t0 = time.perf_counter()
        rows = conn.execute(sql).fetchall()
        dt = (time.perf_counter() - t0) * 1000.0
        timings.append(dt)
        row_count = len(rows)
    return statistics.median(timings), row_count


def _has_scan(plan_lines: Iterable[str]) -> bool:
    return any("SCAN " in line.upper() and "COVERING INDEX" not in line.upper() for line in plan_lines)


def run_whatif_benchmark(
    db_path: str | Path,
    queries: Sequence[str],
    *,
    proposed_indexes: Sequence[str] | None = None,
    iterations: int = 5,
) -> WorkloadReport:
    """Clone db_path into an isolated in-memory shadow DB, apply indexes, and diff latencies."""
    src_path = Path(db_path).resolve()
    if not src_path.exists():
        raise FileNotFoundError(f"SQLite database not found: {src_path}")

    clean_queries = [q.strip().rstrip(";") for q in queries if q.strip()]
    if not clean_queries:
        raise ValueError("At least one SQL query is required.")

    indexes = list(proposed_indexes) if proposed_indexes is not None else recommend_indexes(src_path, clean_queries)

    src_conn = sqlite3.connect(str(src_path))
    baseline_mem = sqlite3.connect(":memory:")
    shadow_mem = sqlite3.connect(":memory:")
    try:
        src_conn.backup(baseline_mem)
        src_conn.backup(shadow_mem)
    finally:
        src_conn.close()

    try:
        for ddl in indexes:
            shadow_mem.execute(ddl)
        shadow_mem.commit()

        diffs: list[QueryDiff] = []
        scans_eliminated = 0
        total_base = 0.0
        total_shadow = 0.0

        for idx, sql in enumerate(clean_queries, start=1):
            base_plan = _explain_plan(baseline_mem, sql)
            shad_plan = _explain_plan(shadow_mem, sql)
            base_ms, row_count = _measure_query(baseline_mem, sql, iterations)
            shad_ms, _ = _measure_query(shadow_mem, sql, iterations)

            scan_before = _has_scan(base_plan)
            scan_after = _has_scan(shad_plan)
            if scan_before and not scan_after:
                scans_eliminated += 1

            speedup = (base_ms / shad_ms) if shad_ms > 0 else 1.0
            total_base += base_ms
            total_shadow += shad_ms

            diffs.append(
                QueryDiff(
                    query_id=idx,
                    sql=sql,
                    baseline_ms=round(base_ms, 3),
                    shadow_ms=round(shad_ms, 3),
                    speedup_factor=round(speedup, 2),
                    latency_delta_ms=round(shad_ms - base_ms, 3),
                    baseline_plan=base_plan,
                    shadow_plan=shad_plan,
                    had_table_scan_before=scan_before,
                    had_table_scan_after=scan_after,
                    rows_returned=row_count,
                )
            )

        overall_speedup = (total_base / total_shadow) if total_shadow > 0 else 1.0
        return WorkloadReport(
            db_path=str(src_path),
            iterations=iterations,
            proposed_indexes=indexes,
            total_baseline_ms=round(total_base, 3),
            total_shadow_ms=round(total_shadow, 3),
            overall_speedup=round(overall_speedup, 2),
            scans_eliminated=scans_eliminated,
            queries=diffs,
        )
    finally:
        baseline_mem.close()
        shadow_mem.close()


def create_demo_database(db_path: str | Path, row_count: int = 12000) -> list[str]:
    """Create a realistic unindexed SQLite workload database and return sample queries."""
    target = Path(db_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        target.unlink()

    conn = sqlite3.connect(str(target))
    try:
        conn.execute(
            """
            CREATE TABLE events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                tenant_id INTEGER NOT NULL,
                event_type TEXT NOT NULL,
                status TEXT NOT NULL,
                latency_ms INTEGER NOT NULL,
                created_day INTEGER NOT NULL
            )
            """
        )
        rows = [
            (
                (i % 80) + 1,
                ("checkout", "login", "webhook", "refund")[i % 4],
                ("ok", "ok", "ok", "failed", "timeout")[i % 5],
                20 + (i * 17) % 900,
                1 + (i % 90),
            )
            for i in range(row_count)
        ]
        conn.executemany(
            "INSERT INTO events (tenant_id, event_type, status, latency_ms, created_day) VALUES (?, ?, ?, ?, ?)",
            rows,
        )
        conn.commit()
    finally:
        conn.close()

    return [
        "SELECT id, latency_ms FROM events WHERE tenant_id = 42 AND status = 'failed' ORDER BY created_day DESC LIMIT 50",
        "SELECT COUNT(*) FROM events WHERE event_type = 'checkout' AND status = 'timeout'",
        "SELECT tenant_id, AVG(latency_ms) FROM events WHERE created_day >= 75 GROUP BY tenant_id",
    ]
