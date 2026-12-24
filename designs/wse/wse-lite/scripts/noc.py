"""Load timed physical transfers and check observations from the NoC driver."""

import subprocess

TOPOLOGY = {
    "order": "XY",
    "ring": "shortest",
    "core_numbering": "row_major_zero_based",
    "tie_break": "positive",
    "disabled_endpoints_can_forward": True,
}
INJECTION = {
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
}


def check_profile(doc, key, profile):
    block = doc.get(key)
    if not isinstance(block, dict):
        raise ValueError(f"missing {key}")
    for name, expected in profile.items():
        if block.get(name) != expected or type(block[name]) is not type(expected):
            raise ValueError(f"expected {key}.{name} = {expected!r}")
    return block


def number(obj, key, low=0, high=1 << 32):
    value = obj.get(key)
    if type(value) is not int or not low <= value < high:
        raise ValueError(f"{key} must be in {low}..{high - 1}")
    return value


def requests(doc, limit):
    if doc.get("schema_version") != "noc-tile-example/0.1" or "cores" in doc:
        raise ValueError("expected a noc-tile-example/0.1 transfer workload")
    topo = check_profile(doc, "topology", TOPOLOGY)
    check_profile(doc, "injection", INJECTION)
    rows = number(topo, "rows", 1, 256)
    cols = number(topo, "cols", 1, 256)
    disabled = topo.get("disabled_endpoints", [])
    mapping = doc.get("logical_to_physical", [])
    for ids in (disabled, mapping):
        if not isinstance(ids, list) or any(
            type(i) is not int or not 0 <= i < rows * cols for i in ids
        ):
            raise ValueError("invalid physical endpoint list")

    transfers = doc.get("transfers")
    if not isinstance(transfers, list) or not transfers:
        raise ValueError("expected a nonempty transfers array")
    yield f"{rows} {cols} {len(transfers)} {limit}"
    seen = set()
    for t in transfers:
        name = t.get("ir_id") if isinstance(t, dict) else None
        if not isinstance(name, str) or not name or name in seen:
            raise ValueError("each transfer needs a unique ir_id")
        seen.add(name)
        endpoints = []
        for side in ("src", "dst"):
            physical = number(t, f"{side}_core", high=rows * cols)
            if physical in disabled:
                raise ValueError(f"{name}: disabled endpoint {physical}")
            key = f"{side}_logical_core"
            if key in t and mapping[number(t, key, high=len(mapping))] != physical:
                raise ValueError(f"{name}: {key} disagrees with physical endpoint")
            endpoints.append(physical)
        start = number(t, "start_cycle")
        count = number(t, "flit_count", 1)
        interval = number(t, "flit_interval_cycles", 1)
        if (
            "payload_bytes" in t
            and t["payload_bytes"] != count * INJECTION["payload_bytes_per_flit"]
        ):
            raise ValueError(f"{name}: payload_bytes disagrees with flit_count")
        yield f"{endpoints[0]} {endpoints[1]} {start} {count} {interval}"


# ndf: implements=WSE-SPEC-008
def replay(doc, sim, limit):
    data = "\n".join(requests(doc, limit)) + "\n"
    output = subprocess.check_output([sim], input=data, text=True)
    reports = []
    for t, line in zip(doc["transfers"], output.splitlines(), strict=True):
        first, last, arrival, sent, received, stalls, *route = map(int, line.split())
        if "expected_route" in t and t["expected_route"] != route:
            raise ValueError(
                f"{t['ir_id']}: observed route {route} differs from expected_route"
            )
        reports.append(
            {
                **{k: t[k] for k in ("ir_id", "wave_id", "flow_id") if k in t},
                "src_core": t["src_core"],
                "dst_core": t["dst_core"],
                "first_inject_cycle": first,
                "last_inject_cycle": last,
                "last_receive_cycle": arrival,
                "injected_flits": sent,
                "received_flits": received,
                "backpressure_cycles": stalls,
                "actual_route": route,
            }
        )
    return {
        "execution_cycles": max(t["last_receive_cycle"] for t in reports) + 1,
        "injected_flits": sum(t["injected_flits"] for t in reports),
        "received_flits": sum(t["received_flits"] for t in reports),
        "transfers": reports,
    }
