"""Single-die XY network. Each successful transfer moves one Flit."""

# ruff: noqa: F821, F823, N802 -- captured state and forward queue connections
import pycircuit as ac
from wse.model.isa import bit_offset
from wse.model.tile import Tile


@ac.struct
class Config:
    flit_bytes: ac.u7
    depth: ac.u4
    hop: ac.u8
    inject: ac.u8
    eject: ac.u8
    policy: ac.u2


@ac.struct
class Command:
    valid: ac.u1
    transfer: ac.u32
    dst: ac.u6
    start: ac.u64
    length: ac.u32
    interval: ac.u32


@ac.struct
class Packet:
    command: Command
    tile: Tile
    replay: ac.u1


@ac.struct
class Flit:
    transfer: ac.u32
    src: ac.u6
    dst: ac.u6
    seq: ac.u32
    size: ac.u7
    last: ac.u1
    data: ac.bits[512]
    addr: ac.u27
    counter: ac.u2


@ac.struct
class Port:
    valid: ac.u1
    flit: Flit


@ac.struct
class Movement:
    direction: ac.u3
    sent: ac.u1
    blocked: ac.u1
    flit: Flit


@ac.struct
class Receipt:
    valid: ac.u1
    transfer: ac.u32
    length: ac.u32


@ac.struct
class Segment:
    valid: ac.u1
    flit: Flit
    offset: ac.u11
    addr: ac.u27
    counter: ac.u2


@ac.struct
class Observation:
    offered: Command
    completed: Receipt
    injected: Port
    stall: ac.u1
    injection: Movement
    north: Movement
    east: Movement
    south: Movement
    west: Movement
    occupied: ac.u1


def widen(size: ac.u7) -> ac.u32:
    n: ac.u32 = size
    return n


@ac.module
def Packetizer(
    cfg: Config, now: ac.u64, node: ac.u6, packet: Packet, space: ac.u1
) -> tuple[Port, ac.u1]:
    # TX or the driver holds the packet until its tail is accepted. Even if
    # the source stalls, only a successful injection schedules the next Flit.
    cmd = packet.command
    seq: ac.u32 = 0
    offset: ac.u32 = 0
    due: ac.u64 = 0
    eligible = cmd.valid & (now >= cmd.start) & (now >= due)
    left = cmd.length - offset
    last = left <= widen(cfg.flit_bytes)
    size = left[0:7] if last else cfg.flit_bytes
    # Low byte first. Only the valid bytes belong to this Flit, even when
    # the configured width is less than the 512-bit physical payload.
    shifted = packet.tile.data >> bit_offset(offset[0:11])
    one: ac.bits[512] = 1
    data = shifted[0:512] & ((one << bit_offset(size)) - 1)
    flit = Flit(
        transfer=cmd.transfer,
        src=node,
        dst=cmd.dst,
        seq=seq,
        size=size,
        last=last,
        data=data,
        addr=packet.tile.dst if seq == 0 else 0,
        counter=packet.tile.counter if seq == 0 else 0,
    )

    @ac.rule(guard=lambda: eligible & space)
    def advance() -> None:
        gap: ac.u32 = cfg.inject
        if ~last & (cmd.interval > gap):
            gap = cmd.interval
        delay: ac.u64 = gap
        due = now + delay
        if last:
            seq = 0
            offset = 0
        else:
            seq = seq + 1
            offset = offset + widen(size)

    return Port(valid=eligible & space, flit=flit), eligible & ~space


@ac.struct
class Slot:
    flit: Flit
    ready_at: ac.u64


@ac.module
def Link(
    incoming: Port, take: ac.u1, depth: ac.u4, delay: ac.u8, now: ac.u64
) -> tuple[Port, ac.u1, ac.u1]:
    # One shared link / receiving FIFO. Runtime depth limits the number of
    # occupied slots, including flits still traversing the pipeline.
    slots: ac.table[8, Slot] = 0
    head: ac.u3 = 0
    tail: ac.u3 = 0
    count: ac.u4 = 0
    item = slots[head]
    occupied = count != 0
    valid = occupied & (now >= item.ready_at)
    space = count < depth

    @ac.rule
    def transfer() -> None:
        if incoming.valid:
            assert space, "link overflow"
            latency: ac.u64 = delay
            slots[tail] = Slot(flit=incoming.flit, ready_at=now + latency)
            tail = tail + 1
        if take:
            assert valid, "invalid link dequeue"
            head = head + 1
        if incoming.valid != take:
            count = count + 1 if incoming.valid else count - 1

    return Port(valid=valid, flit=item.flit), space, occupied


