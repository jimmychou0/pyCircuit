"""Check independent results from explicit programs on prebuilt WSE meshes."""

import argparse
import csv
import json
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def run(program, *, timeout=False, hardware=None, trace=False, limit=160):
    with tempfile.TemporaryDirectory(prefix="wse-program-") as directory:
        work = Path(directory)
        if isinstance(program, Path):
            path = program
        else:
            path = work / "program.json"
            path.write_text(json.dumps(program), encoding="utf-8")
        command = [
            sys.executable,
            "scripts/run.py",
            str(path),
            "--max-cycles",
            str(limit),
        ]
        if hardware:
            config = work / "hardware.json"
            config.write_text(json.dumps(hardware), encoding="utf-8")
            command.extend(["--hardware", str(config)])
        if trace:
            output = work / "reports"
            command.extend(["--out-dir", str(output), "--trace"])
        result = subprocess.run(
            command, cwd=ROOT, capture_output=True, text=True, timeout=180
        )
        if timeout:
            assert result.returncode != 0, "waiting program unexpectedly halted"
            assert "timeout" in result.stderr.lower(), result.stderr
            return None
        assert result.returncode == 0, result.stdout + result.stderr
        state = json.loads(result.stdout)
        if trace:
            with (output / "transfers.csv").open(newline="") as stream:
                state["_transfers"] = list(csv.DictReader(stream))
            state["_events"] = json.loads((output / "trace.perfetto.json").read_text())[
                "traceEvents"
            ]
        return state


def check_core(result, core, pc, regs, counts):
    state = result["cores"][str(core)]
    assert state["halted"] is True, state
    assert state["pc"] == pc and state["counts"] == counts, state
    assert state["regs"] == regs, state


def check_copy(result, values, sender=0):
    words = list(struct.unpack("<8I", struct.pack("<8f", *values)))
    tail = int.from_bytes(struct.pack("<4f", *values[4:]), "little")
    check_core(result, sender, 4, [tail] + [0] * 7, [0] * 4)
    check_core(result, 1 - sender, 11, words, [0, 2, 0, 0])
    # Enqueue at 1/3, inject at 2/4, receive at 4/6 and write at 5/7.
    # WAIT completes at 8, eight LOADs take 9..24, and HALT is seen at 25.
    assert (result["load_cycles"], result["execution_cycles"]) == (12, 26), result


def send_tile(index, counter):
    return {
        "op": "WRITE_NOTIFY",
        "x": 1,
        "y": 1,
        "reg": 0,
        "addr": index * 16,
        "length": 16,
        "counter": counter,
    }


def receive_tiles(count, counter):
    return [
        {"op": "MOV", "reg": 0, "imm": count},
        {"op": "SUBSCRIBE", "counter": counter, "reg": 0, "spr": 0},
        {"op": "WAIT", "spr": 0},
        *({"op": "LOAD", "reg": i, "addr": i * 16} for i in range(count)),
        {"op": "HALT"},
    ]


# ndf: verifies=WSE-VER-004
def verify_mesh():
    program = json.loads((ROOT / "workloads/mesh.json").read_text())
    # This contended case checks full-Tile and partial-tail data. Network
    # timing is checked independently by Copy and the relay below.
    for shift in (0, 4):
        # Move the 65-byte destination and its STORE/LOADs together.
        for core in ("0", "8"):
            for inst in program["cores"][core]:
                if 2044 <= inst.get("addr", 0) <= 2108:
                    inst["addr"] += shift
        result = run(program)
        check_core(result, 0, 11, [33] + [0] * 7, [0] * 4)
        check_core(result, 3, 6, [8] + [0] * 7, [0] * 4)
        check_core(result, 6, 2, [99] + [0] * 7, [0] * 4)
        check_core(result, 8, 13, [0xAABBCC44, 42, 99, 33, 42, 22, 7, 8], [0, 5, 0, 0])
        for idle in (1, 2, 4, 5, 7):
            check_core(result, idle, 0, [0] * 8, [0] * 4)
        assert result["load_cycles"] == 14

    # All four neighbors inject at once. Each input of the center must progress.
    cores = {str(i): [{"op": "HALT"}] for i in range(9)}
    for i, sender in enumerate((1, 7, 5, 3)):
        cores[str(sender)] = [
            {"op": "MOV", "reg": 0, "imm": sender},
            send_tile(i, 0),
            {"op": "HALT"},
        ]
    cores["4"] = receive_tiles(4, 0)
    result = run({"cores": cores})
    check_core(result, 4, 7, [1, 7, 5, 3] + [0] * 4, [4, 0, 0, 0])

    # The legacy 2×2 input maps to nodes 0, 1, 3, 4. Both streams use 1 → 4.
    cores = {"2": [{"op": "HALT"}]}
    for sender in (0, 1):
        code = []
        for i in range(4 * sender, 4 * sender + 4):
            code.append({"op": "MOV", "reg": 0, "imm": i + 1})
            code.append(send_tile(i, 2))
        cores[str(sender)] = [*code, {"op": "HALT"}]
    cores["3"] = receive_tiles(8, 2)
    result = run({"cores": cores})
    check_core(result, 3, 11, list(range(1, 9)), [0, 0, 8, 0])
    check_core(result, 1, 8, [8] + [0] * 7, [0] * 4)


