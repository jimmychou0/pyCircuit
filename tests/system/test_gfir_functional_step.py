"""Installed GFIR functional execution with scalar and table feedback."""

import json
import os
import subprocess
from pathlib import Path

import pytest

pytestmark = pytest.mark.system


def test_atomic_steps_observe_committed_rows_and_stop(tmp_path):
    prefix = os.environ.get("PYC_TOOLCHAIN_ROOT")
    if not prefix:
        pytest.skip("installed compiler/runtime required")
    model = Path(__file__).parent / "fixtures" / "functional_step.gfir"
    build = tmp_path / "build"
    replay = tmp_path / "inputs.json"
    initial = {"total": 1, "rows": [3, 7, 11]}

    def run(steps, start=initial):
        replay.write_text(json.dumps({"initial": start, "steps": steps}))
        result = subprocess.run(
            [
                str(Path(prefix) / "bin/pycircuit"),
                "run",
                str(model),
                "--input-stage",
                "gfir",
                "--execution",
                "functional",
                "--inputs",
                str(replay),
                "--build-dir",
                str(build),
                "--toolchain",
                prefix,
            ],
            capture_output=True,
            text=True,
            timeout=180,
        )
        report = build / "results.json"
        assert report.is_file(), result.stdout + result.stderr
        return result.returncode, json.loads(report.read_text())

    first = {"read": 1, "write": 0, "update": 1, "data": 9}
    skipped = {"read": 0, "write": 3, "update": 0, "data": 88}
    terminal = {"read": 2, "write": 1, "update": 1, "data": 12}
    rc, result = run([first, skipped, terminal, first])
    assert rc == 0 and result["status"] == "success"
    assert result["committed_steps"] == 3 and result["failure"] is None
    assert [(r["old_row"], r["next"], r["done"]) for r in result["outputs"]] == [
        (7, 8, 0),
        (9, 17, 0),
        (11, 28, 1),
    ]
    assert result["state"] == {"total": 28, "rows": [9, 12, 11]}

    # A failing second write discards its scalar candidate and publishes no row.
    rc, aborted = run([first, dict(terminal, write=3)])
    assert rc != 0
    assert aborted["status"] == "failed" and aborted["failure"] is not None
    assert aborted["committed_steps"] == 1
    assert aborted["outputs"] == result["outputs"][:1]
    assert aborted["state"] == {"total": 8, "rows": [9, 7, 11]}

    rc, resumed = run([skipped, terminal], start=aborted["state"])
    assert rc == 0
    assert resumed["outputs"] == result["outputs"][1:]
    assert resumed["state"] == result["state"]
