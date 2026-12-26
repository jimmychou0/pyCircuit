"""Verify runtime plans on the prebuilt 40-core Flit mesh with independent oracles."""

import csv
import hashlib
import json
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path
from unittest.mock import patch

from run import run as run_workload

ROOT = Path(__file__).resolve().parents[1]


def transfer(name, src, dst, size=1024, start=0, interval=1):
    return {
        "ir_id": name,
        "src_core": src,
        "dst_core": dst,
        "start_cycle": start,
        "payload_bytes": size,
        "flit_interval_cycles": interval,
    }


def plan(transfers, width=64):
    return {
        "schema_version": "wse-lite-noc/1",
        "topology": {"rows": 5, "cols": 8, "order": "XY", "wrap": False},
        "injection": {
            "epoch": "reset_release_cycle_0",
            "payload_bytes_per_flit": width,
        },
        "transfers": transfers,
    }


def xy_path(src, dst):
    """Independent physical XY route including both endpoints."""
    path = [src]
    while path[-1] % 8 != dst % 8:
        path.append(path[-1] + (1 if dst % 8 > path[-1] % 8 else -1))
    while path[-1] != dst:
        path.append(path[-1] + (8 if dst > path[-1] else -8))
    return path


def run(document, hardware=None, *, trace=False, limit=20000):
    with tempfile.TemporaryDirectory(prefix="wse-flit-") as directory:
        work = Path(directory)
        source = work / "schedule.json"
        source.write_text(json.dumps(document), encoding="utf-8")
        output = work / "output"
        command = [
            sys.executable,
            str(ROOT / "scripts/run.py"),
            str(source),
            "--out-dir",
            str(output),
            "--max-cycles",
            str(limit),
        ]
        if hardware:
            config = work / "hardware.json"
            config.write_text(json.dumps(hardware), encoding="utf-8")
            command.extend(["--hardware", str(config)])
        if trace:
            command.append("--trace")
        result = subprocess.run(
            command, cwd=work, text=True, capture_output=True, timeout=180
        )
        assert result.returncode == 0, result.stderr + result.stdout
        summary = json.loads(result.stdout)
        assert json.loads((output / "summary.json").read_text()) == summary
        with (output / "transfers.csv").open(newline="") as stream:
            transfers = list(csv.DictReader(stream))
        with (output / "links.csv").open(newline="") as stream:
            links = list(csv.DictReader(stream))
        assert len({row["ir_id"] for row in transfers}) == len(transfers)
        records = {row["ir_id"]: row for row in transfers}
        events = []
        if trace:
            events = json.loads((output / "trace.perfetto.json").read_text())[
                "traceEvents"
            ]
    check_conservation(document, summary, records, links)
    return summary, records, links, events


def check_conservation(document, summary, records, links):
    width = document["injection"]["payload_bytes_per_flit"]
    expected_flits, expected_bytes = Counter(), Counter()
    sent_flits = sent_bytes = 0
    assert summary["status"] == "completed", summary
    assert summary["transfer_count"] == len(document["transfers"]) == len(records)
    for request in document["transfers"]:
        row = records[request["ir_id"]]
        size = request["payload_bytes"]
        count = (size + width - 1) // width
        sent_bytes += size
        sent_flits += count
        path = xy_path(request["src_core"], request["dst_core"])
        assert json.loads(row["route"]) == path, row
        for field in ("src_core", "dst_core", "start_cycle", "payload_bytes"):
            assert int(row[field]) == request[field], row
        assert int(row["sent_flits"]) == int(row["received_flits"]) == count, row
        assert int(row["sent_bytes"]) == int(row["received_bytes"]) == size, row
        assert int(row["first_inject_cycle"]) >= request["start_cycle"], row
        for edge in zip(path, path[1:], strict=False):
            expected_flits[edge] += count
            expected_bytes[edge] += size
    assert summary["sent_flits"] == summary["received_flits"] == sent_flits
    assert summary["sent_bytes"] == summary["received_bytes"] == sent_bytes
    assert summary["flit_hops"] == sum(expected_flits.values())
    assert summary["byte_hops"] == sum(expected_bytes.values())
    observed_flits, observed_bytes = Counter(), Counter()
    edges = set()
    for row in links:
        edge = int(row["src_core"]), int(row["dst_core"])
        assert edge not in edges, row
        edges.add(edge)
        assert len(xy_path(*edge)) == 2, row
        observed_flits[edge] = int(row["flits"])
        observed_bytes[edge] = int(row["bytes"])
    assert +observed_flits == expected_flits
    assert +observed_bytes == expected_bytes
    last = max(int(row["last_receive_cycle"]) for row in records.values())
    assert summary["last_receive_cycle"] == last
    assert summary["execution_cycles"] == last + 1
    assert set(summary["critical_transfers"]) == {
        name for name, row in records.items() if int(row["last_receive_cycle"]) == last
    }


