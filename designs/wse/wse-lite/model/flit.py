"""One five-port station for replaying scheduled flits on bidirectional rings."""

# ruff: noqa: F821, F823, N802 -- forward FIFO connections and captured state.
import pycircuit as ac


@ac.struct
class Position:
    x: ac.u8
    y: ac.u8
    cols: ac.u8
    rows: ac.u8


@ac.struct
class Flit:
    transfer: ac.u32
    seq: ac.u32
    x: ac.u8
    y: ac.u8


@ac.struct
class Port:
    valid: ac.u1
    flit: Flit


@ac.struct
class Credits:
    ready: ac.u4
    occupied: ac.u4


@ac.struct
class Routes:
    local: ac.u3
    north: ac.u3
    east: ac.u3
    south: ac.u3
    west: ac.u3


def positive(here: ac.u8, dest: ac.u8, size: ac.u8) -> ac.u1:
    distance = dest - here if dest >= here else size - here + dest
    return 1 if distance <= size - distance else 0


def route(pos: Position, f: Flit, valid: ac.u1) -> ac.u3:
    horizontal = 2 if positive(pos.x, f.x, pos.cols) else 4
    vertical = 3 if positive(pos.y, f.y, pos.rows) else 1
    port = horizontal if pos.x != f.x else (vertical if pos.y != f.y else 5)
    return port if valid else 0


def matches(a: ac.u3, b: ac.u3) -> ac.u1:
    return 1 if a == b else 0


@ac.module
def Arbiter(routes: Routes, port: ac.u3, space: ac.u1, allowed: ac.u5) -> ac.u5:
    # Mask off inputs up to and including the last winner, wrapping if needed.
    priority: ac.u5 = 31
    waiting = ac.concat(
        matches(routes.west, port),
        matches(routes.south, port),
        matches(routes.east, port),
        matches(routes.north, port),
        matches(routes.local, port),
    )
    eligible = waiting & allowed
    preferred = eligible & priority
    choices = preferred if preferred != 0 else eligible
    grant = (choices & (~choices + 1)) if space else 0

    @ac.rule
    def rotate() -> None:
        if grant != 0:
            priority = ~(grant | (grant - 1))

    return grant


def select(
    grant: ac.u5, local: Flit, north: Flit, east: Flit, south: Flit, west: Flit
) -> Port:
    data = north if grant[1:2] else local
    data = east if grant[2:3] else data
    data = south if grant[3:4] else data
    data = west if grant[4:5] else data
    return Port(valid=1 if grant != 0 else 0, flit=data)


@ac.module
def Taken(n: ac.u5, e: ac.u5, s: ac.u5, w: ac.u5, local: ac.u5) -> ac.u5:
    return n | e | s | w | local


# ndf: implements=WSE-SPEC-008
@ac.module
def Station(
    pos: Position,
    inject: Port,
    north: Port,
    east: Port,
    south: Port,
    west: Port,
    downstream: Credits,
) -> tuple[Port, Port, Port, Port, Port, ac.u1, Credits]:
    # Physical links expose current capacity to their upstream station.
    rn, vn, n = ac.queue[Flit](north.valid, north.flit, take[1:2], depth=2)
    re, ve, e = ac.queue[Flit](east.valid, east.flit, take[2:3], depth=2)
    rs, vs, s = ac.queue[Flit](south.valid, south.flit, take[3:4], depth=2)
    rw, vw, w = ac.queue[Flit](west.valid, west.flit, take[4:5], depth=2)
    routes = Routes(
        local=route(pos, inject.flit, inject.valid),
        north=route(pos, n, vn),
        east=route(pos, e, ve),
        south=route(pos, s, vs),
        west=route(pos, w, vw),
    )
    # Keep a free slot in each directed ring. If both adjacent FIFOs
    # contain flits, only a straight transfer may fill the downstream
    # FIFO's last slot: its dequeue leaves a slot behind on the same ring.
    # Input mask bits 0..4 are local, north, east, south and west.
    ready = downstream.ready
    busy = downstream.occupied
    gn = Arbiter(routes, 1, ready[0:1], 8 if vs & busy[0:1] else 31)
    ge = Arbiter(routes, 2, ready[1:2], 16 if vw & busy[1:2] else 31)
    gs = Arbiter(routes, 3, ready[2:3], 2 if vn & busy[2:3] else 31)
    gw = Arbiter(routes, 4, ready[3:4], 4 if ve & busy[3:4] else 31)
    gl = Arbiter(routes, 5, 1, 31)
    take = Taken(gn, ge, gs, gw, gl)
    return (
        select(gn, inject.flit, n, e, s, w),
        select(ge, inject.flit, n, e, s, w),
        select(gs, inject.flit, n, e, s, w),
        select(gw, inject.flit, n, e, s, w),
        select(gl, inject.flit, n, e, s, w),
        take[0:1],
        Credits(ready=ac.concat(rw, rs, re, rn), occupied=ac.concat(vw, vs, ve, vn)),
    )
