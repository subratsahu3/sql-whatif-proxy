"""SQL What-If Proxy: shadow query replay, hypothetical index testing, and latency diffing."""

from .engine import (
    QueryDiff,
    WorkloadReport,
    create_demo_database,
    recommend_indexes,
    run_whatif_benchmark,
)

__all__ = [
    "QueryDiff",
    "WorkloadReport",
    "create_demo_database",
    "recommend_indexes",
    "run_whatif_benchmark",
]
__version__ = "0.1.0"