def verify_bsp():
    # Logical core 2 occupies physical node 3 in a four-core program. The
    # nonmembers may halt; only the configured group participates in BSP.
    program = {
        "bsp_groups": {"7": [0, 2]},
        "cores": {
            "0": [
                {"op": "BSP", "slot": 7},
                {"op": "ADD", "reg": 0, "imm": 7, "latency": 3},
                {"op": "BSP", "slot": 7},
                {"op": "HALT"},
            ],
            "1": [{"op": "HALT"}],
            "2": [
                {"op": "MOV", "reg": 1, "imm": 13},
                {"op": "MOV", "reg": 2, "imm": 17},
                {"op": "BSP", "slot": 7},
                {"op": "BSP", "slot": 7},
                {"op": "HALT"},
            ],
            "3": [{"op": "HALT"}],
        },
    }
    result = run(program)
    check_core(result, 0, 3, [7] + [0] * 7, [0] * 4)
    check_core(result, 2, 4, [0, 13, 17] + [0] * 5, [0] * 4)
    for idle in (1, 3):
        check_core(result, idle, 0, [0] * 8, [0] * 4)
    # Core 2 arrives at 2; both leave the first BSP at 3. Core 0 adds at
    # 4..6 and arrives at 7; both leave round two at 8 and observe HALT at 9.
    assert (result["load_cycles"], result["execution_cycles"]) == (5, 10), result

    # Core 0 enqueues at 1 and injects at 2. Four hops put the Tile in RX
    # at 7, writeback commits at 8 and WAIT retires at 9. Core 8 arrives
    # at BSP at 10; both leave at 11. ADD takes 12..15, round two leaves
    # at 17, LOAD takes 18..19 and HALT is seen at 20.
    result = run(ROOT / "workloads/bsp.json")
    check_core(result, 0, 5, [42, 7] + [0] * 6, [0] * 4)
    check_core(result, 8, 6, [1, 42] + [0] * 6, [0, 1, 0, 0])
    for idle in range(1, 8):
        check_core(result, idle, 0, [0] * 8, [0] * 4)
    assert (result["load_cycles"], result["execution_cycles"]) == (7, 21), result

    # Halting does not count as arrival for a configured member.
    program["cores"]["2"] = [{"op": "HALT"}]
    run(program, timeout=True)


def verify_bsp_5x8():
    cores = {
        str(i): [{"op": "BSP", "slot": 7}, {"op": "BSP", "slot": 7}, {"op": "HALT"}]
        for i in range(40)
    }
    cores["39"].insert(0, {"op": "ADD", "reg": 0, "imm": 39, "latency": 5})
    cores["0"].insert(1, {"op": "ADD", "reg": 0, "imm": 7, "latency": 7})
    result = run({"cores": cores, "bsp_groups": {"7": list(range(40))}})
    for core in range(40):
        pc = 3 if core in (0, 39) else 2
        value = 7 if core == 0 else 39 if core == 39 else 0
        check_core(result, core, pc, [value] + [0] * 7, [0] * 4)
    # Core 39 adds at 0..4 and arrives at 5; all 40 leave at 6. Core 0
    # adds at 7..13 and arrives at 14; all leave at 15 and observe HALT at 16.
    assert (result["load_cycles"], result["execution_cycles"]) == (4, 17), result
    print(
        "PASS: 40-core BSP fan-in and consecutive rounds with alternating late members"
    )


