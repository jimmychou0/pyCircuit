"""Shared hardware configuration, execution and reports for the Flit mesh."""

import csv
import hashlib
import json
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_HARDWARE = ROOT / "configs/flit_5x8.json"
ARBITRATION = ("round_robin", "fixed", "packet_round_robin")
HARDWARE_LIMITS = {
    "payload_bytes_per_flit": 64,
    "input_depth": 8,
    "hop_cycles": 255,
    "inject_interval": 255,
    "eject_interval": 255,
}
TOPOLOGY = {"rows": 5, "cols": 8, "order": "XY", "wrap": False}
TRANSFER_FIELDS = {
    "ir_id",
    "src_core",
    "dst_core",
    "start_cycle",
    "payload_bytes",
    "flit_interval_cycles",
}
METADATA_FIELDS = {
    "ir_file",
    "src_logical_core",
    "dst_logical_core",
    "wave_id",
    "flow_id",
    "src_offset_bytes",
    "dst_offset_bytes",
    "expected_route",
    "flit_count",
}
TRANSFER_STATS = (
    "first_inject_cycle",
    "last_inject_cycle",
    "first_link_cycle",
    "first_receive_cycle",
    "last_receive_cycle",
    "sent_flits",
    "received_flits",
    "source_queue_cycles",
    "inject_stall_cycles",
    "sent_bytes",
    "received_bytes",
)


def integer(value, name, minimum=0, maximum=(1 << 32) - 1):
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError(f"{name} must be an integer in {minimum}..{maximum}")
    return value


def hardware_config(path):
    config = json.loads(DEFAULT_HARDWARE.read_text())
    if path is not None:
        supplied = json.loads(path.read_text())
        if not isinstance(supplied, dict) or supplied.keys() - config.keys():
            raise ValueError("unknown hardware fields")
        config.update(supplied)
    for key, maximum in HARDWARE_LIMITS.items():
        integer(config[key], key, 1, maximum)
    if config["arbitration"] not in ARBITRATION:
        raise ValueError(f"arbitration must be one of {ARBITRATION}")
    return config


def validate_plan(doc, hardware):
    allowed = {"schema_version", "topology", "injection", "transfers"}
    if doc.keys() - (allowed | {"logical_to_physical"}) or not allowed <= doc.keys():
        raise ValueError("expected schema_version, topology, injection and transfers")
    if doc["schema_version"] != "wse-lite-noc/1":
        raise ValueError("expected schema_version wse-lite-noc/1")
    if doc["topology"] != TOPOLOGY:
        raise ValueError("expected a nonwrapping 5×8 XY mesh")
    expected = {
        "epoch": "reset_release_cycle_0",
        "payload_bytes_per_flit": hardware["payload_bytes_per_flit"],
    }
    if doc["injection"] != expected:
        raise ValueError(f"injection must match {expected}")
    requests = doc["transfers"]
    if not isinstance(requests, list) or not requests:
        raise ValueError("transfers must be a nonempty array")
    integer(len(requests), "transfer count", 1)
    ids = set()
    for index, request in enumerate(requests):
        if (
            not isinstance(request, dict)
            or not TRANSFER_FIELDS <= request.keys()
            or request.keys() - (TRANSFER_FIELDS | METADATA_FIELDS)
        ):
            raise ValueError(f"transfer {index} has missing or unsupported fields")
        name = request["ir_id"]
        if not isinstance(name, str) or not name or name in ids:
            raise ValueError(f"transfer {index} needs a unique nonempty ir_id")
        ids.add(name)
        integer(request["src_core"], f"{name} src_core", maximum=39)
        integer(request["dst_core"], f"{name} dst_core", maximum=39)
        integer(request["start_cycle"], f"{name} start_cycle", maximum=(1 << 64) - 1)
        size = integer(request["payload_bytes"], f"{name} payload_bytes", 1)
        integer(request["flit_interval_cycles"], f"{name} flit_interval_cycles", 1)
        width = hardware["payload_bytes_per_flit"]
        count = (size + width - 1) // width
        if "flit_count" in request:
            if integer(request["flit_count"], f"{name} flit_count", 1) != count:
                raise ValueError(f"{name} flit_count must be {count}")
        if "expected_route" in request:
            route = request["expected_route"]
            if not isinstance(route, list) or not route:
                raise ValueError(f"{name} expected_route must be a nonempty array")
            for node in route:
                integer(node, f"{name} expected_route node", maximum=39)
    return requests


