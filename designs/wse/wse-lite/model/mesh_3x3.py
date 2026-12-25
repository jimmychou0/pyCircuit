"""Static 3×3 non-wrapping mesh with reciprocal data and space connections."""

# ruff: noqa: F821, F823, N802 -- neighbor connections and captured state
import pycircuit as ac
from wse.model.bsp import BspSync, combine3
from wse.model.flit import Config, Edge, Flit, Port
from wse.model.node import Node, NodeState, Stimulus


@ac.module
def Mesh(
    cfg: Config,
    p0: Stimulus,
    p1: Stimulus,
    p2: Stimulus,
    p3: Stimulus,
    p4: Stimulus,
    p5: Stimulus,
    p6: Stimulus,
    p7: Stimulus,
    p8: Stimulus,
) -> tuple[
    NodeState,
    NodeState,
    NodeState,
    NodeState,
    NodeState,
    NodeState,
    NodeState,
    NodeState,
    NodeState,
]:
    now: ac.u64 = 0

    @ac.rule(guard=lambda: ~p0.program.loading)
    def advance() -> None:
        now = now + 1

    idle = Flit(
        transfer=0, src=0, dst=0, seq=0, size=0, last=0, data=0, addr=0, counter=0
    )
    boundary = Edge(port=Port(valid=0, flit=idle), space=0)

    # Row 0
    n0, e0, s0, w0, o0, b0 = Node(cfg, now, 0, p0, start, boundary, w1, n3, boundary)
    n1, e1, s1, w1, o1, b1 = Node(cfg, now, 1, p1, start, boundary, w2, n4, e0)
    n2, e2, s2, w2, o2, b2 = Node(cfg, now, 2, p2, start, boundary, boundary, n5, e1)

    # Row 1
    n3, e3, s3, w3, o3, b3 = Node(cfg, now, 8, p3, start, s0, w4, n6, boundary)
    n4, e4, s4, w4, o4, b4 = Node(cfg, now, 9, p4, start, s1, w5, n7, e3)
    n5, e5, s5, w5, o5, b5 = Node(cfg, now, 10, p5, start, s2, boundary, n8, e4)

    # Row 2
    n6, e6, s6, w6, o6, b6 = Node(cfg, now, 16, p6, start, s3, w7, boundary, boundary)
    n7, e7, s7, w7, o7, b7 = Node(cfg, now, 17, p7, start, s4, w8, boundary, e6)
    n8, e8, s8, w8, o8, b8 = Node(cfg, now, 18, p8, start, s5, boundary, boundary, e7)

    row0 = combine3(b0, b1, b2)
    row1 = combine3(b3, b4, b5)
    row2 = combine3(b6, b7, b8)
    start = BspSync(combine3(row0, row1, row2))
    return (o0, o1, o2, o3, o4, o5, o6, o7, o8)