def relay_result(result):
    check_core(result, 0, 7, [0xCCBBAA99] + [0] * 7, [0] * 4)
    check_core(
        result,
        1,
        9,
        [1, 0x44332211, 0x88776655, 0xDDEEFF99] + [0] * 4,
        [0, 1, 0, 0],
    )
    check_core(
        result,
        2,
        8,
        [1, 0x44332211, 0x88776655, 0xAABBCC99] + [0] * 4,
        [0, 0, 1, 0],
    )
    # Nine payload bytes cross the row boundary at both destinations. The
    # final byte must replace only the low byte of the sentinel word.
    payload = bytes.fromhex("112233445566778899")
    for core in (1, 2):
        words = result["cores"][str(core)]["regs"][1:4]
        assert b"".join(word.to_bytes(4, "little") for word in words)[:9] == payload
    network = result["network"]
    assert network["sent_bytes"] == network["received_bytes"] == 18
    assert network["sent_flits"] == network["received_flits"] == 6
    assert network["network_drained"]
    rows = sorted(result["_transfers"], key=lambda row: int(row["src_core"]))
    assert [(int(r["src_core"]), int(r["dst_core"])) for r in rows] == [(0, 1), (1, 2)]
    assert all(int(r["payload_bytes"]) == 9 for r in rows)
    # Two writeback cycles, WAIT, three two-cycle LOADs, a four-cycle SRAM
    # WriteNotify, and TX acceptance precede the dependent first injection.
    assert int(rows[1]["first_inject_cycle"]) == int(rows[0]["last_receive_cycle"]) + 14
    notifications = [e["args"] for e in result["_events"] if e.get("name") == "notify"]
    assert len(notifications) == 2, notifications
    for node, counter, row in zip((1, 2), (1, 2), rows, strict=True):
        events = [
            e for e in notifications if e["node"] == node and e["counter"] == counter
        ]
        assert len(events) == 1 and events[0]["count"] == 1, events
        # The observed count changes one cycle after the second row commits.
        visible = int(row["last_receive_cycle"]) + 3
        assert events[0]["cycle"] == visible, events
        waits = [
            e["args"]["cycle"]
            for e in result["_events"]
            if e.get("name") == "wait" and e["args"]["node"] == node
        ]
        assert max(waits) == visible
    return rows


def verify_relay(*, large=False):
    document = json.loads((ROOT / "workloads/relay.json").read_text())
    if large:
        document["cores"].update({str(i): [{"op": "HALT"}] for i in range(9, 40)})
    hardware = {"payload_bytes_per_flit": 4, "input_depth": 8}
    baseline = run(document, hardware=hardware, trace=True)
    rows = relay_result(baseline)
    # Initial STOREs take 0..5; the crossing SRAM read/send takes 6..9.
    # First packet injects 10..12, receives 12..14; the dependent packet
    # injects 28..30 and receives 30..32. Final LOADs finish at 41.
    assert baseline["execution_cycles"] == 43, baseline
    assert [int(r["first_inject_cycle"]) for r in rows] == [10, 28]
    assert [int(r["last_receive_cycle"]) for r in rows] == [14, 32]
    if large:
        from verify_flit import plan, run as run_plan, transfer

        replay = plan(
            [
                transfer("first", 0, 1, size=9, start=10),
                transfer("dependent", 1, 2, size=9, start=28),
            ],
            width=4,
        )
        summary, replay_rows, _, _ = run_plan(replay, hardware)
        assert baseline["simulator_sha256"] == summary["simulator_sha256"]
        for row, name in zip(rows, ("first", "dependent"), strict=True):
            for field in (
                "first_inject_cycle",
                "last_inject_cycle",
                "first_receive_cycle",
                "last_receive_cycle",
                "route",
            ):
                assert row[field] == replay_rows[name][field], (
                    field,
                    row,
                    replay_rows[name],
                )
    else:
        delayed = run(document, hardware={**hardware, "hop_cycles": 3}, trace=True)
        slow_rows = relay_result(delayed)
        # Both one-hop transfers gain two cycles. The second request moves
        # later as a consequence of WAIT and the actual first packet arrival.
        assert delayed["execution_cycles"] == baseline["execution_cycles"] + 4
        assert (
            int(slow_rows[1]["first_inject_cycle"])
            == int(rows[1]["first_inject_cycle"]) + 2
        )
    print("PASS: data-dependent relay, cross-row payload and partial-tail preservation")


