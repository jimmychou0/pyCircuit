"""Execute a compiler-verified atomic transition against a finite input stream."""

from __future__ import annotations

import hashlib
import json
import os
import re
import struct
import sys
import tempfile
import time
from pathlib import Path

from ._driver import _DriverError
from ._emit import emit_command
from ._generated_bundle import (
    _load_generated_bundle,
    _reject_duplicate_keys,
    _reject_nonfinite,
)
from ._model_run import _write
from ._publication import _paths_conflict, _publication_owner_generated
from ._publication_fs import _PublicationFileSystem
from ._run import _check_cmake_source, _invoke
from ._source_capture import _read_stable_file_bytes

_PROTOCOL = "atomic_step_v1"
_WORD = struct.Struct("<Q")

# Timing starts after request decoding and includes recording
# the complete ordered result and every state write. File I/O is outside it.
_DRIVER = r"""
#include "pycircuit_system.hpp"

#include <array>
#include <chrono>
#include <cstdint>
#include <fstream>
#include <iostream>
#include <memory>
#include <stdexcept>
#include <type_traits>
#include <vector>

using Inputs = pyc_root::pyc_known_inputs;
using Outputs = pyc_root::pyc_known_outputs;
using Word = std::uint64_t;

Word readWord(std::istream &in) {
  unsigned char bytes[8];
  if (!in.read(reinterpret_cast<char *>(bytes), sizeof bytes))
    throw std::runtime_error("incomplete functional input");
  Word word = 0;
  for (unsigned i = 0; i != sizeof bytes; ++i)
    word |= Word(bytes[i]) << (8 * i);
  return word;
}

void writeWord(std::ostream &out, Word word) {
  unsigned char bytes[8];
  for (unsigned i = 0; i != sizeof bytes; ++i)
    bytes[i] = static_cast<unsigned char>(word >> (8 * i));
  out.write(reinterpret_cast<const char *>(bytes), sizeof bytes);
}

void execute(std::istream &in, std::ostream &out) {
  const Word requested = readWord(in);
@INITIAL@
@REQUESTS@
  if (in.peek() != std::char_traits<char>::eof())
    throw std::runtime_error("trailing functional input");
  std::vector<Outputs> events;
  Word status = 0;
  const auto begin = std::chrono::steady_clock::now();
  for (Word step = 0; step != requested; ++step) {
    Outputs candidate{};
    if (!pyc_root::pyc_try_evaluate_known(Inputs{@ARGUMENTS@}, candidate)) {
      status = 1;
      break;
    }
@CHECKS@
    events.push_back(candidate);
@COMMITS@
@STOP@
  }
  const auto elapsed = std::chrono::duration_cast<std::chrono::nanoseconds>(
      std::chrono::steady_clock::now() - begin).count();
  writeWord(out, status);
  writeWord(out, events.size());
  writeWord(out, elapsed);
  for (const auto &event : events) {
@RESULTS@
  }
@STATE@
  if (!out.flush())
    throw std::runtime_error("incomplete functional output");
}

int main(int argc, char **argv) {
  if (argc != 3) return 2;
  try {
    std::ifstream in(argv[1], std::ios::binary);
    std::ofstream out(argv[2], std::ios::binary);
    execute(in, out);
  } catch (const std::exception &error) {
    std::cerr << error.what() << '\n';
    return 1;
  }
}
"""


