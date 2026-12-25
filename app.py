"""
app.py - Main entry point for Sentinel AI Security & Hardware Telemetry Suite.
"""

import sys
from pathlib import Path

# Ensure project root is always first in sys.path regardless of launch cwd
PROJECT_ROOT = Path(__file__).resolve().parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

if __name__ == "__main__":
    if len(sys.argv) >= 2 and sys.argv[1] == "--compute-worker":
        from core.compute import emit, run_worker

        if len(sys.argv) != 5:
            emit(
                event="error",
                message=(
                    "Invalid compute worker arguments; expected: "
                    "--compute-worker <kind> <seconds> <load>"
                ),
            )
            sys.exit(1)
        try:
            seconds = int(sys.argv[3])
            load = int(sys.argv[4])
        except ValueError:
            emit(
                event="error",
                message="Compute worker seconds and load must be integers",
            )
            sys.exit(1)
        sys.exit(run_worker(sys.argv[2], seconds, load))
    from ui.dashboard import main

    main()