def verify_full_tile():
    # Eight senders fill successive 16-byte slices of a crossing Tile.
    # Local STOREs initially keep core 0's RX full. A single notification
    # on core 8 must make all 16 Flits of the forwarded Tile visible.
    expected = bytes(1 + (i * 37 + i // 13 + 7) % 255 for i in range(1024))
    cores = {
        "0": [
            *[{"op": "STORE", "reg": 1, "addr": 4096}] * 16,
            {"op": "MOV", "reg": 0, "imm": 64},
            {"op": "SUBSCRIBE", "counter": 0, "reg": 0, "spr": 0},
            {"op": "WAIT", "spr": 0},
            {
                "op": "WRITE_NOTIFY",
                "src": 1020,
                "length": 1024,
                "x": 2,
                "y": 2,
                "addr": 2044,
                "counter": 2,
            },
            {"op": "HALT"},
        ]
    }
    for source in range(1, 9):
        code = []
        for offset in range(16 * (source - 1), 1024, 128):
            value = int.from_bytes(expected[offset : offset + 16], "little")
            code.append({"op": "MOV", "reg": 0, "imm": hex(value)})
            code.append(
                {
                    "op": "WRITE_NOTIFY",
                    "reg": 0,
                    "length": 16,
                    "x": 0,
                    "y": 0,
                    "addr": 1020 + offset,
                    "counter": 0,
                }
            )
        cores[str(source)] = [*code, {"op": "HALT"}]
    # Eight registers expose 32 bytes per run. Vary only the final LOADs.
    receiver = [
        *cores["8"][:-1],
        {"op": "MOV", "reg": 0, "imm": 1},
        {"op": "SUBSCRIBE", "counter": 2, "reg": 0, "spr": 0},
        {"op": "WAIT", "spr": 0},
    ]
    for offset in range(0, 1024, 32):
        cores["8"] = [
            *receiver,
            *(
                {"op": "LOAD", "reg": i, "addr": 2044 + offset + 4 * i}
                for i in range(8)
            ),
            {"op": "HALT"},
        ]
        result = run({"cores": cores}, limit=300, trace=offset == 0)
        if offset == 0:
            assert any(
                e["name"] == "blocked" and e["args"]["node"] == e["args"]["other"] == 0
                for e in result["_events"]
            )
        assert result["network"]["network_drained"]
        assert result["cores"]["0"]["counts"] == [64, 0, 0, 0]
        dest = result["cores"]["8"]
        assert dest["counts"] == [0, 0, 1, 0]
        assert (
            struct.pack("<8I", *dest["regs"]) == expected[offset : offset + 32]
        ), offset
    print("PASS: RX backpressure and all 1024 bytes after cross-row forwarding")


def verify_exchange_5x8():
    result = run(ROOT / "workloads/mesh_5x8.json", limit=60000)
    for core in range(40):
        check_core(result, core, 5, [0, 50] + [0] * 6, [0, 50, 0, 0])
    network = result["network"]
    assert network["sent_bytes"] == network["received_bytes"] == 40 * 50 * 1024
    assert network["sent_flits"] == network["received_flits"] == 40 * 50 * 16
    assert network["network_drained"]
    print("PASS: 40 cores complete 50 data exchanges each on the Flit mesh")


# ndf: verifies=WSE-VER-002,WSE-VER-003
def verify_programs():
    example = ROOT / "workloads/copy.json"
    values = [1, -2.5, 3.25, 4, 5, 6, 7, -8]
    check_copy(run(example), values)

    reverse = json.loads(example.read_text())
    cores = reverse["cores"]
    cores["0"], cores["1"] = cores["1"], cores["0"]
    cores["0"][2] = {"op": "WAIT_ANY", "reg": 7, "mask": 8}
    cores["1"][0]["imm"] = "0x4080000040500000c0200000c1100000"
    check_copy(run(reverse), [-9, *values[1:]], sender=1)

    # Subscribe after both writebacks, then reuse SPR3. All subscriptions
    # are immediately due and must each produce one consumable event.
    pending = json.loads(example.read_text())
    pending["cores"]["1"] = [
        {"op": "ADD", "reg": 0, "imm": 1, "latency": 10},
        {"op": "SUBSCRIBE", "counter": 1, "reg": 0, "spr": 3},
        {"op": "WAIT", "spr": 3},
        {"op": "SUBSCRIBE", "counter": 1, "reg": 0, "spr": 3},
        {"op": "SUBSCRIBE", "counter": 1, "reg": 0, "spr": 1},
        {"op": "WAIT_ANY", "mask": 10, "reg": 1},
        {"op": "WAIT_ANY", "mask": 10, "reg": 2},
        {"op": "HALT"},
    ]
    assert run(pending)["cores"]["1"]["regs"][1:3] == [1, 3]
    pending["cores"]["1"].insert(-1, {"op": "WAIT_ANY", "mask": 10, "reg": 3})
    run(pending, timeout=True)

    # Cycle 7 consumes SPR3 while the second Tile notifies SPR1.
    # The new event must remain available to the next instruction.
    overlap = json.loads(example.read_text())
    overlap["cores"]["0"][3]["counter"] = 2
    overlap["cores"]["1"] = [
        {"op": "MOV", "reg": 0, "imm": 1},
        {"op": "SUBSCRIBE", "counter": 1, "reg": 0, "spr": 3},
        {"op": "SUBSCRIBE", "counter": 2, "reg": 0, "spr": 1},
        {"op": "ADD", "reg": 0, "imm": 1, "latency": 4},
        {"op": "WAIT_ANY", "mask": 10, "reg": 1},
        {"op": "WAIT_ANY", "mask": 10, "reg": 2},
        {"op": "HALT"},
    ]
    assert run(overlap)["cores"]["1"]["regs"][1:3] == [3, 1]

    arithmetic = [
        {"op": "MOV", "reg": 0, "imm": 0},
        {"op": "MOV", "reg": 1, "imm": 0},
        {"op": "ADD", "reg": 0, "imm": 7, "latency": 1},
        {"op": "ADD", "reg": 1, "imm": 1},
        {"op": "BNE", "reg": 1, "imm": 3, "target": 2},
        {"op": "MUL", "reg": 0, "imm": 5, "latency": 2},
        {"op": "JMP", "target": 8},
        {"op": "MOV", "reg": 0, "imm": 999},
        {"op": "STORE", "reg": 0, "addr": 128},
        {"op": "LOAD", "reg": 2, "addr": 128},
        {"op": "HALT"},
    ]
    cycles = []
    for latency in (1, 4):
        arithmetic[2]["latency"] = latency
        result = run({"cores": {"0": arithmetic, "1": [{"op": "HALT"}]}})
        check_core(result, 0, 10, [105, 3, 105] + [0] * 5, [0] * 4)
        check_core(result, 1, 0, [0] * 8, [0] * 4)
        cycles.append(result["execution_cycles"])
    assert cycles[1] - cycles[0] == 9, cycles  # Three iterations, three extra cycles.

    unreachable = json.loads(example.read_text())
    unreachable["cores"]["1"][0]["imm"] = 3
    run(unreachable, timeout=True)
    # HALT does not complete a network transfer. The receiver has not yet
    # observed a write, and the common report must expose the pending data.
    send = {"op": "WRITE_NOTIFY", "reg": 0, "addr": 0, "length": 16, "counter": 1}
    halted = run(
        {
            "cores": {
                "0": [{"op": "MOV", "reg": 0, "imm": 42}, send, send, {"op": "HALT"}],
                "1": [{"op": "HALT"}],
            }
        },
        hardware={"payload_bytes_per_flit": 4},
    )
    # One request is partially injected, the other is still queued in TX.
    assert len(halted["network"]["incomplete_transfers"]) == 2
    assert halted["network"]["source_queue_cycles"] == 1
    assert not halted["network"]["network_drained"]
    assert halted["network"]["pending_nodes"] > 0
    assert halted["cores"]["1"]["counts"] == [0] * 4
    verify_mesh()
    verify_full_tile()
    verify_bsp()
    verify_relay()
    print(
        "PASS: copy, reverse WAIT_ANY, SPR reuse and consumption, arithmetic/control, WAIT timeout, four hops, center contention, shared link, variable-length SRAM transfers and BSP rounds/groups/network progress/timeout"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--mesh-5x8",
        action="store_true",
        help="run BSP, relay and 50 exchange rounds on the prebuilt 5×8 mesh",
    )
    options = parser.parse_args()
    if options.mesh_5x8:
        verify_bsp_5x8()
        verify_relay(large=True)
        verify_exchange_5x8()
    else:
        verify_programs()
