"""Allow running the benchmark suite via `python -m benchmarks`."""

from __future__ import annotations

from benchmarks.run_benchmarks import main

if __name__ == "__main__":
    raise SystemExit(main())