def verify_placement_and_trace():
    shared = json.loads((ROOT / "workloads/shared.json").read_text())
    disjoint = json.loads((ROOT / "workloads/disjoint.json").read_text())
    busy, _, busy_links, _ = run(shared)
    quiet, _, quiet_links, _ = run(disjoint)
    # Empty-network traversal takes H+1 cycles after source acceptance. Each
    # 1 KiB message has 16 Flits. At Router 2 the east input wins the first tie.
    assert busy["execution_cycles"] == 37, busy
    assert quiet["execution_cycles"] == 22, quiet
    assert busy["flit_hops"] == quiet["flit_hops"] == 144
    assert busy["byte_hops"] == quiet["byte_hops"] == 9216
    assert max(int(row["busy_cycles"]) for row in busy_links) == 32
    assert max(int(row["busy_cycles"]) for row in quiet_links) == 16
    waits = {
        (int(r["src_core"]), int(r["dst_core"])): int(r["arbitration_wait_cycles"])
        for r in busy_links
    }
    assert waits[2, 10] == busy["arbitration_wait_cycles"] == 31
    assert waits[10, 18] == 0
    assert quiet["arbitration_wait_cycles"] == 0
    _, prioritized, _, _ = run(shared, {"arbitration": "fixed"})
    assert int(prioritized["tile_002"]["last_receive_cycle"]) == 21
    # Packet arbitration holds the shared south port even between flits.
    spaced = json.loads((ROOT / "workloads/shared.json").read_text())
    spaced["transfers"][1]["flit_interval_cycles"] = 3
    _, locked, _, _ = run(spaced, {"arbitration": "packet_round_robin"})
    # East takes the output at t=3,6,...,48. West follows at 49 and first
    # arrives two cycles later. A flit-level arbiter would use the gaps.
    assert int(locked["tile_001"]["first_receive_cycle"]) == 51
    traced, rows, _, events = run(shared, trace=True)
    assert traced == busy, "observation changed the simulated execution"
    assert {
        (e["args"]["ir_id"], e["args"]["cycle"])
        for e in events
        if e["name"] == "request"
    } == {("tile_001", 0), ("tile_002", 0)}
    for request in shared["transfers"]:
        name = request["ir_id"]
        for kind, field in (("inject", "inject"), ("receive", "receive")):
            selected = [
                e
                for e in events
                if e.get("name") == kind and e.get("args", {}).get("ir_id") == name
            ]
            assert [e["args"]["seq"] for e in selected] == list(range(16))
            times = [e["args"]["cycle"] for e in selected]
            assert times == sorted(set(times))
            assert times[0] == int(rows[name][f"first_{field}_cycle"])
            assert times[-1] == int(rows[name][f"last_{field}_cycle"])
    links = [event for event in events if event.get("name") == "link"]
    assert len(links) == 144
    print(
        "PASS: shared/disjoint placement, independent link load and trace equivalence"
    )


def verify_timing_and_source_order():
    timed = plan(
        [
            transfer("local", 39, 39, size=65, start=10, interval=2),
            transfer("long", 0, 18, size=3200, start=20, interval=3),
        ]
    )
    summary, rows, _, _ = run(timed)
    for name, expected in (("local", (10, 12, 11, 13)), ("long", (20, 167, 25, 172))):
        actual = tuple(
            int(rows[name][field])
            for field in (
                "first_inject_cycle",
                "last_inject_cycle",
                "first_receive_cycle",
                "last_receive_cycle",
            )
        )
        assert actual == expected, (name, actual)
    assert rows["local"]["first_link_cycle"] in ("", "null")
    assert summary["execution_cycles"] == 173
    requests = [transfer(f"request_{i}", 0, 1, size=1, start=20) for i in range(40)]
    summary, rows, _, _ = run(plan(requests))
    for i, request in enumerate(requests):
        row = rows[request["ir_id"]]
        assert int(row["first_inject_cycle"]) == 20 + i, row
        assert int(row["last_receive_cycle"]) == 22 + i, row
    assert summary["execution_cycles"] == 62
    print(
        "PASS: future requests, partial tail, large packet and 40-request source order"
    )


