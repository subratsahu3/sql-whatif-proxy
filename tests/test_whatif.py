"""Tests for sql-whatif-proxy engine and CLI."""

from __future__ import annotations

import json
from pathlib import Path

from sql_whatif_proxy.cli import main
from sql_whatif_proxy.engine import create_demo_database, recommend_indexes, run_whatif_benchmark


def test_recommend_indexes_and_shadow_eliminates_scans(tmp_path: Path) -> None:
    db_path = tmp_path / "app.sqlite"
    queries = create_demo_database(db_path, row_count=4000)

    ddls = recommend_indexes(db_path, queries)
    assert any("ON events (tenant_id, status, created_day)" in d for d in ddls)

    report = run_whatif_benchmark(db_path, queries, iterations=3)
    assert report.scans_eliminated >= 2
    assert report.queries[0].had_table_scan_before is True
    assert report.queries[0].had_table_scan_after is False
    assert report.overall_speedup >= 1.0


def test_cli_demo_json_export(tmp_path: Path, capsys) -> None:
    out_json = tmp_path / "whatif.json"
    rc = main(["demo", "--iterations", "2", "--format", "json", "--json-out", str(out_json)])
    assert rc == 0
    data = json.loads(capsys.readouterr().out)
    assert data["scans_eliminated"] >= 2
    assert out_json.exists()