@ac.struct
class Context:
    transfer: ac.u32
    expected: ac.u32
    length: ac.u32
    addr: ac.u27
    counter: ac.u2


@ac.module
def Reassembler(
    cfg: Config, node: ac.u6, now: ac.u64, delivery: Port, replay: ac.u1
) -> tuple[ac.u1, ac.u1, Receipt, Segment]:
    # XY and same-source FIFO ordering permit one active context per source.
    pending: ac.table[64, Context] = 0
    active: ac.u6 = 0
    due: ac.u64 = 0

    f = delivery.flit
    ctx = pending[f.src]
    length = ctx.length + widen(f.size)
    addr = f.addr if f.seq == 0 else ctx.addr
    counter = f.counter if f.seq == 0 else ctx.counter
    receipt = Receipt(valid=delivery.valid & f.last, transfer=f.transfer, length=length)

    @ac.rule(guard=lambda: delivery.valid)
    def accept() -> None:
        assert f.dst == node, "wrong flit destination"
        assert f.seq == ctx.expected, "flit sequence mismatch"
        assert (f.seq == 0) | (f.transfer == ctx.transfer), "interleaved source"
        assert (f.size > 0) & (f.size <= cfg.flit_bytes), "invalid flit length"
        assert f.last | (f.size == cfg.flit_bytes), "short body flit"
        pending[f.src] = Context(
            transfer=f.transfer,
            expected=0 if f.last else f.seq + 1,
            length=0 if f.last else length,
            addr=addr,
            counter=counter,
        )
        if (f.seq == 0) & ~f.last:
            active = active + 1
        elif (f.seq != 0) & f.last:
            active = active - 1
        gap: ac.u64 = cfg.eject
        due = now + gap

    # RX owns the payload RAM. Replay uses the same metadata, arbitration
    # and completion checks but does not write the core's SRAM.
    segment = Segment(
        valid=delivery.valid & ~replay,
        flit=f,
        offset=ctx.length[0:11],
        addr=addr,
        counter=counter,
    )
    return now >= due, active != 0, receipt, segment


# One request per nonempty input, one independent arbiter per output.
# Ports 1..4 run clockwise from north. Port 5 is local delivery.
def route(node: ac.u6, entry: Port) -> ac.u3:
    dst = entry.flit.dst
    x = node[0:3]
    y = node[3:6]
    dx = dst[0:3]
    dy = dst[3:6]
    port: ac.u3 = 5
    if dx != x:
        port = 2 if dx > x else 4
    elif dy != y:
        port = 3 if dy > y else 1
    return port if entry.valid else 0


@ac.struct
class Requests:
    local: ac.u3
    north: ac.u3
    east: ac.u3
    south: ac.u3
    west: ac.u3


def match(a: ac.u3, b: ac.u3) -> ac.u1:
    return 1 if a == b else 0


@ac.module
def Arbiter(
    req: Requests,
    output: ac.u3,
    space: ac.u1,
    policy: ac.u2,
    tails: ac.u5,
    tail_space: ac.u1,
) -> ac.u5:
    # Bit 0 is the local input. A locked output waits through gaps within a
    # packet. Fixed priority never moves the initial round-robin mask.
    priority: ac.u5 = 31
    owner: ac.u5 = 0
    waiting = ac.concat(
        match(req.west, output),
        match(req.south, output),
        match(req.east, output),
        match(req.north, output),
        match(req.local, output),
    )
    # A full RX excludes tails only. A different source can still deliver
    # a body Flit into its reassembly context in the same cycle.
    if ~tail_space:
        waiting = waiting & ~tails
    preferred = waiting & priority
    choices = preferred if preferred != 0 else waiting
    eligible = (waiting & owner) if owner != 0 else choices
    grant = (eligible & (~eligible + 1)) if space else 0

    @ac.rule(guard=lambda: grant != 0)
    def rotate() -> None:
        if (policy == 2) & ((grant & tails) == 0):
            owner = grant
        elif policy != 1:
            owner = 0
            priority = ~(grant | (grant - 1))

    return grant