def _driver_source(plan):
    inputs, outputs = plan["inputs"], plan["outputs"]
    scalar_states = {binding["input"]: binding["next"] for binding in plan["state"]}
    table_states = {binding["input"]: binding for binding in plan["tables"]}
    external = {
        index: ordinal
        for ordinal, index in enumerate(
            index
            for index, port in enumerate(inputs)
            if not port["rows"] and index not in scalar_states
        )
    }
    init, args, checks, commits, results, state = [], [], [], [], [], []

    def candidate(index):
        return "candidate." + outputs[index]["wire"]

    for index, port in enumerate(inputs):
        wire, width, rows = port["wire"], port["width"], port["rows"]
        name = f"port_{index}"
        if rows:
            init.extend(
                [
                    f"  using Row_{index} = gfsim::wire<gfsim::Bits<{width}>>;",
                    f"  auto storage_{index} = std::make_unique<std::remove_cvref_t<decltype(Inputs::{wire})>>();",
                    f"  auto &{name} = *storage_{index};",
                    f"  for (std::size_t i = 0; i < {rows}; ++i)",
                    f"    {name}.element(i) = Row_{index}::known(gfsim::Bits<{width}>{{readWord(in)}});",
                ]
            )
            args.append(name)
            if index in table_states:
                binding = table_states[index]
                enabled = candidate(binding["enable"])
                row = candidate(binding["index"])
                value = candidate(binding["value"])
                checks.append(
                    f"    if ({enabled} && {row} >= {rows}) {{ status = 2; break; }}"
                )
                commits.extend(
                    [
                        f"    if ({enabled})",
                        f"      {name}.element({row}) = Row_{index}::known(gfsim::Bits<{width}>{{{value}}});",
                    ]
                )
                state.extend(
                    [
                        f"  for (std::size_t i = 0; i < {rows}; ++i)",
                        f"    writeWord(out, {name}.element(i).value().word(0));",
                    ]
                )
        elif index in scalar_states:
            init.append(
                f"  auto {name} = static_cast<decltype(Inputs::{wire})>(readWord(in));"
            )
            args.append(name)
            commits.append(f"    {name} = {candidate(scalar_states[index])};")
            state.append(f"  writeWord(out, {name});")
        else:
            args.append(
                f"static_cast<decltype(Inputs::{wire})>(requests[step][{external[index]}])"
            )
    results.extend(f"    writeWord(out, event.{port['wire']});" for port in outputs)
    requests = ""
    if external:
        requests = (
            f"  using Request = std::array<Word, {len(external)}>;\n"
            "  std::vector<Request> requests;\n"
            '  if (requested > requests.max_size()) throw std::runtime_error("too many requests");\n'
            "  requests.resize(requested);\n"
            "  for (auto &row : requests) for (auto &port : row) port = readWord(in);"
        )
    stop = plan["stop"]
    substitutions = {
        "INITIAL": "\n".join(init),
        "REQUESTS": requests,
        "ARGUMENTS": ", ".join(args),
        "CHECKS": "\n".join(checks),
        "COMMITS": "\n".join(commits),
        "STOP": f"    if ({candidate(stop)}) break;" if stop is not None else "",
        "RESULTS": "\n".join(results),
        "STATE": "\n".join(state),
    }
    return re.sub(r"@([A-Z]+)@", lambda match: substitutions[match[1]], _DRIVER)


def _state_inputs(plan):
    mutable = {binding["input"] for binding in [*plan["state"], *plan["tables"]]}
    return [
        (port, index in mutable)
        for index, port in enumerate(plan["inputs"])
        if port["rows"] or index in mutable
    ]


def _word(value, port):
    if type(value) is not int or not 0 <= value < 1 << port["width"]:
        raise _DriverError(
            f"functional input {port['name']} requires an integer fitting Bits<{port['width']}>"
        )
    return _WORD.pack(value)


def _requests(plan, request_bytes, stream):
    replay = json.loads(
        request_bytes,
        object_pairs_hook=_reject_duplicate_keys,
        parse_constant=_reject_nonfinite,
    )
    if type(replay) is not dict or set(replay) != {"initial", "steps"}:
        raise _DriverError("functional replay requires initial and steps")
    state = _state_inputs(plan)
    initial, steps = replay["initial"], replay["steps"]
    state_names = {port["name"] for port, _ in state}
    external = [port for port in plan["inputs"] if port["name"] not in state_names]
    if type(initial) is not dict or set(initial) != state_names:
        raise _DriverError(
            "initial values must match the declared state and Table inputs"
        )
    if type(steps) is int and not external and 0 <= steps <= sys.maxsize:
        count = steps
        steps = []
    elif type(steps) is list:
        count = len(steps)
    else:
        raise _DriverError(
            "steps requires an ordered list of input records or a count for a closed model"
        )
    stream.write(_WORD.pack(count))
    for port, _ in state:
        value = initial[port["name"]]
        if port["rows"]:
            if type(value) is not list or len(value) != port["rows"]:
                raise _DriverError(
                    f"functional Table {port['name']} requires exactly {port['rows']} rows"
                )
            for row in value:
                stream.write(_word(row, port))
        else:
            stream.write(_word(value, port))
    keys = {port["name"] for port in external}
    for step, row in enumerate(steps):
        if type(row) is not dict or set(row) != keys:
            raise _DriverError(f"steps[{step}] must match the external scalar inputs")
        for port in external:
            stream.write(_word(row[port["name"]], port))
    return count


