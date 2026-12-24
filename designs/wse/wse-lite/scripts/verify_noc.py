"""Verify the NoC replay CLI using independent route and timing expectations."""

import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


# ndf: verifies=WSE-VER-005
def verify_noc():
    # (first eligible cycle, flits, interval, physical route)
    cases = {
        "wrap": (0, 3, 2, [5, 0]),
        "transit": (8, 2, 1, [10, 11, 6, 7, 13]),
        "northwest": (20, 32, 1, [1, 2, 8, 14]),
        "west": (20, 32, 1, [7, 8, 14]),
        "local": (20, 32, 2, [8, 14]),
    }
    # Fill the same ring from all six sources. A blocked ring must drain.
    for i in range(6):
        cases[f"ring{i}"] = (200, 2, 1, [(i + hop) % 6 for hop in range(4)])
    mapping = [0, 1, 2, 3, 4, 5, 7, 8, 10, 13, 14]
    config = {
        "schema_version": "noc-tile-example/0.1",
        "mock": True,
        "topology": {
            "rows": 6,
            "cols": 6,
            "order": "XY",
            "ring": "shortest",
            "core_numbering": "row_major_zero_based",
            "tie_break": "positive",
            "disabled_endpoints": [9, 11, 24, 35],
            "disabled_endpoints_can_forward": True,
        },
        "logical_to_physical": mapping,
        "injection": {
            "time_unit": "noc_cycle",
            "epoch": "reset_release_cycle_0",
            "start_cycle_kind": "absolute_earliest_injection",
            "interval_basis": "last_accepted_flit",
            "on_stall": "hold_and_retry",
            "payload_bytes_per_flit": 32,
            "header_flits": 0,
            "trailer_flits": 0,
            "packets_per_transfer": 1,
            "virtual_channel": 0,
            "implicit_wave_barrier": False,
        },
        "transfers": [
            {
                "ir_id": name,
                "ir_file": f"tile_ir/{name}.pto",
                "flow_id": index,
                "src_core": route[0],
                "dst_core": route[-1],
                "src_logical_core": mapping.index(route[0]),
                "dst_logical_core": mapping.index(route[-1]),
                "src_offset_bytes": 0,
                "dst_offset_bytes": index * 1024,
                "start_cycle": start,
                "flit_count": count,
                "flit_interval_cycles": interval,
                "payload_bytes": count * 32,
                "expected_route": route,
            }
            for index, (name, (start, count, interval, route)) in enumerate(
                cases.items()
            )
        ],
    }
    with tempfile.TemporaryDirectory(prefix="wse-noc-") as directory:
        path = Path(directory) / "sim_config.json"
        path.write_text(json.dumps(config), encoding="utf-8")
        completed = subprocess.run(
            [sys.executable, "scripts/run.py", str(path)],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=60,
        )
    assert completed.returncode == 0, completed.stdout + completed.stderr

    rows = json.loads(completed.stdout)["transfers"]
    stats = {row["ir_id"]: row for row in rows}
    assert len(rows) == len(cases) and stats.keys() == cases.keys(), rows
    for name, (start, count, interval, route) in cases.items():
        row = stats[name]
        first = row["first_inject_cycle"]
        last = row["last_inject_cycle"]
        receive = row["last_receive_cycle"]
        hops = len(route) - 1
        assert row["actual_route"] == route, row
        assert row["injected_flits"] == row["received_flits"] == count, row
        span = (count - 1) * interval
        assert first >= start and last >= first + span, row
        assert last == start + span + row["backpressure_cycles"], row
        assert receive >= last + hops, row
        if name in ("wrap", "transit"):
            assert first == start and last == start + span, row
            assert receive == last + hops and row["backpressure_cycles"] == 0, row

    shared = [stats[name] for name in ("northwest", "west", "local")]
    assert stats["local"]["backpressure_cycles"] > 0, shared
    # 96 flits cross 8 -> 14. The first possible arrival is cycle 21.
    assert max(row["last_receive_cycle"] for row in shared) >= 116, shared


if __name__ == "__main__":
    verify_noc()
    print("NoC replay verified")
