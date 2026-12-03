"""Module entry point for `python -m sql_whatif_proxy`."""

from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())
