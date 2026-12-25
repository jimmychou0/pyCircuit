"""Static 5×8 non-wrapping mesh with reciprocal data and space connections."""

# ruff: noqa: F821, F823, N802 -- neighbor connections and captured state
import pycircuit as ac
from wse.model.bsp import BspSync, combine, combine3, combine8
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
    p9: Stimulus,
    p10: Stimulus,
    p11: Stimulus,
    p12: Stimulus,
    p13: Stimulus,
    p14: Stimulus,
    p15: Stimulus,
    p16: Stimulus,
    p17: Stimulus,
    p18: Stimulus,
    p19: Stimulus,
    p20: Stimulus,
    p21: Stimulus,
    p22: Stimulus,
    p23: Stimulus,
    p24: Stimulus,
    p25: Stimulus,
    p26: Stimulus,
    p27: Stimulus,
    p28: Stimulus,
    p29: Stimulus,
    p30: Stimulus,
    p31: Stimulus,
    p32: Stimulus,
    p33: Stimulus,
    p34: Stimulus,
    p35: Stimulus,
    p36: Stimulus,
    p37: Stimulus,
    p38: Stimulus,
    p39: Stimulus,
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
    NodeState,
    NodeState,
    NodeState,
    NodeState,
    NodeState,
    NodeState,
    NodeState,
    NodeState,
    NodeState,
    NodeState,
    NodeState,
    NodeState,
    NodeState,
    NodeState,
    NodeState,
    NodeState,
    NodeState,
    NodeState,
    NodeState,
    NodeState,
    NodeState,
    NodeState,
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
    n0, e0, s0, w0, o0, b0 = Node(cfg, now, 0, p0, start, boundary, w1, n8, boundary)
    n1, e1, s1, w1, o1, b1 = Node(cfg, now, 1, p1, start, boundary, w2, n9, e0)
    n2, e2, s2, w2, o2, b2 = Node(cfg, now, 2, p2, start, boundary, w3, n10, e1)
    n3, e3, s3, w3, o3, b3 = Node(cfg, now, 3, p3, start, boundary, w4, n11, e2)
    n4, e4, s4, w4, o4, b4 = Node(cfg, now, 4, p4, start, boundary, w5, n12, e3)
    n5, e5, s5, w5, o5, b5 = Node(cfg, now, 5, p5, start, boundary, w6, n13, e4)
    n6, e6, s6, w6, o6, b6 = Node(cfg, now, 6, p6, start, boundary, w7, n14, e5)
    n7, e7, s7, w7, o7, b7 = Node(cfg, now, 7, p7, start, boundary, boundary, n15, e6)

    # Row 1
    n8, e8, s8, w8, o8, b8 = Node(cfg, now, 8, p8, start, s0, w9, n16, boundary)
    n9, e9, s9, w9, o9, b9 = Node(cfg, now, 9, p9, start, s1, w10, n17, e8)
    n10, e10, s10, w10, o10, b10 = Node(cfg, now, 10, p10, start, s2, w11, n18, e9)
    n11, e11, s11, w11, o11, b11 = Node(cfg, now, 11, p11, start, s3, w12, n19, e10)
    n12, e12, s12, w12, o12, b12 = Node(cfg, now, 12, p12, start, s4, w13, n20, e11)
    n13, e13, s13, w13, o13, b13 = Node(cfg, now, 13, p13, start, s5, w14, n21, e12)
    n14, e14, s14, w14, o14, b14 = Node(cfg, now, 14, p14, start, s6, w15, n22, e13)
    n15, e15, s15, w15, o15, b15 = Node(
        cfg, now, 15, p15, start, s7, boundary, n23, e14
    )

    # Row 2
    n16, e16, s16, w16, o16, b16 = Node(
        cfg, now, 16, p16, start, s8, w17, n24, boundary
    )
    n17, e17, s17, w17, o17, b17 = Node(cfg, now, 17, p17, start, s9, w18, n25, e16)
    n18, e18, s18, w18, o18, b18 = Node(cfg, now, 18, p18, start, s10, w19, n26, e17)
    n19, e19, s19, w19, o19, b19 = Node(cfg, now, 19, p19, start, s11, w20, n27, e18)
    n20, e20, s20, w20, o20, b20 = Node(cfg, now, 20, p20, start, s12, w21, n28, e19)
    n21, e21, s21, w21, o21, b21 = Node(cfg, now, 21, p21, start, s13, w22, n29, e20)
    n22, e22, s22, w22, o22, b22 = Node(cfg, now, 22, p22, start, s14, w23, n30, e21)
    n23, e23, s23, w23, o23, b23 = Node(
        cfg, now, 23, p23, start, s15, boundary, n31, e22
    )

    # Row 3
    n24, e24, s24, w24, o24, b24 = Node(
        cfg, now, 24, p24, start, s16, w25, n32, boundary
    )
    n25, e25, s25, w25, o25, b25 = Node(cfg, now, 25, p25, start, s17, w26, n33, e24)
    n26, e26, s26, w26, o26, b26 = Node(cfg, now, 26, p26, start, s18, w27, n34, e25)
    n27, e27, s27, w27, o27, b27 = Node(cfg, now, 27, p27, start, s19, w28, n35, e26)
    n28, e28, s28, w28, o28, b28 = Node(cfg, now, 28, p28, start, s20, w29, n36, e27)
    n29, e29, s29, w29, o29, b29 = Node(cfg, now, 29, p29, start, s21, w30, n37, e28)
    n30, e30, s30, w30, o30, b30 = Node(cfg, now, 30, p30, start, s22, w31, n38, e29)
    n31, e31, s31, w31, o31, b31 = Node(
        cfg, now, 31, p31, start, s23, boundary, n39, e30
    )

    # Row 4
    n32, e32, s32, w32, o32, b32 = Node(
        cfg, now, 32, p32, start, s24, w33, boundary, boundary
    )
    n33, e33, s33, w33, o33, b33 = Node(
        cfg, now, 33, p33, start, s25, w34, boundary, e32
    )
    n34, e34, s34, w34, o34, b34 = Node(
        cfg, now, 34, p34, start, s26, w35, boundary, e33
    )
    n35, e35, s35, w35, o35, b35 = Node(
        cfg, now, 35, p35, start, s27, w36, boundary, e34
    )
    n36, e36, s36, w36, o36, b36 = Node(
        cfg, now, 36, p36, start, s28, w37, boundary, e35
    )
    n37, e37, s37, w37, o37, b37 = Node(
        cfg, now, 37, p37, start, s29, w38, boundary, e36
    )
    n38, e38, s38, w38, o38, b38 = Node(
        cfg, now, 38, p38, start, s30, w39, boundary, e37
    )
    n39, e39, s39, w39, o39, b39 = Node(
        cfg, now, 39, p39, start, s31, boundary, boundary, e38
    )

    row0 = combine8(b0, b1, b2, b3, b4, b5, b6, b7)
    row1 = combine8(b8, b9, b10, b11, b12, b13, b14, b15)
    row2 = combine8(b16, b17, b18, b19, b20, b21, b22, b23)
    row3 = combine8(b24, b25, b26, b27, b28, b29, b30, b31)
    row4 = combine8(b32, b33, b34, b35, b36, b37, b38, b39)
    start = BspSync(combine3(combine(row0, row1), combine(row2, row3), row4))
    return (
        o0,
        o1,
        o2,
        o3,
        o4,
        o5,
        o6,
        o7,
        o8,
        o9,
        o10,
        o11,
        o12,
        o13,
        o14,
        o15,
        o16,
        o17,
        o18,
        o19,
        o20,
        o21,
        o22,
        o23,
        o24,
        o25,
        o26,
        o27,
        o28,
        o29,
        o30,
        o31,
        o32,
        o33,
        o34,
        o35,
        o36,
        o37,
        o38,
        o39,
    )