@ac.module
def Departures(n: ac.u5, e: ac.u5, s: ac.u5, w: ac.u5, local: ac.u5) -> ac.u5:
    return n | e | s | w | local


@ac.module
def Crossbar(
    grant: ac.u5, local: Port, north: Port, east: Port, south: Port, west: Port
) -> Port:
    data = north.flit if grant[1:2] else local.flit
    data = east.flit if grant[2:3] else data
    data = south.flit if grant[3:4] else data
    data = west.flit if grant[4:5] else data
    return Port(valid=1 if grant != 0 else 0, flit=data)


def observe(
    port: Port, output: ac.u3, sent: ac.u1, space: ac.u6, tail_space: ac.u1
) -> Movement:
    ready = (space >> output) & 1
    if (output == 5) & port.flit.last & ~tail_space:
        ready = 0
    return Movement(
        direction=output,
        sent=sent,
        blocked=1 if (output != 0) & (ready == 0) else 0,
        flit=port.flit,
    )


@ac.struct
class Edge:
    port: Port
    space: ac.u1


@ac.module
def Router(
    cfg: Config,
    now: ac.u64,
    node: ac.u6,
    packet: Packet,
    rx_space: ac.u1,
    north: Edge,
    east: Edge,
    south: Edge,
    west: Edge,
) -> tuple[Edge, Edge, Edge, Edge, Observation, Segment]:
    inject, stalled = Packetizer(cfg, now, node, packet, can_inject)
    local, can_inject, ql = Link(inject, take[0:1], cfg.depth, 1, now)
    n, rn, qn = Link(north.port, take[1:2], cfg.depth, cfg.hop, now)
    e, re, qe = Link(east.port, take[2:3], cfg.depth, cfg.hop, now)
    s, rs, qs = Link(south.port, take[3:4], cfg.depth, cfg.hop, now)
    w, rw, qw = Link(west.port, take[4:5], cfg.depth, cfg.hop, now)
    sink, partial, receipt, segment = Reassembler(
        cfg, node, now, delivered, packet.replay
    )
    tail_space = packet.replay | rx_space
    req = Requests(
        local=route(node, local),
        north=route(node, n),
        east=route(node, e),
        south=route(node, s),
        west=route(node, w),
    )
    tails = ac.concat(
        w.flit.last, s.flit.last, e.flit.last, n.flit.last, local.flit.last
    )
    gn = Arbiter(req, 1, north.space, cfg.policy, tails, 1)
    ge = Arbiter(req, 2, east.space, cfg.policy, tails, 1)
    gs = Arbiter(req, 3, south.space, cfg.policy, tails, 1)
    gw = Arbiter(req, 4, west.space, cfg.policy, tails, 1)
    gl = Arbiter(req, 5, sink, cfg.policy, tails, tail_space)
    take = Departures(gn, ge, gs, gw, gl)
    delivered = Crossbar(gl, local, n, e, s, w)
    space = ac.concat(sink, west.space, south.space, east.space, north.space, sink)
    obs = Observation(
        offered=packet.command,
        completed=receipt,
        injected=inject,
        stall=stalled,
        injection=observe(local, req.local, take[0:1], space, tail_space),
        north=observe(n, req.north, take[1:2], space, tail_space),
        east=observe(e, req.east, take[2:3], space, tail_space),
        south=observe(s, req.south, take[3:4], space, tail_space),
        west=observe(w, req.west, take[4:5], space, tail_space),
        occupied=ql | qn | qe | qs | qw | partial,
    )
    return (
        Edge(port=Crossbar(gn, local, n, e, s, w), space=rn),
        Edge(port=Crossbar(ge, local, n, e, s, w), space=re),
        Edge(port=Crossbar(gs, local, n, e, s, w), space=rs),
        Edge(port=Crossbar(gw, local, n, e, s, w), space=rw),
        obs,
        segment,
    )