def _result(plan, stream, requested):
    def read():
        data = stream.read(_WORD.size)
        if len(data) != _WORD.size:
            raise _DriverError("functional runner returned a truncated result")
        return _WORD.unpack(data)[0]

    status, count, elapsed = read(), read(), read()
    failures = {0: None, 1: "unsupported_known_path", 2: "table_write_range"}
    if status not in failures or count > requested or (status and count == requested):
        raise _DriverError("functional runner returned an invalid result header")
    outputs = [{port["name"]: read() for port in plan["outputs"]} for _ in range(count)]
    if not status and count < requested:
        stop = plan["stop"]
        if (
            stop is None
            or not outputs
            or not outputs[-1][plan["outputs"][stop]["name"]]
        ):
            raise _DriverError(
                "functional runner stopped without a committed stop result"
            )
    state = {
        port["name"]: [read() for _ in range(port["rows"])] if port["rows"] else read()
        for port, mutable in _state_inputs(plan)
        if mutable
    }
    if stream.read(1):
        raise _DriverError("functional runner returned trailing result data")
    return {
        "status": "failed" if status else "success",
        "committed_steps": count,
        "outputs": outputs,
        "state": state,
        "failure": failures[status],
    }, elapsed


def _load_plan(generated):
    receipt = json.loads(_read_stable_file_bytes(generated / "generated.json"))
    owner = _publication_owner_generated(
        **receipt["entry_source"],
        definition=receipt["entry"]["definition"],
        target="cpp",
    )
    snapshot = _load_generated_bundle(generated, owner=owner)
    receipt = json.loads(snapshot.receipt)
    execution = receipt.get("execution_model", {})
    if execution.get("protocol") != _PROTOCOL:
        raise _DriverError("emission did not certify a functional atomic step")
    plan = json.loads(dict(snapshot.files)["functional-plan.json"])
    # Only use compiler-emitted names as C++ identifiers. The bindings and
    # operation semantics were validated by native structured GFIR analysis.
    if any(
        re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", port["wire"]) is None
        for port in [*plan["inputs"], *plan["outputs"]]
    ):
        raise _DriverError("functional plan contains an invalid native port name")
    return plan, execution


def _verify_build_owner(fs, build, owner_path, owner):
    # Check output names before the owner receipt. Another functional process
    # always publishes ownership before it places any outputs in the directory.
    occupied = any(
        fs.kind(build / name) is not None
        for name in (
            "CMakeCache.txt",
            "generated",
            "adapter",
            "native",
            "results.json",
            "run-execution.json",
        )
    )
    if fs.kind(owner_path) is None:
        if occupied:
            raise _DriverError(
                "functional build directory overlaps existing build output"
            )
        return False
    if fs.read_json(owner_path) != owner:
        raise _DriverError(
            "functional build directory belongs to a different source or SDK"
        )
    return True


