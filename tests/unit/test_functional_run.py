"""Functional runner ownership and attempt publication without native tools."""

import json

import pytest
from pycircuit._driver import _DriverError
from pycircuit._functional_run import run_atomic_step
from pycircuit._publication_fs import _PublicationFileSystemError
from pycircuit._run import run_command

pytestmark = pytest.mark.unit


def test_overlap_through_parent_segment_creates_no_artifact(tmp_path):
    home = tmp_path.resolve()
    source, inputs = home / "program.gfir", home / "inputs.json"
    source.touch()
    inputs.touch()
    sub = home / "sub"
    sub.mkdir()
    initial = set(home.iterdir())
    with pytest.raises(_DriverError, match="outside its inputs"):
        run_atomic_step(source, inputs, sub / "..", home / "sdk", home / "sdk", 1)
    assert set(home.iterdir()) == initial


def test_existing_unowned_build_creates_no_lock(tmp_path):
    home = tmp_path.resolve()
    source, inputs = home / "program.gfir", home / "inputs.json"
    source.touch()
    inputs.touch()
    build = home / "build"
    build.mkdir()
    cache = build / "CMakeCache.txt"
    cache.write_text("foreign cache")
    with pytest.raises(_DriverError, match="overlaps existing build output"):
        run_atomic_step(source, inputs, build, home / "sdk", home / "sdk", 1)
    assert list(build.iterdir()) == [cache]
    assert cache.read_text() == "foreign cache"


def test_normalized_build_path_still_rejects_symlink(tmp_path):
    home = tmp_path.resolve()
    source, inputs = home / "program.gfir", home / "inputs.json"
    source.touch()
    inputs.touch()
    target = home / "target"
    target.mkdir()
    redirect = home / "redirect"
    try:
        redirect.symlink_to(target, target_is_directory=True)
    except OSError as error:
        pytest.skip(f"cannot create a symlink: {error}")
    with pytest.raises(_PublicationFileSystemError, match="symlink or reparse point"):
        run_atomic_step(
            source,
            inputs,
            home / "missing" / ".." / redirect.name,
            home / "sdk",
            home / "sdk",
            1,
        )
    assert not list(target.iterdir())


def test_failed_input_read_discards_previous_results(tmp_path):
    home = tmp_path.resolve()
    source, inputs = home / "program.gfir", home / "inputs.json"
    source.touch()
    sdk = home / "sdk"
    build = home / "build"
    build.mkdir()
    (build / "functional-build.json").write_text(
        json.dumps(
            {
                "schema": "pycircuit-atomic-step-build-v1",
                "source": str(source),
                "toolchain": str(sdk),
            }
        )
    )
    results = build / "results.json"
    results.write_text('{"status":"success"}')
    with pytest.raises(RuntimeError, match="expected file"):
        run_atomic_step(source, inputs, build, sdk, sdk, 1)
    assert not results.exists()
    receipt = json.loads((build / "run-execution.json").read_text())
    assert receipt["status"] == "incomplete"


def test_direct_run_rejects_invalid_input_stage():
    with pytest.raises(_DriverError, match="input stage"):
        run_command(
            source="model.gfir",
            target="cpp",
            build_dir=None,
            toolchain=None,
            cycles=None,
            workers=1,
            timeout=1,
            input_stage="invalid",
        )
