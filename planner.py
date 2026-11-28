"""Desktop access to the calculation engine compiled into the iPhone app."""

import json
import os
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parent


def run_planner(snapshot=None, operation="optimize"):
    """Run defaults, regenerate, analyze or optimize using native snapshot JSON."""
    if operation not in {"defaults", "regenerate", "analyze", "optimize"}:
        raise ValueError(f"Unknown planner operation: {operation}")
    binary = os.environ.get("NIGHTCURVE_ENGINE")
    if not binary:
        subprocess.run(["make", "-s", "engine"], cwd=ROOT, check=True)
        binary = ROOT / ".build" / "nightcurve"
    process = subprocess.run(
        [binary, operation], input=json.dumps(snapshot, allow_nan=False),
        capture_output=True, text=True,
    )
    if process.returncode < 0:
        raise RuntimeError(f"Planner terminated by signal {-process.returncode}")
    if process.returncode:
        raise ValueError(process.stderr.strip() or "Planner rejected the input")
    return json.loads(process.stdout)
