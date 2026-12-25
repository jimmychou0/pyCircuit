"""Validate Flit plans and report observations from the generated Mesh."""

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


def reports(text, requests, hardware, trace):
    """Decode committed observations. The host checks individual Flit identities."""
    transfers, links, events = {}, {}, []
    tracks = {}
    processes = set()
    totals = None
    for line in text.splitlines():
        kind, *fields = line.split()
        if kind == "T":
            values = list(map(int, fields))
            identity, *values = values
            if identity in transfers or not 0 <= identity < len(requests):
                raise ValueError("invalid transfer identity in simulator output")
            if len(values) < len(TRANSFER_STATS) + 1:
                raise ValueError("incomplete transfer record in simulator output")
            request = requests[identity]
            timings = dict(
                zip(TRANSFER_STATS, values[: len(TRANSFER_STATS)], strict=True)
            )
            route = values[len(TRANSFER_STATS) :]
            if route[0] != request["src_core"] or route[-1] != request["dst_core"]:
                raise ValueError(
                    f"{request['ir_id']} simulator route has wrong endpoints"
                )
            if "expected_route" in request and request["expected_route"] != route:
                raise ValueError(f"{request['ir_id']} actual route {route} differs")
            if timings["first_link_cycle"] == -1:
                timings["first_link_cycle"] = None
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
        elif kind == "E" and trace:
            cycle, event, node, other, identity, sequence = fields
            identity = int(identity)
            if not 0 <= identity < len(requests):
                raise ValueError("invalid trace identity in simulator output")
            pid = int(node) + 1
            if node not in processes:
                processes.add(node)
                events.append(
                    {
                        "name": "process_name",
                        "ph": "M",
                        "pid": pid,
                        "tid": 0,
                        "args": {"name": f"Router {node}"},
                    }
                )
            track_name = event + (
                f" {node} → {other}"
                if event in ("link", "arbitration", "blocked")
                else ""
            )
            # Multiple contenders can wait for the same output on one cycle.
            if event in ("arbitration", "blocked", "request"):
                track_name += f" {requests[identity]['ir_id']}"
            key = (pid, track_name)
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
                    "name": event,
                    "ph": "X",
                    "dur": 1,
                    "ts": int(cycle),
                    "pid": pid,
                    "tid": tracks[key],
                    "args": {
                        "cycle": int(cycle),
                        "ir_id": requests[identity]["ir_id"],
                        "seq": int(sequence),
                        "node": int(node),
                        "other": int(other),
                    },
                }
            )
        else:
            raise ValueError("unrecognized simulator output record")
    if totals is None or len(totals) != 3 or len(transfers) != len(requests):
        raise ValueError("incomplete simulator output")
    expected_links = {
        edge
        for node in range(40)
        for neighbor in (node + 1, node + 8)
        if neighbor < 40 and (neighbor == node + 8 or node // 8 == neighbor // 8)
        for edge in ((node, neighbor), (neighbor, node))
    }
    if links.keys() != expected_links:
        raise ValueError("simulator output must contain all 134 directed links")
    cycles, arbitration, blocked = totals
    width = hardware["payload_bytes_per_flit"]
    for transfer in transfers.values():
        count = (transfer["payload_bytes"] + width - 1) // width
        if transfer["sent_flits"] != count or transfer["received_flits"] != count:
            raise ValueError(f"{transfer['ir_id']} did not deliver all Flits")
        if (
            transfer["sent_bytes"] != transfer["payload_bytes"]
            or transfer["received_bytes"] != transfer["payload_bytes"]
        ):
            raise ValueError(f"{transfer['ir_id']} byte count mismatch")
    last = max(row["last_receive_cycle"] for row in transfers.values())
    if cycles != last + 1:
        raise ValueError("simulator execution and final reception cycles disagree")
    for link in links.values():
        link["utilization"] = link["busy_cycles"] / cycles
    rows = [transfers[i] for i in range(len(requests))]
    wire_rows = [links[key] for key in sorted(links)]
    peak = max(row["flits"] for row in wire_rows)
    summary = {
        "status": "completed",
        "hardware": hardware,
        "execution_cycles": cycles,
        "active_cycles": cycles - min(row["start_cycle"] for row in rows),
        "last_receive_cycle": last,
        "critical_transfers": [
            row["ir_id"] for row in rows if row["last_receive_cycle"] == last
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
    return summary, rows, wire_rows, events


def write_reports(folder, summary, transfers, links, events, trace):
    folder.mkdir(parents=True, exist_ok=True)
    # Validate the complete result before publishing any report.
    with tempfile.TemporaryDirectory(prefix=".reports-", dir=folder) as temporary:
        staging = Path(temporary)
        (staging / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
        for name, rows in (("transfers", transfers), ("links", links)):
            with (staging / f"{name}.csv").open("w", newline="") as stream:
                writer = csv.DictWriter(stream, fieldnames=rows[0].keys())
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


def run_traffic(path, doc, sim, limit, hardware_path, out_dir, trace):
    hardware = hardware_config(hardware_path)
    requests = validate_plan(doc, hardware)
    # Reserve room for the final 32-bit interval in the hardware time counter.
    limit = integer(
        1_000_000 if limit is None else limit, "max-cycles", 1, (1 << 64) - (1 << 32)
    )
    if sim is None:
        sim = ROOT / ".pycircuit_out/flit_5x8/wse-mesh"
    if trace and out_dir is None:
        out_dir = ROOT / ".pycircuit_out/flit_5x8/results"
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
    knobs = [hardware[key] for key in HARDWARE_LIMITS]
    knobs.append(ARBITRATION.index(hardware["arbitration"]))
    data = " ".join(map(str, knobs)) + "\n"
    data += f"{limit} {len(requests)} {int(trace)}\n"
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
    result = subprocess.run([sim], input=data, text=True, capture_output=True)
    if result.returncode:
        diagnostics = []
        for line in result.stderr.splitlines():
            fields = line.split(maxsplit=2)
            if len(fields) == 3 and fields[0] == "transfer" and fields[1].isdigit():
                name = requests[int(fields[1])]["ir_id"]
                line = f"transfer {name} {fields[2]}"
            diagnostics.append(line)
        raise ValueError(
            "\n".join(diagnostics) or f"simulator exited {result.returncode}"
        )
    summary, transfers, links, events = reports(
        result.stdout, requests, hardware, trace
    )
    summary["input_sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
    summary["simulator_sha256"] = hashlib.sha256(Path(sim).read_bytes()).hexdigest()
    if out_dir is not None:
        write_reports(out_dir, summary, transfers, links, events, trace)
    return summary
