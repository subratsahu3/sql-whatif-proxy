# SQL What-If Proxy

**Live Interactive Website (24/7):** [https://subratsahu3.github.io/sql-whatif-proxy/](https://subratsahu3.github.io/sql-whatif-proxy/)

A zero-dependency shadow SQLite query replayer, hypothetical index advisor, and latency diff profiler.

## Features
- **Isolated Shadow Snapshots:** Clones your SQLite database into `:memory:` via `sqlite3.Connection.backup()` so your real database is never mutated.
- **Automatic Index Advisor:** Parses `WHERE` and `ORDER BY` predicates to propose candidate `CREATE INDEX` statements.
- **Before/After Query Plans & Latency Diffs:** Compares `EXPLAIN QUERY PLAN` (`SCAN` vs `SEARCH USING INDEX`) and median execution latency across configurable replay iterations.
- **Interactive Web Lab:** Experiment with hypothetical indexes in the browser or import `whatif.json` reports from the CLI.

## Quick Start

```bash
pip install -e .
sql-whatif-proxy demo --json-out whatif.json
```

Benchmark your own database:

```bash
sql-whatif-proxy bench app.sqlite \
  --query "SELECT * FROM events WHERE tenant_id = 42 AND status = 'failed'" \
  --iterations 10
```

## Run Tests

```bash
python -m pytest -v
```

## Author
Subrat Sahu ([@subratsahu3](https://github.com/subratsahu3)) — `subratsahu195@gmail.com`