def run_atomic_step(source, inputs, build, installed, package, timeout):
    fs = _PublicationFileSystem()
    paths = tuple(path.absolute() for path in (source, inputs, build))
    normalized = tuple(fs.absolute(path) for path in paths)
    for original, canonical in zip(paths, normalized, strict=True):
        fs.assert_no_symlink_chain(original)
        if canonical != original:
            fs.assert_no_symlink_chain(canonical)
    source, inputs, build = (path.resolve() for path in normalized)
    if any(_paths_conflict(build, path) for path in (source, inputs)):
        raise _DriverError("functional build directory must be outside its inputs")
    owner_path = build / "functional-build.json"
    owner = {
        "schema": "pycircuit-atomic-step-build-v1",
        "source": str(source),
        "toolchain": str(installed),
    }
    _verify_build_owner(fs, build, owner_path, owner)
    build.mkdir(parents=True, exist_ok=True)
    lock = build / ".functional.lock"
    if fs.kind(lock) is None:
        try:
            fs.create_lock(lock)
        except FileExistsError:
            pass
    with fs.lock(lock, shared=False), tempfile.TemporaryDirectory(dir=build) as attempt:
        attempt = Path(attempt)
        if not _verify_build_owner(fs, build, owner_path, owner):
            fs.write_json_atomic(owner_path, attempt / owner_path.name, owner)

        result_path = build / "results.json"
        run_receipt = build / "run-execution.json"
        fs.remove_file(result_path)
        fs.write_json_atomic(
            run_receipt,
            attempt / run_receipt.name,
            {"schema": "pycircuit-atomic-step-run-v1", "status": "incomplete"},
        )
        fs.require_kind(source, "file")
        fs.require_kind(inputs, "file")
        requests = _read_stable_file_bytes(inputs)
        suffix = ".exe" if os.name == "nt" else ""
        emitter = installed / "bin" / f"pycircuit-emit{suffix}"
        if not emitter.is_file():
            raise _DriverError(
                "functional GFIR run requires the installed CompilerDev emitter"
            )
        adapter = build / "adapter"
        native = build / "native"
        for path in (adapter / "CMakeLists.txt", adapter / "main.cpp", native):
            fs.assert_no_symlink_chain(path)
        cache = native / "CMakeCache.txt"
        ninja = native / "build.ninja"
        if fs.kind(cache) is not None or fs.kind(ninja) is not None:
            fs.require_kind(cache, "file")
            _check_cmake_source(
                _read_stable_file_bytes(cache).decode("utf-8").splitlines(), adapter
            )
        generated = build / "generated"
        started = time.perf_counter()
        emit_command(
            final=source,
            target="cpp",
            output=generated,
            replace=True,
            atomic_step_emitter=emitter,
            timeout=timeout,
        )
        emission_seconds = time.perf_counter() - started
        plan, execution = _load_plan(generated)
        vector = attempt / "inputs.bin"
        output = attempt / "results.bin"
        with vector.open("wb") as stream:
            requested = _requests(plan, requests, stream)

        adapter.mkdir(exist_ok=True)
        _write(adapter / "main.cpp", _driver_source(plan))
        _write(
            adapter / "CMakeLists.txt",
            "cmake_minimum_required(VERSION 3.25)\n"
            "project(PycircuitFunctional LANGUAGES CXX)\n"
            "add_subdirectory(../generated generated)\n"
            "add_executable(pycircuit_step main.cpp)\n"
            "target_compile_features(pycircuit_step PRIVATE cxx_std_20)\n"
            "target_link_libraries(pycircuit_step PRIVATE pycircuit_modules)\n",
        )
        env = dict(os.environ, PYC_TOOLCHAIN_ROOT=str(installed))
        started = time.perf_counter()
        if not ninja.is_file():
            _invoke(
                [
                    "cmake",
                    "-G",
                    "Ninja",
                    "-S",
                    str(adapter),
                    "-B",
                    str(native),
                    "-DCMAKE_BUILD_TYPE=Release",
                    f"-Dpycircuit_DIR={package}",
                ],
                timeout=timeout,
                env=env,
                stdout=sys.stderr,
            )
        _invoke(
            ["cmake", "--build", str(native), "--target", "pycircuit_step"],
            timeout=timeout,
            env=env,
            stdout=sys.stderr,
        )
        build_seconds = time.perf_counter() - started
        executable = native / f"pycircuit_step{suffix}"
        started = time.perf_counter()
        _invoke(
            [str(executable), str(vector), str(output)],
            timeout=timeout,
            env=env,
        )
        process_seconds = time.perf_counter() - started
        with output.open("rb") as stream:
            result, elapsed = _result(plan, stream, requested)
        metrics = {
            "schema": "pycircuit-atomic-step-run-v1",
            "execution_model": execution,
            "status": result["status"],
            "committed_steps": result["committed_steps"],
            "requested_steps": requested,
            "native_elapsed_ns": elapsed,
            "emission_seconds": emission_seconds,
            "build_seconds": build_seconds,
            "process_seconds": process_seconds,
            "inputs_sha256": hashlib.sha256(requests).hexdigest(),
            "executable": str(executable),
        }
        fs.write_json_atomic(result_path, attempt / result_path.name, result)
        fs.write_json_atomic(run_receipt, attempt / run_receipt.name, metrics)
        if result["failure"] is not None:
            raise _DriverError(
                f"functional step {result['committed_steps']} failed: {result['failure']}"
            )