def verify_input_snapshot():
    # A scheduler may write the next candidate to the same path during a run.
    with tempfile.TemporaryDirectory(prefix="wse-plan-") as directory:
        path = Path(directory) / "plan.json"
        original = json.dumps(plan([transfer("first", 0, 1, size=1)])).encode()
        path.write_bytes(original)
        launch = subprocess.run

        def submit_next(*args, **kwargs):
            path.write_text(json.dumps(plan([transfer("next", 0, 1, start=87)])))
            return launch(*args, **kwargs)

        with patch("subprocess.run", submit_next):
            summary = run_workload(path, sim=None, limit=10)
        assert summary["critical_transfers"] == ["first"]
        assert summary["input_sha256"] == hashlib.sha256(original).hexdigest()


def verify_packet_spacing_and_contention():
    # Two one-Flit packets share a source. A free one-hop path takes two
    # cycles. With eject_interval=4 the second packet waits at cycles 3..5.
    pair = plan([transfer(name, 0, 1, size=1) for name in ("first", "second")])
    for hardware, inject, receive, blocked in (
        ({}, 1, 3, 0),
        ({"inject_interval": 3}, 3, 5, 0),
        ({"eject_interval": 4}, 1, 6, 3),
    ):
        summary, rows, _, _ = run(pair, hardware)
        for name, sent, arrived in (("first", 0, 2), ("second", inject, receive)):
            assert int(rows[name]["first_inject_cycle"]) == sent, rows[name]
            assert int(rows[name]["last_receive_cycle"]) == arrived, rows[name]
        assert summary["source_queue_cycles"] == 1
        assert summary["arbitration_wait_cycles"] == 0
        assert summary["downstream_block_cycles"] == blocked

    # At cycle 2 the west and local inputs of Router 2 both request 2 -> 3.
    competing = plan(
        [transfer("west", 1, 6, size=32), transfer("local", 2, 6, size=32, start=1)]
    )
    summary, _, links, _ = run(competing)
    assert summary["source_queue_cycles"] == 0
    assert summary["arbitration_wait_cycles"] == 1
    assert [
        (int(row["src_core"]), int(row["dst_core"]))
        for row in links
        if int(row["arbitration_wait_cycles"])
    ] == [(2, 3)]
    print("PASS: cross-packet spacing, source queuing and output contention")


def verify_hardware_and_backpressure():
    document = plan([transfer("message", 0, 18, size=65)], width=32)
    base, rows, _, _ = run(document, {"payload_bytes_per_flit": 32})
    assert base["execution_cycles"] == 8
    assert int(rows["message"]["last_inject_cycle"]) == 2
    spaced, rows, _, _ = run(
        document, {"payload_bytes_per_flit": 32, "inject_interval": 3}
    )
    assert int(rows["message"]["last_inject_cycle"]) == 6
    assert spaced["execution_cycles"] == 12
    delayed, _, _, _ = run(
        document,
        {"payload_bytes_per_flit": 32, "input_depth": 8, "hop_cycles": 3},
    )
    assert delayed["execution_cycles"] == 16
    document = plan([transfer("slow_sink", 0, 18, size=4096)])
    normal, _, _, _ = run(document)
    slow, rows, _, _ = run(document, {"input_depth": 1, "eject_interval": 4})
    assert slow["execution_cycles"] > normal["execution_cycles"]
    assert slow["downstream_block_cycles"] > 0
    assert int(rows["slow_sink"]["inject_stall_cycles"]) > 0
    print(
        "PASS: payload width, injection interval, hop latency and propagated backpressure"
    )


def verify_all_nodes():
    document = plan([transfer(f"core_{i}", i, 39 - i) for i in range(40)])
    summary, rows, _, _ = run(document)
    assert summary["sent_bytes"] == 40960
    assert summary["sent_flits"] == 640
    assert {int(row["src_core"]) for row in rows.values()} == set(range(40))
    assert {int(row["dst_core"]) for row in rows.values()} == set(range(40))
    print("PASS: all 40 sources and destinations complete with no lost Flits")


if __name__ == "__main__":
    verify_placement_and_trace()
    verify_timing_and_source_order()
    verify_input_snapshot()
    verify_packet_spacing_and_contention()
    verify_hardware_and_backpressure()
    verify_all_nodes()
