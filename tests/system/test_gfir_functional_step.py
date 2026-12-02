"""Installed GFIR functional execution with scalar and table feedback."""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.system


@pytest.fixture
def run_functional(tmp_path):
    prefix = os.environ.get("PYC_TOOLCHAIN_ROOT")
    if not prefix:
        pytest.skip("installed compiler/runtime required")

    def run(model, build, start, steps):
        fixture = Path(__file__).resolve().parent / "fixtures" / model
        replay = tmp_path.resolve() / "inputs.json"
        replay.write_text(json.dumps({"initial": start, "steps": steps}))
        return subprocess.run(
            [
                str(Path(prefix) / "bin/pycircuit"),
                "run",
                str(fixture),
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

    return run


def test_atomic_steps_observe_committed_rows_and_stop(tmp_path, run_functional):
    build = tmp_path.resolve() / "build"
    initial = {"total": 1, "rows": [3, 7, 11]}
    report = build / "results.json"

    def run(steps, start=initial, *, output=build):
        return run_functional("functional_step.gfir", output, start, steps)

    def result(process):
        assert report.is_file(), process.stdout + process.stderr
        return process.returncode, json.loads(report.read_text())

    first = {"read": 1, "write": 0, "update": 1, "data": 9}
    skipped = {"read": 0, "write": 3, "update": 0, "data": 88}
    terminal = {"read": 2, "write": 1, "update": 1, "data": 12}
    rc, complete = result(run([first, skipped, terminal, first]))
    assert rc == 0 and complete["status"] == "success"
    assert complete["committed_steps"] == 3 and complete["failure"] is None
    assert [(r["old_row"], r["next"], r["done"]) for r in complete["outputs"]] == [
        (7, 8, 0),
        (9, 17, 0),
        (11, 28, 1),
    ]
    assert complete["state"] == {"total": 28, "rows": [9, 12, 11]}

    for wrong_step, failure in (
        (dict(terminal, write=3), "table_write_range"),
        (dict(terminal, read=3), "unsupported_known_path"),
    ):
        rc, aborted = result(run([first, wrong_step]))
        assert rc != 0
        assert aborted["status"] == "failed" and aborted["failure"] == failure
        assert aborted["committed_steps"] == 1
        assert aborted["outputs"] == complete["outputs"][:1]
        assert aborted["state"] == {"total": 8, "rows": [9, 7, 11]}

    rc, resumed = result(run([skipped, terminal], start=aborted["state"]))
    assert rc == 0
    assert resumed["outputs"] == complete["outputs"][1:]
    assert resumed["state"] == complete["state"]

    copied = tmp_path.resolve() / "copied"
    shutil.copytree(build, copied)
    rejected = run([first], output=copied)
    assert rejected.returncode != 0
    assert "different CMake source" in rejected.stderr
    assert json.loads(report.read_text()) == resumed

    # An invalid input in an owned build cannot expose a prior successful run.
    rejected = run([dict(first, update=2)])
    assert rejected.returncode != 0 and not report.exists()
    assert (
        json.loads((build / "run-execution.json").read_text())["status"] == "incomplete"
    )


def test_closed_atomic_steps_allocate_for_committed_prefix(tmp_path, run_functional):
    build = tmp_path.resolve() / "build"
    process = run_functional(
        "functional_closed_step.gfir", build, {"total": 0}, sys.maxsize
    )
    assert process.returncode == 0, process.stdout + process.stderr
    assert json.loads((build / "results.json").read_text()) == {
        "status": "success",
        "committed_steps": 2,
        "outputs": [{"next": 1, "done": 0}, {"next": 2, "done": 1}],
        "state": {"total": 2},
        "failure": None,
    }