def reports(text, requests, hardware, trace, *, nodes=40):
    """Decode committed observations for a scheduled plan or a core program."""
    replay = requests is not None
    descriptions = dict(enumerate(requests)) if replay else {}
    lines = [line.split() for line in text.splitlines()]
    if not replay:
        for fields in lines:
            if fields[0] != "D":
                continue
            identity, src, dst, start, size = map(int, fields[1:])
            if identity in descriptions:
                raise ValueError("duplicate transfer descriptor")
            descriptions[identity] = {
                "ir_id": f"core_{src}_packet_{identity >> 6}",
                "src_core": src,
                "dst_core": dst,
                "start_cycle": start,
                "payload_bytes": size,
            }
    transfers, links, events, cores = {}, {}, [], {}
    tracks, processes = {}, set()
    totals = program = None

    def event(cycle, name, node, track_name, args):
        pid = node + 1
        if node not in processes:
            processes.add(node)
            events.append(
                {
                    "name": "process_name",
                    "ph": "M",
                    "pid": pid,
                    "tid": 0,
                    "args": {"name": f"Node {node}"},
                }
            )
        key = (node, track_name)
        if key not in tracks:
            tracks[key] = len(tracks) + 1
            events.append(
                {
                    "name": "thread_name",
                    "ph": "M",
                    "pid": pid,
                    "tid": tracks[key],
                    "args": {"name": track_name},
                }
            )
        events.append(
            {
                "name": name,
                "ph": "X",
                "dur": 1,
                "ts": cycle,
                "pid": pid,
                "tid": tracks[key],
                "args": {"cycle": cycle, "node": node, **args},
            }
        )

    for kind, *fields in lines:
        if kind == "D" and not replay:
            continue
        if kind == "T":
            identity, *values = map(int, fields)
            if identity in transfers or identity not in descriptions:
                raise ValueError("invalid transfer identity in simulator output")
            if len(values) < len(TRANSFER_STATS) + 1:
                raise ValueError("incomplete transfer record in simulator output")
            request = descriptions[identity]
            timings = dict(
                zip(TRANSFER_STATS, values[: len(TRANSFER_STATS)], strict=True)
            )
            route = values[len(TRANSFER_STATS) :]
            complete = timings["received_bytes"] == request["payload_bytes"]
            if route[0] != request["src_core"] or (
                complete and route[-1] != request["dst_core"]
            ):
                raise ValueError(
                    f"{request['ir_id']} simulator route has wrong endpoints"
                )
            if "expected_route" in request and request["expected_route"] != route:
                raise ValueError(f"{request['ir_id']} actual route {route} differs")
            for field in TRANSFER_STATS[:5]:
                if timings[field] == -1:
                    timings[field] = None
            transfers[identity] = {
                "id": identity,
                **{
                    key: request[key]
                    for key in (
                        "ir_id",
                        "src_core",
                        "dst_core",
                        "start_cycle",
                        "payload_bytes",
                    )
                },
                **timings,
                "completed": complete,
                "route": route,
            }
        elif kind == "L":
            src, dst, flits, size, arbitration, blocked = map(int, fields)
            if (src, dst) in links:
                raise ValueError("duplicate link record in simulator output")
            links[src, dst] = {
                "src_core": src,
                "dst_core": dst,
                "flits": flits,
                "bytes": size,
                "busy_cycles": flits,
                "arbitration_wait_cycles": arbitration,
                "downstream_block_cycles": blocked,
            }
        elif kind == "S":
            if totals is not None:
                raise ValueError("duplicate summary in simulator output")
            totals = tuple(map(int, fields))
        elif kind == "N" and not replay:
            node, pc, halted, *values = map(int, fields)
            if node in cores or len(values) != 21:
                raise ValueError("invalid core observation")
            words = zip(values[4:20:2], values[5:20:2], strict=True)
            cores[node] = {
                "pc": pc,
                "halted": bool(halted),
                "counts": values[:4],
                "regs": [lo | (hi << 64) for lo, hi in words],
                "pending": bool(values[20]),
            }
        elif kind == "K" and not replay:
            if program is not None:
                raise ValueError("duplicate program completion")
            program = tuple(map(int, fields))
        elif kind == "E" and trace:
            cycle, name, node, other, identity, sequence = fields
            node, other, identity = int(node), int(other), int(identity)
            if identity not in descriptions:
                raise ValueError("invalid trace identity in simulator output")
            ir_id = descriptions[identity]["ir_id"]
            track = name + (
                f" {node} → {other}"
                if name in ("link", "arbitration", "blocked")
                else ""
            )
            if name in ("arbitration", "blocked", "request"):
                track += f" {ir_id}"
            event(
                int(cycle),
                name,
                node,
                track,
                {"other": other, "ir_id": ir_id, "seq": int(sequence)},
            )
        elif kind == "C" and trace and not replay:
            cycle, name, node, detail, value = fields
            detail, value = int(detail), int(value)
            args = (
                {"counter": detail, "count": value}
                if name == "notify"
                else {"pc": detail, "value": value}
            )
            track = f"core {name}" + (f" counter {detail}" if name == "notify" else "")
            event(int(cycle), name, int(node), track, args)
        else:
            raise ValueError("unrecognized simulator output record")
    if totals is None or len(totals) != 3 or transfers.keys() != descriptions.keys():
        raise ValueError("incomplete simulator output")
    cols = 8 if nodes == 40 else 3
    expected_links = {
        edge
        for node in range(nodes)
        for neighbor in (node + 1, node + cols)
        if neighbor < nodes
        and (neighbor == node + cols or node // cols == neighbor // cols)
        for edge in ((node, neighbor), (neighbor, node))
    }
    if links.keys() != expected_links:
        raise ValueError(
            f"simulator output must contain all {len(expected_links)} directed links"
        )
    cycles, arbitration, blocked = totals
    width = hardware["payload_bytes_per_flit"]
    for transfer in transfers.values():
        count = (transfer["payload_bytes"] + width - 1) // width
        if replay or transfer["completed"]:
            if transfer["sent_flits"] != count or transfer["received_flits"] != count:
                raise ValueError(f"{transfer['ir_id']} did not deliver all Flits")
            if (
                transfer["sent_bytes"] != transfer["payload_bytes"]
                or transfer["received_bytes"] != transfer["payload_bytes"]
            ):
                raise ValueError(f"{transfer['ir_id']} byte count mismatch")
    last = max(
        (
            row["last_receive_cycle"]
            for row in transfers.values()
            if row["last_receive_cycle"] is not None
        ),
        default=None,
    )
    if replay and cycles != last + 1:
        raise ValueError("simulator execution and final reception cycles disagree")
    for link in links.values():
        link["utilization"] = link["busy_cycles"] / cycles
    rows = [transfers[i] for i in sorted(transfers)]
    wire_rows = [links[key] for key in sorted(links)]
    peak = max(row["flits"] for row in wire_rows)
    summary = {
        "status": "completed" if replay else "halted",
        "hardware": hardware,
        "execution_cycles": cycles,
        "active_cycles": cycles - min((row["start_cycle"] for row in rows), default=0),
        "last_receive_cycle": last,
        "critical_transfers": [
            row["ir_id"]
            for row in rows
            if last is not None
            and row["completed"]
            and row["last_receive_cycle"] == last
        ],
        "transfer_count": len(rows),
        "sent_flits": sum(row["sent_flits"] for row in rows),
        "received_flits": sum(row["received_flits"] for row in rows),
        "sent_bytes": sum(row["sent_bytes"] for row in rows),
        "received_bytes": sum(row["received_bytes"] for row in rows),
        "flit_hops": sum(row["flits"] for row in wire_rows),
        "byte_hops": sum(row["bytes"] for row in wire_rows),
        "arbitration_wait_cycles": arbitration,
        "downstream_block_cycles": blocked,
        "source_queue_cycles": sum(row["source_queue_cycles"] for row in rows),
        "inject_stall_cycles": sum(row["inject_stall_cycles"] for row in rows),
        "busiest_links": [
            {key: row[key] for key in ("src_core", "dst_core", "flits")}
            for row in wire_rows
            if peak and row["flits"] == peak
        ],
    }
    if not replay:
        if program is None or len(program) != 3 or len(cores) != nodes:
            raise ValueError("incomplete core-program result")
        load_cycles, end, pending = program
        if (
            cycles != end
            or pending != sum(core["pending"] for core in cores.values())
            or not all(core["halted"] for core in cores.values())
        ):
            raise ValueError("core-program termination mismatch")
        summary.update(
            {
                "completed_transfers": sum(row["completed"] for row in rows),
                "incomplete_transfers": [
                    row["ir_id"] for row in rows if not row["completed"]
                ],
                "inflight_flits": summary["sent_flits"] - summary["received_flits"],
                "pending_nodes": pending,
                "network_drained": pending == 0
                and all(row["completed"] for row in rows),
            }
        )
        summary["status"] = "completed" if summary["network_drained"] else "in_flight"
        summary = {
            "status": "halted",
            "load_cycles": load_cycles,
            "execution_cycles": cycles,
            "network": summary,
            "cores": {str(i): cores[i] for i in range(nodes)},
        }
    return summary, rows, wire_rows, events


def write_reports(folder, summary, transfers, links, events, trace):
    folder.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".reports-", dir=folder) as temporary:
        staging = Path(temporary)
        (staging / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
        transfer_fields = (
            "id",
            "ir_id",
            "src_core",
            "dst_core",
            "start_cycle",
            "payload_bytes",
            *TRANSFER_STATS,
            "completed",
            "route",
        )
        for name, rows, fields in (
            ("transfers", transfers, transfer_fields),
            ("links", links, links[0].keys()),
        ):
            with (staging / f"{name}.csv").open("w", newline="") as stream:
                writer = csv.DictWriter(stream, fieldnames=fields)
                writer.writeheader()
                for row in rows:
                    writer.writerow(
                        {
                            key: json.dumps(value) if isinstance(value, list) else value
                            for key, value in row.items()
                        }
                    )
        if trace:
            document = {
                "traceEvents": events,
                "displayTimeUnit": "ns",
                "metadata": {
                    "time_mapping": "1 NoC cycle displayed as 1 microsecond; no physical clock frequency assumed"
                },
            }
            (staging / "trace.perfetto.json").write_text(json.dumps(document) + "\n")
        for output in staging.iterdir():
            output.replace(folder / output.name)
        if not trace:
            (folder / "trace.perfetto.json").unlink(missing_ok=True)


def execute(
    path,
    sim,
    data,
    hardware_path,
    out_dir,
    trace,
    requests,
    hardware,
    *,
    input_sha256,
    nodes=40,
    logical_nodes=None,
):
    """Drive the shared simulator and publish only validated reports."""
    if trace and out_dir is None:
        out_dir = sim.parent / "results"
    if out_dir is not None:
        targets = {
            (out_dir / name).resolve()
            for name in (
                "summary.json",
                "transfers.csv",
                "links.csv",
                "trace.perfetto.json",
            )
        }
        if any(
            source and source.resolve() in targets
            for source in (path, hardware_path, sim)
        ):
            raise ValueError("report output would replace an input file")

    # A concurrent rebuild must not attach a different binary to this result.
    def simulator_version():
        info = sim.stat()
        return (
            info.st_dev,
            info.st_ino,
            info.st_size,
            info.st_mtime_ns,
            info.st_ctime_ns,
        )

    sim = sim.absolute()
    version = simulator_version()
    simulator_sha256 = hashlib.sha256(sim.read_bytes()).hexdigest()
    result = subprocess.run([sim], input=data, text=True, capture_output=True)
    if result.returncode:
        diagnostics = []
        for line in result.stderr.splitlines():
            fields = line.split(maxsplit=2)
            if (
                requests is not None
                and len(fields) == 3
                and fields[0] == "transfer"
                and fields[1].isdigit()
                and int(fields[1]) < len(requests)
            ):
                line = f"transfer {requests[int(fields[1])]['ir_id']} {fields[2]}"
            diagnostics.append(line)
        raise ValueError(
            "\n".join(diagnostics) or f"simulator exited {result.returncode}"
        )
    if simulator_version() != version:
        raise ValueError("simulator changed during execution")
    summary, transfers, links, events = reports(
        result.stdout, requests, hardware, trace, nodes=nodes
    )
    if logical_nodes is not None:
        physical = summary["cores"]
        summary["cores"] = {
            str(i): physical[str(node)] for i, node in enumerate(logical_nodes)
        }
    summary["input_sha256"] = input_sha256
    summary["simulator_sha256"] = simulator_sha256
    if out_dir is not None:
        write_reports(out_dir, summary, transfers, links, events, trace)
    return summary


def header(replay, hardware, limit, count, trace):
    knobs = [hardware[key] for key in HARDWARE_LIMITS]
    knobs.append(ARBITRATION.index(hardware["arbitration"]))
    return (
        f"{int(replay)} "
        + " ".join(map(str, knobs))
        + f"\n{limit} {count} {int(trace)}\n"
    )


def run_traffic(path, doc, sim, limit, hardware_path, out_dir, trace, input_sha256):
    hardware = hardware_config(hardware_path)
    requests = validate_plan(doc, hardware)
    limit = integer(
        1_000_000 if limit is None else limit, "max-cycles", 1, (1 << 64) - (1 << 32)
    )
    if sim is None:
        sim = ROOT / ".pycircuit_out/mesh_5x8/wse-mesh"
    data = header(True, hardware, limit, len(requests), trace)
    for request in requests:
        data += (
            " ".join(
                str(request[key])
                for key in (
                    "src_core",
                    "dst_core",
                    "start_cycle",
                    "payload_bytes",
                    "flit_interval_cycles",
                )
            )
            + "\n"
        )
    return execute(
        path,
        sim,
        data,
        hardware_path,
        out_dir,
        trace,
        requests,
        hardware,
        input_sha256=input_sha256,
    )
