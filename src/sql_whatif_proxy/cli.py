"""CLI for SQL What-If Proxy."""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path
from typing import Sequence

from .engine import WorkloadReport, create_demo_database, run_whatif_benchmark


def render_text_report(report: WorkloadReport) -> str:
    lines = [
        "=" * 76,
        f" SQL WHAT-IF PROXY :: {Path(report.db_path).name}",
        "=" * 76,
        f" Baseline Total : {report.total_baseline_ms:8.3f} ms",
        f" Shadow Total   : {report.total_shadow_ms:8.3f} ms  ({report.overall_speedup:.2f}x overall speedup)",
        f" Scans Removed  : {report.scans_eliminated} / {len(report.queries)}",
        "",
        " [PROPOSED HYPOTHETICAL INDEXES]",
    ]
    if report.proposed_indexes:
        for ddl in report.proposed_indexes:
            lines.append(f"   + {ddl};")
    else:
        lines.append("   (none)")

    lines.append("")
    lines.append(" [QUERY LATENCY DIFFS]")
    for q in report.queries:
        tag = "SCAN->IDX" if (q.had_table_scan_before and not q.had_table_scan_after) else "PLAN"
        lines.append(
            f"   Q{q.query_id} [{tag}] {q.baseline_ms:7.3f}ms -> {q.shadow_ms:7.3f}ms ({q.speedup_factor:5.2f}x)"
        )
        lines.append(f"      SQL   : {q.sql}")
        lines.append(f"      Before: {' | '.join(q.baseline_plan)}")
        lines.append(f"      After : {' | '.join(q.shadow_plan)}")
    lines.append("=" * 76)
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="sql-whatif-proxy", description="Shadow SQLite query replay and index advisor.")
    sub = parser.add_subparsers(dest="command")

    demo = sub.add_parser("demo", help="Create a 12k-row benchmark DB and run a shadow index comparison.")
    demo.add_argument("--iterations", type=int, default=5)
    demo.add_argument("--json-out", default=None)
    demo.add_argument("--format", choices=("text", "json"), default="text")

    bench = sub.add_parser("bench", help="Benchmark SQL queries against a SQLite DB with hypothetical indexes.")
    bench.add_argument("db", help="Path to SQLite database file.")
    bench.add_argument("--query", action="append", default=[], help="SQL query to replay (repeatable).")
    bench.add_argument("--sql-file", default=None, help="Semicolon-separated SQL workload file.")
    bench.add_argument("--index", action="append", default=None, help="Explicit CREATE INDEX DDL (auto-advises if omitted).")
    bench.add_argument("--iterations", type=int, default=5)
    bench.add_argument("--json-out", default=None)
    bench.add_argument("--format", choices=("text", "json"), default="text")

    args = parser.parse_args(list(sys.argv[1:] if argv is None else argv))
    if not args.command:
        parser.print_help()
        return 0

    try:
        if args.command == "demo":
            with tempfile.TemporaryDirectory(prefix="sql-whatif-") as tmp:
                db_path = Path(tmp) / "demo.sqlite"
                queries = create_demo_database(db_path)
                report = run_whatif_benchmark(db_path, queries, iterations=args.iterations)
        else:
            queries = list(args.query)
            if args.sql_file:
                raw = Path(args.sql_file).read_text(encoding="utf-8")
                queries.extend(q.strip() for q in raw.split(";") if q.strip())
            report = run_whatif_benchmark(
                args.db,
                queries,
                proposed_indexes=args.index,
                iterations=args.iterations,
            )
    except (FileNotFoundError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    payload = json.dumps(report.to_dict(), indent=2)
    if args.json_out:
        out = Path(args.json_out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(payload, encoding="utf-8")

    print(payload if args.format == "json" else render_text_report(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
